import re
import logging
from playwright.sync_api import sync_playwright

log = logging.getLogger(__name__)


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
        # Перехват всех сетевых ответов
        self._captured = []
        self._page.on("response", self._on_response)

    def _on_response(self, response):
        try:
            url = response.url
            if "chik-chirikvpn.com" in url:
                body = response.text()
                if body and ("sub.chik-chirikvpn.com" in body or "/sub/" in body):
                    self._captured.append(body)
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

    def _js_click_text(self, texts):
        script = """(texts) => {
            const els = Array.from(document.querySelectorAll('button, a, [role=button], div[onclick]'));
            for (const t of texts) {
                const needle = t.toLowerCase().trim();
                const el = els.find(e => {
                    if (e.disabled) return false;
                    const r = e.getBoundingClientRect();
                    if (r.width === 0 || r.height === 0) return false;
                    const txt = (e.innerText || '').toLowerCase().trim();
                    if (!txt) return false;
                    if (needle.length <= 3) return txt === needle;
                    return txt.includes(needle);
                });
                if (el) {
                    el.scrollIntoView({block: 'center'});
                    el.click();
                    return (el.innerText || '').trim().slice(0, 60);
                }
            }
            return null;
        }"""
        try:
            clicked = self._page.evaluate(script, texts)
            if clicked:
                log.info("JS clicked: %s", clicked.replace("\n", " / "))
            return clicked
        except Exception as e:
            log.info("JS click error: %s", e)
            return None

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
        # 1. Из перехваченных сетевых ответов
        for body in self._captured:
            m = re.search(r'https?://sub\.chik-chirikvpn\.com[^\s"\'<>\\]+', body)
            if m:
                return m.group(0)

        # 2. Из DOM
        try:
            sub_val = self._page.evaluate("""() => {
                const all = Array.from(document.querySelectorAll('*'));
                for (const el of all) {
                    if (el.value && typeof el.value === 'string' && el.value.includes('sub.chik-chirikvpn.com'))
                        return el.value;
                    if (el.href && typeof el.href === 'string' && el.href.includes('sub.chik-chirikvpn.com'))
                        return el.href;
                    if (el.innerText && el.innerText.includes('sub.chik-chirikvpn.com')) {
                        const m = el.innerText.match(/https?:\\/\\/[^\\s]+/);
                        if (m) return m[0];
                    }
                }
                return null;
            }""")
            if sub_val:
                return sub_val.strip().strip('",\'')
        except Exception:
            pass

        # 3. Из HTML
        try:
            body_html = self._page.locator("body").inner_html()
            m = re.search(r'https?://sub\.chik-chirikvpn\.com[^\s"\'<>\\]+', body_html)
            if m:
                return m.group(0)
        except Exception:
            pass

        return None

    def _body_text(self) -> str:
        try:
            return self._page.locator("body").inner_text(timeout=3000)
        except Exception:
            return ""

    def get_subscription(self) -> str:
        self._page.wait_for_timeout(3000)

        if "chik" in self.name:
            key = self._extract_key()
            if key:
                return key

            body = self._body_text()
            if "Попробовать бесплатно" in body:
                self._js_click_text(["Попробовать бесплатно"])
                self._page.wait_for_timeout(5000)

            # Ждём активации тарифа и появления ссылки
            for attempt in range(12):
                key = self._extract_key()
                if key:
                    return key

                body = self._body_text()
                # Если тариф уже активирован, но ссылки нет — жмём на кнопки рядом с "Ссылка на подписку"
                if "дня осталось" in body or "Действует до" in body:
                    try:
                        # Пробуем нажать на кнопку "Скопировать" рядом с полем ссылки
                        self._page.evaluate("""() => {
                            const labels = Array.from(document.querySelectorAll('*')).filter(el => (el.innerText || '').includes('Ссылка на подписку'));
                            for (const lab of labels) {
                                let el = lab.parentElement;
                                for (let i = 0; i < 4 && el; i++) {
                                    const btns = el.querySelectorAll('button, a, [role=button], div[onclick]');
                                    if (btns.length > 0) {
                                        btns[0].click();
                                        return;
                                    }
                                    el = el.parentElement;
                                }
                            }
                        }""")
                        self._page.wait_for_timeout(2000)
                    except Exception:
                        pass

                log.info("Chik: ждём ссылку... (%d)", attempt + 1)
                self._page.wait_for_timeout(3000)

            # Если не нашли — перезагружаем кабинет
            try:
                self._page.goto("https://chik-chirikvpn.com/cabinet", wait_until="domcontentloaded", timeout=30000)
                self._page.wait_for_timeout(5000)
                key = self._extract_key()
                if key:
                    return key
            except Exception:
                pass

        with open(f"debug_{self.name}_cabinet.html", "w", encoding="utf-8") as f:
            f.write(self._page.content())
        raise RuntimeError("Ключ подписки не найден. См. debug_*_cabinet.html")

    def close(self):
        if self._browser:
            self._browser.close()
        if self._pw:
            self._pw.stop()
