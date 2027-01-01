"""Browser-based VPN provider driver (Playwright).

Originally hardwired for Chik-Chirik; now fully config-driven so any
"driver": "browser" provider in config.PROVIDERS can reuse it. All
provider-specific strings (subscription host, button texts, cabinet URL)
come from the provider config — see config.py for the field list.

The public interface used by run_trial.py is BrowserDriver at the bottom
of this file: register() → message_predicate()/confirm_from_message() →
finish().
"""
import html
import logging
import re

from playwright.sync_api import sync_playwright

from temp_mail import CODE_RE, has_code

log = logging.getLogger(__name__)

# Хвостовые кавычки/скобки/HTML-мусор, которые Site иногда приклеивает к ссылке
TRAILING_JUNK_RE = re.compile(r'["\'<>\\)\]},;]+$')


class VPNProvider:
    def __init__(self, cfg: dict, headless=True):
        self.cfg = cfg
        self.sel = cfg["selectors"]
        self.name = cfg["name"].replace(" ", "_").lower()
        self.headless = headless
        self.sub_host = cfg.get("sub_host", "")
        self.capture_hosts = cfg.get("capture_hosts", [])
        self.trial_button_text = cfg.get("trial_button_text", "")
        self.connect_button_text = cfg.get("connect_button_text", "")
        self.active_indicators = cfg.get("active_indicators", [])
        self.cabinet_url = cfg.get("cabinet_url", "")
        # Берём ссылку подписки целиком и аккуратно срезаем хвостовой мусор
        self.sub_re = re.compile(
            r'https?://' + re.escape(self.sub_host) + r'/[A-Za-z0-9_\-./?=&%]+'
        )
        self._pw = None
        self._browser = None
        self._page = None
        self._captured = []

    def _start(self):
        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(headless=self.headless)
        ctx = self._browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/122.0.0.0 Safari/537.36"
            )
        )
        try:
            ctx.grant_permissions(["clipboard-read", "clipboard-write"])
        except Exception:
            pass
        self._page = ctx.new_page()
        self._page.on("response", self._on_response)

    def _on_response(self, response):
        try:
            url = response.url or ""
            if any(h in url for h in self.capture_hosts):
                txt = response.text()
                if txt and self.sub_host and self.sub_host in txt:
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

    def _normalize_sub(self, raw_url: str) -> str:
        cleaned = TRAILING_JUNK_RE.sub("", raw_url.strip())
        if cleaned.endswith("&amp"):
            cleaned = cleaned[:-4]
        return cleaned

    def _clean_and_find(self, raw: str):
        if not raw:
            return None
        s = raw.replace("\\/", "/")
        s = html.unescape(s)
        candidates = [
            s,
            re.sub(r"\s+", "", s),
            re.sub(r"<[^>]+>", " ", s),
        ]
        for cand in candidates:
            m = self.sub_re.search(cand)
            if m:
                url = self._normalize_sub(m.group(0))
                if len(url) > len(f"https://{self.sub_host}/"):
                    return url
        return None

    def _extract_key(self):
        for item in self._captured:
            key = self._clean_and_find(item)
            if key:
                return key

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
                document.querySelectorAll('[data-clipboard-text], [data-url], [data-link], [data-sub], [title], [aria-label]').forEach(el => {
                    for (const attr of ['data-clipboard-text', 'data-url', 'data-link', 'data-sub', 'title', 'aria-label']) {
                        const v = el.getAttribute(attr);
                        if (v) arr.push(v);
                    }
                });
                if (document.body) {
                    arr.push(document.body.innerText || '');
                    arr.push(document.body.textContent || '');
                }
                if (document.documentElement) arr.push(document.documentElement.innerHTML || '');
                return arr;
            }""")
            for item in items:
                key = self._clean_and_find(item)
                if key:
                    return key
        except Exception as e:
            log.info("JS extract error: %s", e)

        try:
            key = self._clean_and_find(self._page.content())
            if key:
                return key
        except Exception:
            pass

        return None

    def _has_active_tariff(self) -> bool:
        try:
            txt = self._page.locator("body").inner_text(timeout=3000)
            return any(ind in txt for ind in self.active_indicators)
        except Exception:
            return False

    def _js_click_trial(self):
        try:
            clicked = self._page.evaluate("""(needle) => {
                const els = Array.from(document.querySelectorAll('button, a, [role=button], div[onclick]'));
                const el = els.find(e => {
                    const r = e.getBoundingClientRect();
                    if (r.width === 0 || r.height === 0) return false;
                    const t = (e.innerText || '').toLowerCase();
                    return t.includes(needle);
                });
                if (el) {
                    el.scrollIntoView({block: 'center'});
                    el.click();
                    return (el.innerText || '').trim().slice(0, 60);
                }
                return null;
            }""", self.trial_button_text)
            if clicked:
                log.info("JS clicked: %s", clicked.replace("\n", " / "))
            return clicked
        except Exception as e:
            log.info("JS click error: %s", e)
            return None

    def _activate_trial(self):
        for attempt in range(1, 5):
            self._js_click_trial()
            for _ in range(6):
                self._page.wait_for_timeout(2000)
                if self._extract_key() or self._has_active_tariff():
                    return True
            try:
                txt = self._page.locator("body").inner_text(timeout=3000)
                log.info("Текст после клика (%d): %s", attempt, txt[-300:].replace("\n", " | "))
            except Exception:
                pass
        return False

    def get_subscription(self) -> str:
        self._page.wait_for_timeout(3000)

        key = self._extract_key()
        if key:
            return key

        if not self._has_active_tariff():
            self._activate_trial()

        for attempt in range(15):
            key = self._extract_key()
            if key:
                return key

            # Закрываем боковое окно и пробуем открыть экран с «Подключить VPN»
            if attempt in (1, 5, 9):
                try:
                    self._page.evaluate("""(connectText) => {
                        const btns = Array.from(document.querySelectorAll('button, a, [role=button]'));
                        const closeBtn = btns.find(b =>
                            (b.innerText || '').trim() === '×' ||
                            (b.getAttribute('aria-label') || '').toLowerCase().includes('close')
                        );
                        if (closeBtn) closeBtn.click();
                        const connectBtn = btns.find(b =>
                            (b.innerText || '').toLowerCase().includes(connectText)
                        );
                        if (connectBtn) {
                            connectBtn.scrollIntoView({block: 'center'});
                            connectBtn.click();
                        }
                    }""", self.connect_button_text)
                    self._page.wait_for_timeout(2000)
                except Exception:
                    pass

            if attempt in (3, 7) and not self._has_active_tariff():
                self._activate_trial()

            if attempt == 10 and self._has_active_tariff() and self.cabinet_url:
                try:
                    log.info("%s: перезагружаем кабинет...", self.name)
                    self._page.goto(
                        self.cabinet_url,
                        wait_until="domcontentloaded",
                        timeout=30000,
                    )
                    self._page.wait_for_timeout(4000)
                except Exception:
                    pass

            log.info("%s: ждём ссылку... (%d)", self.name, attempt + 1)
            self._page.wait_for_timeout(3000)

        html_dump = self._page.content()
        with open(f"debug_{self.name}_cabinet.html", "w", encoding="utf-8") as f:
            f.write(html_dump)

        if self.sub_host:
            snippets = re.findall(r'.{0,60}' + re.escape(self.sub_host) + r'.{0,60}', html_dump)
            if snippets:
                log.info("Найдены фрагменты с %s: %s", self.sub_host, snippets[:5])

        raise RuntimeError("Ключ подписки не найден. См. debug_*_cabinet.html")

    def close(self):
        if self._browser:
            self._browser.close()
        if self._pw:
            self._pw.stop()


class BrowserDriver:
    """Driver interface for run_trial.py, wrapping the Playwright flow.

    Lifecycle: register(email) → wait for the email → confirm_from_message(msg)
    → finish() returns the subscription URL.
    """

    def __init__(self, cfg: dict, headless=True):
        self.vpn = VPNProvider(cfg, headless=headless)

    def register(self, email: str):
        self.vpn.register(email)

    @staticmethod
    def message_predicate(msg) -> bool:
        return has_code(msg)

    def confirm_from_message(self, msg):
        m = CODE_RE.search(msg.get("text") or "")
        if not m:
            raise RuntimeError("В письме нет числового кода подтверждения")
        self.vpn.confirm(m.group(1))

    def finish(self) -> str:
        return self.vpn.get_subscription()

    def close(self):
        self.vpn.close()