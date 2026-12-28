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
            res.clone().text().then(t => {
                if (t && t.length < 200000) window.__captured.push(t);
            }).catch(()=>{});
        } catch(e) {}
        return res;
    };
    const origOpen = XMLHttpRequest.prototype.open;
    const origSend = XMLHttpRequest.prototype.send;
    XMLHttpRequest.prototype.open = function(method, url) {
        this._url = url;
        return origOpen.apply(this, arguments);
    };
    XMLHttpRequest.prototype.send = function() {
        this.addEventListener('load', function() {
            try {
                if (this.responseText && this.responseText.length < 200000)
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

    def _diagnose(self, stage: str):
        try:
            url = self._page.url
        except Exception:
            url = "?"
        try:
            inputs = self._page.evaluate("""() => Array.from(document.querySelectorAll('input, textarea')).map(el => ({
                type: el.type || '', name: el.name || '', id: el.id || '',
                ph: el.placeholder || '', val: (el.value || '').slice(0, 80)
            }))""")
        except Exception:
            inputs = []
        try:
            text = self._page.locator("body").inner_text(timeout=3000)[:700].replace("\n", " | ")
        except Exception:
            text = ""
        log.info("=== DIAG %s ===", stage)
        log.info("URL: %s", url)
        log.info("INPUTS: %s", inputs)
        log.info("TEXT: %s", text)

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
        """Безопасный клик через JS: короткие слова только по точному совпадению."""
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
        self._diagnose("after_register")

    def confirm(self, code: str):
        self._page.wait_for_timeout(1500)
        used_otp = self._fill_code(code)
        self._page.wait_for_timeout(1500)

        if used_otp:
            self._page.keyboard.press("Enter")
        else:
            self._click(self.sel["code_submit"], timeout=5000)

        self._page.wait_for_timeout(5000)
        self._diagnose("after_confirm")

    def _is_good_key(self, val: str) -> bool:
        val = val.strip()
        if not val or len(val) < 15:
            return False
        low = val.lower()
        if any(x in low for x in ("chatwood", "widget?website_token", "telegram", "javascript:", "mailto:")):
            return False
        if re.search(r'\.(jpg|jpeg|png|webp|svg|gif|ico|css|js|woff|woff2|ttf)(\?|$)', low):
            return False
        if '/og/' in low:
            return False
        if any(val.startswith(p) for p in ("vless://", "vmess://", "trojan://", "ss://", "hy2://", "tuic://", "wireguard://")):
            return True
        if re.search(r'https?://[^\s"\'<>]+(?:/sub/|/subscription|/subscribe|/api/sub|/link/|/key/|/token=|/connect/|clash|v2ray|outline|wireguard|wg=|config/)[^\s"\'<>]*', val, re.I):
            return True
        return False

    def _scan_text_for_key(self, raw_text: str):
        if not raw_text:
            return None
        text = raw_text.replace("\\/", "/")
        patterns = [
            r'(vless://[^\s"\'<>]+)',
            r'(vmess://[^\s"\'<>]+)',
            r'(trojan://[^\s"\'<>]+)',
            r'(ss://[^\s"\'<>]+)',
            r'(hy2://[^\s"\'<>]+)',
            r'(tuic://[^\s"\'<>]+)',
            r'(https?://[^\s"\'<>]+(?:/sub/|/subscription|/subscribe|/api/sub|/link/|/key/|/token=|/connect/|clash|v2ray|outline|wireguard|wg=|config/)[^\s"\'<>]*)',
        ]
        for pat in patterns:
            for m in re.finditer(pat, text, re.I):
                url = m.group(1).strip().strip('",\'')
                if self._is_good_key(url):
                    return url
        return None

    def _extract_key(self):
        # 1. Перехваченные сетевые ответы (самый надёжный способ)
        try:
            captured = self._page.evaluate("() => window.__captured || []")
            for item in captured:
                if isinstance(item, str):
                    key = self._scan_text_for_key(item)
                    if key:
                        return key
        except Exception:
            pass

        # 2. Поля, ссылки, data-атрибуты, pre/code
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
                document.querySelectorAll('[data-clipboard-text], [data-url], [data-link], [data-sub]').forEach(el => {
                    const v = el.getAttribute('data-clipboard-text') || el.getAttribute('data-url')
                           || el.getAttribute('data-link') || el.getAttribute('data-sub');
                    if (v) res.push(v);
                });
                document.querySelectorAll('pre, code, .subscription, .key, .link').forEach(el => {
                    if (el.innerText && el.innerText.length > 15) res.push(el.innerText.trim());
                });
                return res;
            }""")
        except Exception:
            candidates = []

        for val in candidates:
            if self._is_good_key(val):
                return val.strip()

        # 3. HTML страницы
        try:
            body_html = self._page.locator("body").inner_html()
        except Exception:
            body_html = self._page.content()
        key = self._scan_text_for_key(body_html)
        if key:
            return key
        return None

    def _body_text(self) -> str:
        try:
            return self._page.locator("body").inner_text(timeout=3000)
        except Exception:
            return ""

    def get_subscription(self) -> str:
        self._page.wait_for_timeout(3000)

        # --- NexelVPN ---
        if "nexel" in self.name:
            clicked_once = False
            for attempt in range(15):
                key = self._extract_key()
                if key:
                    return key

                body = self._body_text()

                # Если кнопка в состоянии "Готовим ключ" — просто ждём, не жмём и не перезагружаем
                if "Готовим ключ" in body or "Готовим" in body:
                    log.info("Nexel: ждём генерацию ключа... (%d)", attempt + 1)
                    self._page.wait_for_timeout(3000)
                    continue

                if not clicked_once and ("Получить 5 дней" in body or "КЛЮЧА ПОКА НЕТ" in body):
                    clicked = self._js_click_text(["Получить 5 дней бесплатно", "Получить 5 дней", "Получить ключ"])
                    if clicked:
                        clicked_once = True
                        self._page.wait_for_timeout(4000)
                        continue

                # Если ключ уже появился, могли быть кнопки «Показать / Скопировать»
                self._js_click_text(["Показать ключ", "Скопировать ключ", "Показать ссылку"])
                self._page.wait_for_timeout(3000)

        # --- Chik-Chirik VPN ---
        elif "chik" in self.name:
            key = self._extract_key()
            if key:
                return key

            body = self._body_text()
            if "Попробовать бесплатно" in body:
                self._js_click_text(["Попробовать бесплатно"])
                self._page.wait_for_timeout(5000)

                key = self._extract_key()
                if key:
                    return key

                # Если открылось модальное окно подтверждения
                self._js_click_text(["Активировать", "Подтвердить", "Продолжить", "Получить"])
                self._page.wait_for_timeout(4000)

            # Если ключа всё ещё нет — заходим в разделы «Подписки» / «Подключить VPN» / «Настройки»
            for label in ["Подписки", "Подключить VPN", "Настройки"]:
                key = self._extract_key()
                if key:
                    return key
                body = self._body_text()
                if label in body:
                    self._js_click_text([label])
                    self._page.wait_for_timeout(4000)
                    key = self._extract_key()
                    if key:
                        return key

            # Иногда на странице подписки есть кнопка «Скопировать / Показать»
            self._js_click_text(["Скопировать ссылку", "Показать ссылку", "Скопировать", "Показать ключ"])
            self._page.wait_for_timeout(4000)

        # --- Общий цикл ожидания/проверки ---
        for _ in range(6):
            key = self._extract_key()
            if key:
                return key
            self._page.wait_for_timeout(3000)

        self._diagnose("get_subscription_failed")
        with open(f"debug_{self.name}_cabinet.html", "w", encoding="utf-8") as f:
            f.write(self._page.content())
        raise RuntimeError("Ключ подписки не найден. См. debug_*_cabinet.html")

    def close(self):
        if self._browser:
            self._browser.close()
        if self._pw:
            self._pw.stop()
