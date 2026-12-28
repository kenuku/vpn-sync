import re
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

    def _start(self):
        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(headless=self.headless)
        ctx = self._browser.new_context(
            user_agent=("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/122.0.0.0 Safari/537.36")
        )
        self._page = ctx.new_page()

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

    def _extract_key(self):
        # 1. Быстрый поиск через JS без циклов по innerText всех узлов
        try:
            found = self._page.evaluate("""() => {
                // поля ввода и ссылки
                for (const el of document.querySelectorAll('input, textarea')) {
                    if (el.value && el.value.includes('sub.chik-chirikvpn.com')) return el.value;
                }
                for (const el of document.querySelectorAll('a[href]')) {
                    const h = el.getAttribute('href') || '';
                    if (h.includes('sub.chik-chirikvpn.com')) return h;
                }
                // весь видимый текст страницы одним вызовом
                const txt = document.body ? (document.body.innerText || '') : '';
                const m1 = txt.match(/https?:\\/\\/sub\\.chik-chirikvpn\\.com\\/[A-Za-z0-9_\\-]+/);
                if (m1) return m1[0];

                // атрибуты data-* и html
                const html = document.documentElement ? document.documentElement.innerHTML : '';
                const m2 = html.replace(/\\\\\\//g, '/').match(/https?:\\/\\/sub\\.chik-chirikvpn\\.com\\/[A-Za-z0-9_\\-]+/);
                if (m2) return m2[0];
                return null;
            }""")
            if found:
                return found.strip()
        except Exception as e:
            log.info("JS extract error: %s", e)

        # 2. Резервный поиск через Python по HTML
        try:
            html = self._page.content().replace("\\/", "/")
            m = SUB_RE.search(html)
            if m:
                return m.group(0)
        except Exception:
            pass

        return None

    def _has_active_tariff(self) -> bool:
        try:
            txt = self._page.locator("body").inner_text(timeout=3000)
            return ("дня осталось" in txt) or ("Действует до" in txt) or ("Попробовать бесплатно" not in txt and "Ссылка на подписку" in txt)
        except Exception:
            return False

    def _activate_trial(self):
        # Пробуем нажать «Попробовать бесплатно» обычным способом Playwright, с запасным JS-кликом
        for _ in range(3):
            try:
                btn = self._page.get_by_text("Попробовать бесплатно", exact=False).first
                if btn.is_visible(timeout=3000):
                    btn.click(timeout=5000)
                    log.info("Нажата кнопка «Попробовать бесплатно» (locator)")
                    self._page.wait_for_timeout(5000)
                    if self._has_active_tariff() or self._extract_key():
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
                    if self._has_active_tariff() or self._extract_key():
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

            # Если пробный тариф ещё не активирован — жмём кнопку
            if not self._has_active_tariff():
                self._activate_trial()

            # Ждём появления ссылки в кабинете
            for attempt in range(12):
                key = self._extract_key()
                if key:
                    return key

                log.info("Chik: ждём ссылку... (%d)", attempt + 1)
                self._page.wait_for_timeout(3000)

                # Если тариф так и не активировался — пробуем нажать кнопку ещё раз
                if attempt in (4, 8) and not self._has_active_tariff():
                    self._activate_trial()

        with open(f"debug_{self.name}_cabinet.html", "w", encoding="utf-8") as f:
            f.write(self._page.content())
        raise RuntimeError("Ключ подписки не найден. См. debug_*_cabinet.html")

    def close(self):
        if self._browser:
            self._browser.close()
        if self._pw:
            self._pw.stop()
