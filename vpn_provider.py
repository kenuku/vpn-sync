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

    def _click(self, selector: str):
        self._page.locator(selector).first.click()

    def register(self, email: str):
        self._start()
        # Ждём только готовности DOM, а не полной остановки сети, и даём 60 секунд
        self._page.goto(self.cfg["signup_url"], wait_until="domcontentloaded", timeout=60000)
        self._page.screenshot(path=f"debug_{self.name}_1_signup.png", full_page=True)
        self._fill(self.sel["email"], email)
        self._click(self.sel["submit"])
        self._page.wait_for_timeout(2500)
        self._page.screenshot(path=f"debug_{self.name}_2_after_submit.png", full_page=True)

    def confirm(self, code: str):
        self._fill(self.sel["code_input"], code)
        if self.sel.get("code_submit"):
            self._click(self.sel["code_submit"])
        self._page.wait_for_timeout(4000)
        self._page.screenshot(path=f"debug_{self.name}_3_after_code.png", full_page=True)

    def get_subscription(self) -> str:
        html = self._page.content()
        patterns = [
            r'(vless://[^\s"\'<>]+)',
            r'(vmess://[^\s"\'<>]+)',
            r'(trojan://[^\s"\'<>]+)',
            r'(ss://[^\s"\'<>]+)',
            r'(https?://[^\s"\'<>]+(?:sub|subscription|key)[^\s"\'<>]*)',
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
