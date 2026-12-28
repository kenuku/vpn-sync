import re
from tempmail import TempMail


class MailTM:
    def __init__(self):
        # Принудительно используем Guerrilla Mail, так как mail.tm сейчас недоступен
        self.mail = TempMail(provider="guerrilla")
        self.email = None

    def create(self) -> str:
        email_obj = self.mail.create()
        self.email = email_obj.address
        return self.email

    def wait_code(self, timeout=180, poll=5) -> str:
        msg = self.mail.wait_for_email(timeout=timeout, poll_interval=poll)
        match = re.search(r"\b(\d{4,6})\b", msg.text_body or "")
        if match:
            return match.group(1)
        raise TimeoutError("Код не пришёл с почты Guerrilla")

    def close(self):
        pass


def get_mail_client(backend: str):
    if backend == "mailtm":
        return MailTM()
    raise ValueError(f"Неизвестный backend: {backend}")
