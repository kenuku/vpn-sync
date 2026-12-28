import re
import html
import logging
from playwright.sync_api import sync_playwright

log = logging.getLogger(__name__)

SUB_RE = re.compile(r'https?://sub\.chik-chirikvpn\.com/[A-Za-z0-9_\-]+')


class VPNProvider:
    def __init__(self, cfg: dict, headless=True):
        self.cfg = cfg
        self.sel = cfg["selectors"]
        self.name = cfg["name"].replace(" ", "_").lower()
        self.headless = headless
        self._pw = None
        self._browser = None
        self._page = None
        self._captured = []

    def _start(self):
        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(headless=self.headless)
        ctx = self._browser.new_context(
            user_agent=("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/122.0.0.0 Safari/537.36")
        )
        try:
            ctx.grant_permissions(["clipboard-read", "clipboard-write"])
        except Exception:
            pass
        self._page = ctx.new_page()
        self._page.on("response", self._on_response)

    def _on_response(self, response):
        try:
            if "chik-chirikvpn.com" in response.url:
                txt = response.text()
                if txt and "sub.chik-chirikvpn.com" in txt:
                    self._captured.append(txt)
        except Exception:
            pass

    def _fill(self, selector: str, value: str):
        self._page.locator(selector).first.fill(value)

    def _fill_code(self, code: str) -> bool:
        boxes = self._page.locator("input[id^='otp-input-']")
        if boxes.count() > 0:
            for i, digit in enumerate(code):
                box = self._page.locator(f"#otp-input-{i}")
                if box.count() == 0:
                    box = boxes.nth(min(i, boxes.count() - 1))
                box.click()
                box.fill("")
                self._page.keyboard.type(digit, delay=50)
            return True

        try:
            self._page.locator(self.sel["code_input"]).first.fill(code)
            return False
        except Exception:
            inputs = self._page.locator("input:visible")
            for i in range(inputs.count()):
                el = inputs.nth(i)
                typ = (el.get_attribute("type") or "text").lower()
                if typ in ("hidden", "submit", "checkbox", "radio", "email"):
                    continue
                if "@" in (el.input_value() or ""):
                    continue
                el.fill(code)
                return False
            raise

    def _click(self, selector: str, timeout: int = 6000):
        try:
            self._page.locator(selector).first.click(timeout=timeout)
        except Exception:
            self._page.keyboard.press("Enter")

    def register(self, email: str):
        self._start()
        self._page.goto(self.cfg["signup_url"], wait_until="domcontentloaded", timeout=60000)
        self._page.wait_for_timeout(2000)
        self._fill(self.sel["email"], email)
        self._click(self.sel["submit"])
        self._page.wait_for_timeout(3000)

    def confirm(self, code: str):
        self._page.wait_for_timeout(1500)
        used_otp = self._fill_code(code)
        self._page.wait_for_timeout(1500)

        if used_otp:
            self._page.keyboard.press("Enter")
        else:
            self._click(self.sel["code_submit"], timeout=5000)

        self._page.wait_for_timeout(5000)

    def _clean_and_find(self, raw: str):
        if not raw:
            return None
        s = raw.replace("\\/", "/")
        s = html.unescape(s)
        s = re.sub(r'<[^>]+>', '', s)
        s_ns = re.sub(r'\s+', '', s)
        for candidate in (s, s_ns):
            m = SUB_RE.search(candidate)
            if m:
                return m.group(0)
        return None

    def _extract_key(self):
        # 1. Перехваченные ответы сети
        for item in self._captured:
            key = self._clean_and_find(item)
            if key:
                return key

        # 2. Всё содержимое страницы через JS
        try:
            items = self._page.evaluate("""() => {
                const arr = [];
                document.querySelectorAll('input, textarea').forEach(el => {
                    if (el.value) arr.push(el.value);
                });
                document.querySelectorAll('a[href]').forEach(el => {
                    const h = el.getAttribute('href');
                    if (h) arr.push(h);
                });
                if (document.body) arr.push(document.body.innerText || '');
                if (document.documentElement) arr.push(document.documentElement.innerHTML || '');
                return arr;
            }""")
            for item in items:
                key = self._clean_and_find(item)
                if key:
                    return key
        except Exception as e:
            log.info("JS extract error: %s", e)

        # 3. Полный HTML через Python
        try:
            key = self._clean_and_find(self._page.content())
            if key:
                return key
        except Exception:
            pass

        # 4. Пробуем нажать кнопку копирования рядом и прочитать буфер обмена
        try:
            self._page.evaluate("""() => {
                const els = Array.from(document.querySelectorAll('*'));
                const lab = els.find(el => (el.innerText || '').trim() === 'Ссылка на подписку');
                if (lab) {
                    let p = lab.parentElement;
                    for (let i = 0; i < 5 && p; i++) {
                        const btns = p.querySelectorAll('button, a, [role=button]');
                        if (btns.length > 0) { btns[btns.length - 1].click(); break; }
                        p = p.parentElement;
                    }
                }
            }""")
            self._page.wait_for_timeout(1000)
            clip = self._page.evaluate("async () => { try { return await navigator.clipboard.readText(); } catch(e) { return ''; } }")
            key = self._clean_and_find(clip)
            if key:
                return key
        except Exception:
            pass

        return None

    def _has_active_tariff(self) -> bool:
        try:
            txt = self._page.locator("body").inner_text(timeout=3000)
            return ("дня осталось" in txt) or ("Действует до" in txt) or ("Ссылка на подписку" in txt)
        except Exception:
            return False

    def _activate_trial(self):
        for _ in range(3):
            try:
                btn = self._page.get_by_text("Попробовать бесплатно", exact=False).first
                if btn.is_visible(timeout=3000):
                    btn.click(timeout=5000)
                    log.info("Нажата кнопка «Попробовать бесплатно» (locator)")
                    self._page.wait_for_timeout(5000)
                    if self._extract_key() or self._has_active_tariff():
                        return True
            except Exception:
                pass

            try:
                clicked = self._page.evaluate("""() => {
                    const els = Array.from(document.querySelectorAll('button, a, [role=button], div[onclick]'));
                    const el = els.find(e => (e.innerText || '').toLowerCase().includes('попробовать бесплатно'));
                    if (el) { el.click(); return true; }
                    return false;
                }""")
                if clicked:
                    log.info("Нажата кнопка «Попробовать бесплатно» (JS)")
                    self._page.wait_for_timeout(5000)
                    if self._extract_key() or self._has_active_tariff():
                        return True
            except Exception:
                pass
            self._page.wait_for_timeout(3000)
        return False

    def get_subscription(self) -> str:
        self._page.wait_for_timeout(3000)

        if "chik" in self.name:
            key = self._extract_key()
            if key:
                return key

            if not self._has_active_tariff():
                self._activate_trial()

            for attempt in range(12):
                key = self._extract_key()
                if key:
                    return key

                # Перезагрузка кабинета на 3-й и 7-й попытке, если ссылки всё ещё нет
                if attempt in (2, 6):
                    try:
                        log.info("Chik: перезагружаем кабинет...")
                        self._page.goto("https://chik-chirikvpn.com/cabinet",
                                        wait_until="domcontentloaded", timeout=30000)
                        self._page.wait_for_timeout(4000)
                        key = self._extract_key()
                        if key:
                            return key
                    except Exception:
                        pass

                log.info("Chik: ждём ссылку... (%d)", attempt + 1)
                self._page.wait_for_timeout(3000)

        with open(f"debug_{self.name}_cabinet.html", "w", encoding="utf-8") as f:
            f.write(self._page.content())
        raise RuntimeError("Ключ подписки не найден. См. debug_*_cabinet.html")

    def close(self):
        if self._browser:
            self._browser.close()
        if self._pw:
            self._pw.stop()
