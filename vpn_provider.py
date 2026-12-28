import re
import logging
from playwright.sync_api import sync_playwright

log = logging.getLogger(__name__)

NET_HOOK = """
(() => {
    window.__captured = [];
    const origFetch = window.fetch;
    window.fetch = async (...args) => {
        const res = await origFetch(...args);
        try {
            const t = await res.clone().text();
            if (t && t.includes('sub.chik-chirikvpn.com')) window.__captured.push(t);
        } catch(e) {}
        return res;
    };
    const origOpen = XMLHttpRequest.prototype.open;
    const origSend = XMLHttpRequest.prototype.send;
    XMLHttpRequest.prototype.open = function(m, u) {
        this._url = u;
        return origOpen.apply(this, arguments);
    };
    XMLHttpRequest.prototype.send = function() {
        this.addEventListener('load', function() {
            try {
                if (this.responseText && this.responseText.includes('sub.chik-chirikvpn.com'))
                    window.__captured.push(this.responseText);
            } catch(e) {}
        });
        return origSend.apply(this, arguments);
    };
})();
"""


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
        ctx.add_init_script(NET_HOOK)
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
        # 1. Перехваченные сетевые ответы
        try:
            resp = self._page.evaluate("() => window.__captured || []")
            for item in resp:
                if isinstance(item, str) and "sub.chik-chirikvpn.com" in item:
                    m = re.search(r'https?://sub\.chik-chirikvpn\.com[^\s"\'<>\\]+', item)
                    if m:
                        return m.group(0)
        except Exception:
            pass

        # 2. Ищем блок "Ссылка на подписку" в DOM
        try:
            sub_val = self._page.evaluate("""() => {
                const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
                let node;
                while ((node = walker.nextNode())) {
                    if ((node.nodeValue || '').includes('Ссылка на подписку')) {
                        let el = node.parentElement;
                        for (let i = 0; i < 6 && el; i++) {
                            const inp = el.querySelector('input, textarea');
                            if (inp && inp.value && inp.value.includes('sub.chik-chirikvpn.com')) return inp.value;
                            const a = el.querySelector('a[href]');
                            if (a && a.href && a.href.includes('sub.chik-chirikvpn.com')) return a.href;
                            const txt = (el.innerText || '').match(/https?:\\/\\/[^\\s]+/);
                            if (txt && txt[0].includes('sub.chik-chirikvpn.com')) return txt[0];
                            el = el.parentElement;
                        }
                    }
                }
                const all = Array.from(document.querySelectorAll('*'));
                for (const el of all) {
                    if (el.innerText && el.innerText.includes('sub.chik-chirikvpn.com')) {
                        const m = el.innerText.match(/https?:\\/\\/[^\\s]+/);
                        if (m) return m[0];
                    }
                    if (el.value && el.value.includes('sub.chik-chirikvpn.com')) return el.value;
                    if (el.href && el.href.includes('sub.chik-chirikvpn.com')) return el.href;
                }
                return null;
            }""")
            if sub_val:
                return sub_val.strip().strip('",\'')
        except Exception:
            pass

        # 3. Поиск в HTML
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
                self._page.wait_for_timeout(4000)

            for attempt in range(15):
                key = self._extract_key()
                if key:
                    return key
                log.info("Chik: ждём ссылку... (%d)", attempt + 1)
                self._page.wait_for_timeout(3000)

            try:
                self._page.goto("https://chik-chirikvpn.com/cabinet", wait_until="domcontentloaded", timeout=30000)
                self._page.wait_for_timeout(4000)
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
