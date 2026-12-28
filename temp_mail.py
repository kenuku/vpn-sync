import re
import time
import httpx


class MailTM:
    API = "https://api.guerrillamail.com/ajax.php"

    def __init__(self):
        self.client = httpx.Client(
            timeout=30.0,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                              "AppleWebKit/537.36 (KHTML, like Gecko) "
                              "Chrome/122.0.0.0 Safari/537.36"
            },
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

    def wait_code(self, timeout=180, poll=5) -> str:
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                r = self.client.get(
                    self.API,
                    params={"f": "check_email", "seq": "0", "sid_token": self.sid_token},
                )
                r.raise_for_status()
                messages = r.json().get("list", [])
                for m in messages:
                    subject = (m.get("mail_subject") or "").lower()
                    if "welcome" in subject:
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
                    match = re.search(r"(?<!\d)(\d{4,6})(?!\d)", text)
                    if match:
                        return match.group(1)
            except Exception:
                pass
            time.sleep(poll)
        raise TimeoutError("Код не пришёл с почты Guerrilla")

    def close(self):
        self.client.close()


def get_mail_client(backend: str):
    if backend == "mailtm":
        return MailTM()
    raise ValueError(f"Неизвестный backend: {backend}")
