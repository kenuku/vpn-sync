import re
from playwright.sync_api import sync_playwright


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

    def _click(self, selector: str, timeout: int = 10000):
        try:
            self._page.locator(selector).first.click(timeout=timeout)
        except Exception:
            # Если кнопки нет, форма может отправляться автоматически по нажатию Enter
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
        self._fill(self.sel["code_input"], code)
        self._page.wait_for_timeout(1000)
        self._click(self.sel["code_submit"], timeout=8000)
        self._page.wait_for_timeout(5000)

    def get_subscription(self) -> str:
        # Ждём, пока кабинет прогрузится
        self._page.wait_for_timeout(3000)
        html = self._page.content()
        patterns = [
            r'(vless://[^\s"\'<>]+)',
            r'(vmess://[^\s"\'<>]+)',
            r'(trojan://[^\s"\'<>]+)',
            r'(ss://[^\s"\'<>]+)',
            r'(https?://[^\s"\'<>]+(?:sub|subscription|key|nexel|chik)[^\s"\'<>]*)',
        ]
        for pat in patterns:
            m = re.search(pat, html)
            if m:
                return m.group(1).strip()
        with open(f"debug_{self.name}_cabinet.html", "w", encoding="utf-8") as f:
            f.write(html)
        raise RuntimeError("Ключ подписки не найден. См. debug_*_cabinet.html")

    def close(self):
        if self._browser:
            self._browser.close()
        if self._pw:
            self._pw.stop()
