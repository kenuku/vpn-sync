"""Gayka VPN (gayka.me) — pure-HTTP provider driver ("driver": "api").

Flow reverse-engineered from the app.gayka.me JS bundle (2027-01-01) and
partially verified live against the production API:

  1. POST {api}/cabinet/auth/email/register/standalone
        {"email": ..., "password": <random>, "language": "ru"}
     → 200 {"message": "Verification email sent...", "requires_verification": true}
       (requires_verification=false → account is live immediately; we then
       log in with the same credentials via /email/login)
  2. The verification email contains a link with a token. Confirm with:
        POST {api}/cabinet/auth/email/verify  {"token": ***
     → {"access_token": "***", "refresh_token": "***", ...}
  3. POST {api}/cabinet/subscription/trial  {}          (Bearer access_token)
     → activates the free trial ("Trial already used" is tolerated)
  4. GET  {api}/cabinet/subscription                    (Bearer access_token)
     → {"subscription": {"subscription_url": ..., "display_link": ...,
        "hide_link": ..., "happ_scheme_link": ..., traffic/expires fields}}

IMPORTANT — email constraint (verified live 2027-01-01):
  gayka.me rejects disposable-email domains at registration with
  400 {"detail": "Disposable email addresses are not allowed"}.
  Guerrilla Mail (the Chik-Chirik backend) is BLOCKED, as are mail.tm,
  mailinator, temp-mail.org, yopmail, throwawaymail, maildrop.cc,
  getairmail, 10minutemail (standard ~12.7k-domain blocklist).
  tempmail.lol's rotating pool domains are ALSO blocked (live-verified:
  alys863016@7v3.zombierecord.com -> 400) and free-tier pool domains
  are not selectable, so tempmail.lol cannot serve gayka.
  SmailPro (smailpro.com, backend "smailpro") hands out addresses on
  REAL gmail.com domains — gayka accepts those (user verified a
  successful trial registration with one, 2027-01-01). It requires a
  paid-credits API key in SMAILPRO_API_KEY.

The registration endpoint also rate-limits (~5-6 attempts per short window
→ HTTP 429 "Too many requests"); _post retries 429 with backoff.
"""
import logging
import random
import re
import string
import time

import httpx

log = logging.getLogger(__name__)

# Verification link formats (the exact format is unconfirmed until the first
# live registration — the SPA has a /verify-email route, so we accept both
# query-param and path-token shapes):
TOKEN_PARAM_RE = re.compile(
    r"[?&](?:token|code)=([A-Za-z0-9_\-\.]{8,200})"
)
VERIFY_PATH_RE = re.compile(
    r"/verify-email/([A-Za-z0-9_\-\.]{8,200})"
)

LEGAL_DOC_CONSENT_HINT = "согласие"


class GaykaError(RuntimeError):
    def __init__(self, status: int, body: str):
        super().__init__(f"HTTP {status}: {body[:300]}")
        self.status = status
        self.body = body


def extract_verify_token(msg: dict):
    """Pull the verification token out of an email message, or None."""
    import html as _html
    text = _html.unescape(
        f"{msg.get('subject') or ''}\n{msg.get('text') or ''}"
    )
    m = TOKEN_PARAM_RE.search(text) or VERIFY_PATH_RE.search(text)
    return m.group(1) if m else None


class GaykaProvider:
    """Driver interface for run_trial.py (register/confirm_from_message/finish)."""

    def __init__(self, cfg: dict, headless=True):  # headless unused (no browser)
        self.cfg = cfg
        self.api = cfg["api_base"].rstrip("/")
        self.site = cfg.get("site_url", "https://app.gayka.me")
        self.name = "gayka"
        self.client = httpx.Client(
            timeout=30.0,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/122.0.0.0 Safari/537.36"
                ),
                "Accept": "application/json",
                "Origin": self.site,
                "Referer": self.site + "/",
            },
        )
        self.email = None
        self.password = None
        self.access_token = None
        self.refresh_token = None
        self._auto_logged_in = False

    # ------------------------------------------------------------------ #
    # driver interface
    # ------------------------------------------------------------------ #
    def register(self, email: str):
        self.email = email
        self.password = "".join(
            random.choices(string.ascii_letters + string.digits, k=16)
        )
        payload = {"email": email, "password": self.password, "language": "ru"}
        try:
            data = self._post("/cabinet/auth/email/register/standalone", payload)
        except GaykaError as e:
            if e.status == 422 and LEGAL_DOC_CONSENT_HINT not in e.body:
                # maybe registration demands legal-document consent — retry once
                docs = self._required_legal_docs()
                if docs:
                    payload["accepted_legal_documents"] = docs
                    data = self._post("/cabinet/auth/email/register/standalone", payload)
                else:
                    raise
            else:
                raise

        if data.get("requires_verification") is False:
            # Account is live without email confirmation — log in directly.
            tokens = self._post("/cabinet/auth/email/login",
                                {"email": email, "password": self.password})
            self._set_tokens(tokens)
            self._auto_logged_in = True
            log.info("gayka: регистрация без подтверждения, выполнен вход")
        else:
            self._auto_logged_in = False
            log.info("gayka: письмо подтверждения отправлено на %s", email)

    @staticmethod
    def message_predicate(msg) -> bool:
        return extract_verify_token(msg) is not None

    def confirm_from_message(self, msg):
        if self._auto_logged_in:
            return
        token = extract_verify_token(msg)
        if not token:
            raise RuntimeError(
                "В письме подтверждения нет ссылки/токена. Тело: "
                + (msg.get("text") or "")[:300]
            )
        data = self._post("/cabinet/auth/email/verify", {"token": token})
        self._set_tokens(data)
        log.info("gayka: почта подтверждена")

    def finish(self) -> str:
        self.activate_trial()
        return self.get_subscription()

    def close(self):
        self.client.close()

    # ------------------------------------------------------------------ #
    # API helpers
    # ------------------------------------------------------------------ #
    def _set_tokens(self, data: dict):
        if not isinstance(data, dict) or not data.get("access_token"):
            raise RuntimeError(f"gayka: неожиданный ответ без access_token: {str(data)[:200]}")
        self.access_token = data["access_token"]
        self.refresh_token = data.get("refresh_token")

    def _headers(self, auth: bool = True):
        h = {"Content-Type": "application/json"}
        if auth and self.access_token:
            h["Authorization"] = f"Bearer {self.access_token}"
        return h

    def _post(self, path: str, payload: dict, auth: bool = False,
              retries_429: int = 3):
        for attempt in range(1, retries_429 + 2):
            r = self.client.post(self.api + path, json=payload,
                                 headers=self._headers(auth))
            if r.status_code == 429 and attempt <= retries_429:
                wait = 20 * attempt
                log.warning("gayka: 429 на %s — ждём %ds (попытка %d)",
                            path, wait, attempt)
                time.sleep(wait)
                continue
            break
        if r.status_code >= 400:
            raise GaykaError(r.status_code, r.text or "")
        try:
            return r.json() if r.text else {}
        except ValueError:
            return {}

    def _get(self, path: str):
        r = self.client.get(self.api + path, headers=self._headers(auth=True))
        if r.status_code >= 400:
            raise GaykaError(r.status_code, r.text or "")
        try:
            return r.json() if r.text else {}
        except ValueError:
            return {}

    def _required_legal_docs(self):
        """Document ids the API demands at registration (currently none)."""
        try:
            r = self.client.get(self.api + "/cabinet/info/legal-consent",
                                params={"language": "ru"},
                                headers=self._headers(auth=False))
            if r.status_code >= 400:
                return None
            data = r.json()
            if not data.get("required"):
                return None
            docs = []
            for d in data.get("documents") or []:
                docs.append(d if isinstance(d, str) else d.get("key"))
            return [d for d in docs if d] or None
        except Exception:
            return None

    # ------------------------------------------------------------------ #
    # trial + subscription
    # ------------------------------------------------------------------ #
    def activate_trial(self):
        try:
            self._post("/cabinet/subscription/trial", {}, auth=True)
            log.info("gayka: пробный период активирован")
        except GaykaError as e:
            low = e.body.lower()
            if "already" in low:
                # "Trial already used" / "You already have an active
                # subscription" — a subscription exists, that's fine.
                log.info("gayka: подписка уже активна (%s)", e.body[:120])
            else:
                raise

    def get_subscription(self) -> str:
        data = self._get("/cabinet/subscription")
        sub = data.get("subscription") if isinstance(data, dict) else None
        if sub is None and isinstance(data, dict) and "subscription_url" in data:
            sub = data  # defensive: some responses may not be wrapped
        if not isinstance(sub, dict) or not sub:
            raise RuntimeError(f"gayka: пустой ответ /cabinet/subscription: {str(data)[:200]}")
        if sub.get("hide_link"):
            raise RuntimeError("gayka: ссылка на подписку скрыта администратором")
        url = sub.get("subscription_url") or sub.get("display_link")
        if not url:
            raise RuntimeError(
                "gayka: в ответе нет subscription_url; ключи: "
                + ", ".join(sorted(sub.keys()))
            )
        return str(url)