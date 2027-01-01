"""Temp-mail backends for trial registration.

Each backend implements the same small interface:
    create() -> str                      # a fresh email address
    wait_message(timeout, poll, predicate, timeout_error) -> {"subject", "text"}
    close()

`wait_message` polls the inbox and returns the first message for which
`predicate(msg)` is truthy (predicate=None → first non-welcome message).
Providers decide what a "useful" message is: Chik-Chirik wants a numeric
code, Gayka wants a verification link token.
"""
import os
import re
import time

import httpx

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/122.0.0.0 Safari/537.36"
)

CODE_RE = re.compile(r"(?<!\d)(\d{4,6})(?!\d)")


def has_code(msg) -> bool:
    """Predicate: message body contains a 4–6 digit code."""
    return bool(CODE_RE.search(msg.get("text") or ""))


def message_text(e: dict) -> str:
    """Flatten a message dict to text, KEEPING link targets.

    Naive tag-stripping would delete <a href="..."> URLs whole, and
    verification emails carry their token inside the href — so attribute
    URLs are extracted first and appended.
    """
    body = (e.get("html") or e.get("body") or e.get("text")
            or e.get("content") or "")
    if isinstance(body, list):  # multipart parts
        body = " ".join(str(p) for p in body)
    body = str(body)
    urls = re.findall(r"""(?:href|src)\s*=\s*["']?([^"'\s>]+)""", body)
    text = re.sub(r"<[^>]+>", " ", body)
    if urls:
        text += " " + " ".join(urls)
    return text


class MailTM:
    """Guerrilla Mail API (api.guerrillamail.com).

    Backend names: "guerrilla" (current) / "mailtm" (legacy alias kept because
    the class was originally named after Mail.tm — misleading, not a bug).
    """

    API = "https://api.guerrillamail.com/ajax.php"

    def __init__(self):
        self.client = httpx.Client(
            timeout=30.0,
            headers={"User-Agent": BROWSER_UA},
        )
        self.email = None
        self.sid_token = None

    def create(self) -> str:
        r = self.client.get(
            self.API,
            params={"f": "get_email_address", "lang": "en", "site": "guerrillamail.com"},
        )
        r.raise_for_status()
        data = r.json()
        self.email = data["email_addr"]
        self.sid_token = data["sid_token"]
        return self.email

    def _fetch_messages(self):
        """Yield {"subject", "text"} for every non-welcome message in the inbox."""
        r = self.client.get(
            self.API,
            params={"f": "check_email", "seq": "0", "sid_token": self.sid_token},
        )
        r.raise_for_status()
        for m in r.json().get("list", []):
            subject = m.get("mail_subject") or ""
            if "welcome" in subject.lower():
                continue
            mail_id = m.get("mail_id")
            r2 = self.client.get(
                self.API,
                params={
                    "f": "fetch_email",
                    "email_id": mail_id,
                    "sid_token": self.sid_token,
                },
            )
            r2.raise_for_status()
            body = r2.json().get("mail_body", "") or ""
            text = re.sub(r"<[^>]+>", " ", body)
            yield {"subject": subject, "text": text}

    def wait_message(self, timeout=180, poll=5, predicate=None,
                     timeout_error=None):
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                for msg in self._fetch_messages():
                    if predicate is None or predicate(msg):
                        return msg
            except Exception:
                pass
            time.sleep(poll)
        raise TimeoutError(timeout_error or "Письмо не пришло (Guerrilla Mail)")

    def wait_code(self, timeout=180, poll=5) -> str:
        msg = self.wait_message(
            timeout, poll, predicate=has_code,
            timeout_error="Код не пришёл с почты Guerrilla",
        )
        m = CODE_RE.search(msg["text"])
        if not m:
            raise TimeoutError("Код не пришёл с почты Guerrilla")
        return m.group(1)

    def close(self):
        self.client.close()


class TempMailLol:
    """tempmail.lol inbox API (https://api.tempmail.lol/v2).

    Backend name: "tempmail_lol".

    Contract verified against the official client library (PyPI
    `tempmail-lol` 3.0.0, github.com/tempmail-lol/api-python) and live error
    paths on 2027-01-01:
      POST /v2/inbox/create  {"domain": null, "prefix": null}
          + "Authorization: Bearer <api-key>"  -> {"address", "token"}
          without/with-bad key -> 403 {"error": "an account is required..."}
      GET  /v2/inbox?token=<token>
          -> {"emails": [{from,to,subject,body,html?,date}, ...] | null,
              "expired": bool}
          invalid/expired token -> 404 {"emails": [], "expired": true}
    Since 2025-11-26 inbox creation requires a free-account API key
    (env: TEMPMAIL_LOL_API_KEY). Its domains are NOT on gayka.me's
    disposable-blocklist (unlike Guerrilla Mail), which is why this backend
    exists.
    """

    API = "https://api.tempmail.lol/v2"

    def __init__(self, api_key: str):
        self.client = httpx.Client(
            timeout=30.0,
            headers={
                # the API's own error messages document this UA+header shape
                "User-Agent": "TempMailPythonAPI/3.0",
                "Authorization": f"Bearer {api_key}",
                "Accept": "application/json",
            },
        )
        self.email = None
        self.token = None

    def create(self) -> str:
        last_err = None
        for attempt in (1, 2, 3):
            r = self.client.post(
                f"{self.API}/inbox/create",
                json={"domain": None, "prefix": None},
            )
            if r.status_code == 429:
                last_err = RuntimeError(f"tempmail.lol: 429 rate limit ({r.text[:120]})")
                time.sleep(15 * attempt)
                continue
            if r.status_code in (401, 403):
                raise RuntimeError(
                    f"tempmail.lol отклонил API-ключ (HTTP {r.status_code}): "
                    f"{r.text[:200]}"
                )
            r.raise_for_status()
            data = r.json()
            self.email = data["address"]
            self.token = data["token"]
            return self.email
        raise last_err

    @staticmethod
    def _message_text(e: dict) -> str:
        # kept for backward compat; logic lives at module level so the
        # SmailPro backend shares it
        return message_text(e)

    def wait_message(self, timeout=180, poll=5, predicate=None,
                     timeout_error=None):
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                r = self.client.get(f"{self.API}/inbox",
                                    params={"token": self.token})
                data = r.json() if r.text else {}
                if isinstance(data, dict) and data.get("expired"):
                    # inbox gone / token invalid — polling is pointless
                    raise TimeoutError(
                        timeout_error
                        or "Ящик tempmail.lol истёк или токен недействителен"
                    )
                r.raise_for_status()
                emails = data.get("emails") if isinstance(data, dict) else data
                for e in emails or []:
                    msg = {
                        "subject": e.get("subject") or "",
                        "text": self._message_text(e),
                    }
                    if predicate is None or predicate(msg):
                        return msg
            except TimeoutError:
                raise
            except Exception:
                pass  # transient network/API hiccup — keep polling
            time.sleep(poll)
        raise TimeoutError(timeout_error or "Письмо не пришло (tempmail.lol)")

    def close(self):
        self.client.close()


class SmailPro:
    """Sonjj/SmailPro real-Gmail inbox API (https://app.sonjj.com/v1).

    Backend name: "smailpro".

    Unlike disposable-domain temp mail, SmailPro hands out addresses on
    REAL provider domains (pool of ~3000 Gmail + ~11000 Outlook accounts;
    addresses are dot-variants, e.g. name.N@gmail.com — Gmail ignores the
    dot, so mail lands in an owned mailbox). That is why gayka.me accepts
    them: gmail.com is not a disposable domain (user verified a successful
    gayka trial registration with a smailpro gmail address, 2027-01-01).

    Contract from the official docs (sonjj.com/docs, fetched 2027-01-01);
    auth is a single "X-Api-Key" header, credits charged only on HTTP 200:
      GET /v1/temp_gmail/random?type=alias|real
          -> {"email", "timestamp", "type"}                (0.5 credits)
      GET /v1/temp_gmail/inbox?email=<addr>&timestamp=<ts>
          -> {"messages": [{mid, textDate, textFrom,
                            textSubject, textTo}]}          (0.05 credits)
      GET /v1/temp_gmail/message?email=<addr>&mid=<mid>
          -> {"body"}                                       (1.5 credits)
    Inbox is IMAP-synced every 5-10 s server-side; receive-only API.

    Requires SMAILPRO_API_KEY (dashboard: my.sonjj.com; credits are paid,
    roughly $0.003 per full trial cycle at $1.00/1000 credits).
    """

    API = "https://app.sonjj.com/v1"

    def __init__(self, api_key: str):
        self.client = httpx.Client(
            timeout=30.0,
            headers={
                "User-Agent": BROWSER_UA,
                "X-Api-Key": api_key,
                "Accept": "application/json",
            },
        )
        self.email = None
        self.timestamp = None

    def create(self) -> str:
        r = self.client.get(f"{self.API}/temp_gmail/random",
                            params={"type": "alias"})
        if r.status_code in (401, 403):
            raise RuntimeError(
                f"sonjj отклонил API-ключ (HTTP {r.status_code}): "
                f"{r.text[:200]}"
            )
        r.raise_for_status()
        data = r.json()
        self.email = data["email"]
        self.timestamp = data["timestamp"]
        return self.email

    def wait_message(self, timeout=180, poll=5, predicate=None,
                     timeout_error=None):
        deadline = time.time() + timeout
        read_mids = set()
        while time.time() < deadline:
            try:
                r = self.client.get(
                    f"{self.API}/temp_gmail/inbox",
                    params={"email": self.email, "timestamp": self.timestamp},
                )
                r.raise_for_status()
                for m in r.json().get("messages") or []:
                    mid = m.get("mid")
                    if not mid or mid in read_mids:
                        continue
                    # reading a message costs credits — only fetch each mid
                    # once, and only after the inbox poll confirmed it
                    r2 = self.client.get(
                        f"{self.API}/temp_gmail/message",
                        params={"email": self.email, "mid": mid},
                    )
                    r2.raise_for_status()
                    body = (r2.json() or {}).get("body", "") or ""
                    read_mids.add(mid)
                    msg = {
                        "subject": m.get("textSubject") or "",
                        "text": message_text({"body": body}),
                    }
                    if predicate is None or predicate(msg):
                        return msg
            except Exception:
                pass  # transient network/API hiccup — keep polling
            time.sleep(poll)
        raise TimeoutError(timeout_error or "Письмо не пришло (SmailPro gmail)")

    def close(self):
        self.client.close()


def required_env(backend: str):
    """Env var a backend needs to work, or None if it needs nothing."""
    backend = (backend or "").lower()
    if backend in ("tempmail_lol", "tempmaillol", "tempmail"):
        return "TEMPMAIL_LOL_API_KEY"
    if backend in ("smailpro", "sonjj", "temp_gmail"):
        return "SMAILPRO_API_KEY"
    return None


def get_mail_client(backend: str):
    backend = (backend or "").lower()
    if backend in ("mailtm", "guerrilla", "guerrillamail"):
        return MailTM()
    if backend in ("tempmail_lol", "tempmaillol", "tempmail"):
        key = os.getenv("TEMPMAIL_LOL_API_KEY", "").strip()
        if not key:
            raise ValueError(
                "backend tempmail_lol требует API-ключ в переменной "
                "окружения TEMPMAIL_LOL_API_KEY"
            )
        return TempMailLol(key)
    if backend in ("smailpro", "sonjj", "temp_gmail"):
        key = os.getenv("SMAILPRO_API_KEY", "").strip()
        if not key:
            raise ValueError(
                "backend smailpro требует API-ключ в переменной "
                "окружения SMAILPRO_API_KEY"
            )
        return SmailPro(key)
    raise ValueError(f"Неизвестный backend: {backend}")