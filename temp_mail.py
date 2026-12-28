import re
import time
import httpx


class MailTM:
    API = "https://www.1secmail.com/api/v1/"

    def __init__(self):
        # Отключаем проверку SSL, чтобы обойти ошибку сертификата 1secmail
        self.client = httpx.Client(timeout=30.0, verify=False)
        self.email = None
        self.login = None
        self.domain = None

    def create(self) -> str:
        resp = self.client.get(f"{self.API}?action=genRandomMailbox&count=1")
        resp.raise_for_status()
        data = resp.json()
        if not data:
            raise RuntimeError("1secmail не выдал адрес")
        self.email = data[0]
        self.login, self.domain = self.email.split("@")
        return self.email

    def wait_code(self, timeout=180, poll=5) -> str:
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                resp = self.client.get(
                    f"{self.API}?action=getMessages&login={self.login}&domain={self.domain}"
                )
                resp.raise_for_status()
                msgs = resp.json()
                for m in msgs:
                    msg_id = m["id"]
                    detail = self.client.get(
                        f"{self.API}?action=readMessage&login={self.login}&domain={self.domain}&id={msg_id}"
                    ).json()
                    text = detail.get("textBody", "") or ""
                    match = re.search(r"\b(\d{4,6})\b", text)
                    if match:
                        return match.group(1)
            except Exception:
                pass
            time.sleep(poll)
        raise TimeoutError("Код не пришёл с 1secmail")

    def close(self):
        self.client.close()


def get_mail_client(backend: str):
    if backend == "mailtm":
        return MailTM()
    raise ValueError(f"Неизвестный backend: {backend}")
