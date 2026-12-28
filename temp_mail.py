import re
import time
import secrets
import string
import httpx

FALLBACK_DOMAIN = "mail.tm"


class MailTM:
    API = "https://api.mail.tm"

    def __init__(self):
        self.client = httpx.Client(timeout=30.0)
        self.email = None

    def create(self) -> str:
        self.client.headers.update({"Accept": "application/ld+json"})

        domain = None
        try:
            resp = self.client.get(f"{self.API}/domains")
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, dict):
                domains = data.get("hydra:member", [])
            elif isinstance(data, list):
                domains = data
            else:
                domains = []
            for d in domains:
                if isinstance(d, dict) and d.get("isActive"):
                    domain = d.get("domain")
                    break
        except Exception:
            pass

        if not domain:
            domain = FALLBACK_DOMAIN

        local = "".join(secrets.choice(string.ascii_lowercase + string.digits)
                        for _ in range(12))
        self.email = f"{local}@{domain}"
        password = secrets.token_urlsafe(16)

        resp = self.client.post(
            f"{self.API}/accounts",
            json={"address": self.email, "password": password}
        )
        resp.raise_for_status()

        resp = self.client.post(
            f"{self.API}/token",
            json={"address": self.email, "password": password}
        )
        resp.raise_for_status()
        token = resp.json()["token"]
        self.client.headers["Authorization"] = f"Bearer {token}"
        return self.email

    def wait_code(self, timeout=180, poll=5) -> str:
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                msgs = self.client.get(f"{self.API}/messages").json().get("hydra:member", [])
                for m in msgs:
                    detail = self.client.get(f"{self.API}/messages/{m['id']}").json()
                    text = detail.get("text", "") or ""
                    match = re.search(r"\b(\d{4,6})\b", text)
                    if match:
                        return match.group(1)
            except Exception:
                pass
            time.sleep(poll)
        raise TimeoutError("Код не пришёл с почты")

    def close(self):
        self.client.close()


def get_mail_client(backend: str):
    if backend == "mailtm":
        return MailTM()
    raise ValueError(f"Неизвестный backend: {backend}")
