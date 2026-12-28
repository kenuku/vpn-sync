import re
import time
from tempemail_sdk import generate_email, get_emails
from tempemail_sdk.models import GenerateEmailOptions, GetEmailsOptions, RetryConfig


class MailTM:
    def __init__(self):
        self.info = None

    def create(self) -> str:
        self.info = generate_email(
            GenerateEmailOptions(
                channel="temp-mail-io",
                retry=RetryConfig(max_retries=3, initial_delay=2.0),
            )
        )
        return self.info.email

    def wait_code(self, timeout=180, poll=5) -> str:
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                result = get_emails(
                    GetEmailsOptions(
                        channel=self.info.channel,
                        email=self.info.email,
                        token=self.info.token,
                    )
                )
                if result.success:
                    for email in result.emails:
                        text = email.text or email.html or ""
                        match = re.search(r"\b(\d{4,6})\b", text)
                        if match:
                            return match.group(1)
            except Exception:
                pass
            time.sleep(poll)
        raise TimeoutError("Код не пришёл с почты")

    def close(self):
        pass


def get_mail_client(backend: str):
    if backend == "mailtm":
        return MailTM()
    raise ValueError(f"Неизвестный backend: {backend}")
