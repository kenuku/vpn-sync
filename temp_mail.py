import re
import time
import secrets
import string
import httpx


class MailTM:
    API = "https://api.mail.tm"

    def __init__(self):
        self.client = httpx.Client(timeout=30.0)
        self.email = None

    def create(self) -> str:
        domains = self.client.get(f"{self.API}/domains").json()["hydra:member"]
        domain = domains[0]["domain"]
        local = "".join(secrets.choice(string.ascii_lowercase + string.digits)
                        for _ in range(12))
        self.email = f"{local}@{domain}"
        password = secrets.token_urlsafe(16)
        self.client.post(f"{self.API}/accounts",
                         json={"address": self.email, "password": password}).raise_for_status()
        token = self.client.post(f"{self.API}/token",
                                 json={"address": self.email, "password": password}).json()["token"]
        self.client.headers["Authorization"] = f"Bearer {token}"
        return self.email

    def wait_code(self, timeout=180, poll=5) -> str:
        deadline = time.time() + timeout
        while time.time() < deadline:
            msgs = self.client.get(f"{self.API}/messages").json().get("hydra:member", [])
            for m in msgs:
                detail = self.client.get(f"{self.API}/messages/{m['id']}").json()
                text = detail.get("text", "") or ""
                match = re.search(r"\b(\d{4,6})\b", text)
                if match:
                    return match.group(1)
            time.sleep(poll)
        raise TimeoutError("Код не пришёл с почты")

    def close(self):
        self.client.close()


def get_mail_client(backend: str):
    if backend == "mailtm":
        return MailTM()
    raise ValueError(f"Неизвестный backend: {backend}")
