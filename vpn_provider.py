import re
import time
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

    def _diagnose(self, stage: str):
        try:
            url = self._page.url
        except Exception:
            url = "?"
        try:
            inputs = self._page.evaluate("""() => Array.from(document.querySelectorAll('input, textarea')).map(el => ({
                type: el.type || '', name: el.name || '', id: el.id || '',
                ph: el.placeholder || '', val: (el.value || '').slice(0, 60)
            }))""")
        except Exception:
            inputs = []
        try:
            buttons = self._page.evaluate("""() => Array.from(document.querySelectorAll('button, [role=button]')).map(el => ({
                text: (el.innerText || '').trim().slice(0, 60), type: el.type || '', id: el.id || ''
            }))""")
        except Exception:
            buttons = []
        try:
            text = self._page.locator("body").inner_text(timeout=3000)[:800].replace("\n", " | ")
        except Exception:
            text = ""
        log.info("=== DIAG %s ===", stage)
        log.info("URL: %s", url)
        log.info("INPUTS: %s", inputs)
        log.info("BUTTONS: %s", buttons)
        log.info("TEXT: %s", text)

    def _fill(self, selector: str, value: str):
        self._page.locator(selector).first.fill(value)

    def _fill_code(self, code: str) -> bool:
        # 1. Если код вводится в 6 отдельных окошек (Chik-Chirik)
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

        # 2. Обычное одно поле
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
        self._diagnose("after_register")

    def confirm(self, code: str):
        self._page.wait_for_timeout(1500)
        used_otp = self._fill_code(code)
        self._page.wait_for_timeout(1500)

        if used_otp:
            # На сайте с 6 окошками форма обычно отправляется сама после последней цифры
            self._page.keyboard.press("Enter")
        else:
            self._click(self.sel["code_submit"], timeout=5000)

        self._page.wait_for_timeout(5000)
        self._diagnose("after_confirm")

    def _extract_key(self):
        # 1. Ищем в полях, ссылках и data-атрибутах
        try:
            candidates = self._page.evaluate("""() => {
                const res = [];
                document.querySelectorAll('input, textarea').forEach(el => {
                    if (el.value && el.value.length > 10) res.push(el.value);
                });
                document.querySelectorAll('a[href]').forEach(el => {
                    const h = el.getAttribute('href');
                    if (h && h.length > 10) res.push(h);
                });
                document.querySelectorAll('[data-clipboard-text], [data-url], [data-link]').forEach(el => {
                    const v = el.getAttribute('data-clipboard-text') || el.getAttribute('data-url') || el.getAttribute('data-link');
                    if (v) res.push(v);
                });
                document.querySelectorAll('pre, code').forEach(el => {
                    if (el.innerText && el.innerText.length > 15) res.push(el.innerText.trim());
                });
                return res;
            }""")
        except Exception:
            candidates = []

        for val in candidates:
            val = val.strip()
            if any(val.startswith(p) for p in ("vless://", "vmess://", "trojan://", "ss://", "hy2://", "tuic://")):
                return val
            if re.search(r'\.(jpg|jpeg|png|webp|svg|gif|ico|css|js)(\?|$)', val, re.I):
                continue
            if '/og/' in val:
                continue
            if re.search(r'https?://[^\s"\'<>]+', val):
                if re.search(r'(sub|key|token|config|clash|vless|vmess|trojan|chatwood|nexelvpn)', val, re.I):
                    return val

        # 2. Ищем в HTML страницы
        try:
            body_html = self._page.locator("body").inner_html()
        except Exception:
            body_html = self._page.content()

        patterns = [
            r'(vless://[^\s"\'<>]+)',
            r'(vmess://[^\s"\'<>]+)',
            r'(trojan://[^\s"\'<>]+)',
            r'(ss://[^\s"\'<>]+)',
            r'(https?://[^\s"\'<>]+(?:sub|subscription|key|token|config|clash|chatwood)[^\s"\'<>]*)',
        ]
        for pat in patterns:
            for m in re.finditer(pat, body_html, re.I):
                url = m.group(1).strip()
                if re.search(r'\.(jpg|jpeg|png|webp|svg|gif|ico|css|js)(\?|$)', url, re.I):
                    continue
                if '/og/' in url:
                    continue
                return url
        return None

    def get_subscription(self) -> str:
        self._page.wait_for_timeout(3000)

        # Если на странице есть кнопка получения бесплатного ключа — жмём её
        for _ in range(10):
            key = self._extract_key()
            if key:
                return key

            try:
                body_text = self._page.locator("body").inner_text(timeout=3000)
            except Exception:
                body_text = ""

            clicked = False
            if "Получить 5 дней" in body_text or "Готовим ключ" in body_text or "КЛЮЧА ПОКА НЕТ" in body_text:
                for sel in [
                    "button:has-text('Получить 5 дней')",
                    "button:has-text('Получить')",
                    "button:has-text('Готовим ключ')",
                ]:
                    try:
                        btn = self._page.locator(sel).first
                        if btn.is_visible():
                            btn.click(timeout=3000)
                            clicked = True
                            break
                    except Exception:
                        pass

            self._page.wait_for_timeout(3000 if clicked else 2000)

            # Иногда ключ появляется только после перезагрузки кабинета
            try:
                if "cabinet" in self._page.url:
                    self._page.reload(wait_until="domcontentloaded", timeout=30000)
                    self._page.wait_for_timeout(2000)
            except Exception:
                pass

        key = self._extract_key()
        if key:
            return key

        self._diagnose("get_subscription_failed")
        with open(f"debug_{self.name}_cabinet.html", "w", encoding="utf-8") as f:
            f.write(self._page.content())
        raise RuntimeError("Ключ подписки не найден. См. debug_*_cabinet.html")

    def close(self):
        if self._browser:
            self._browser.close()
        if self._pw:
            self._pw.stop()
