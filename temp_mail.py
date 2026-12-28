import re
from maily_client import SyncMaily


class MailTM:
    def __init__(self):
        # Используем синхронную версию клиента
        self.client = SyncMaily()
        self.email = None

    def create(self) -> str:
        # Создаём новый временный ящик
        mailbox = self.client.create_mailbox()
        self.email = mailbox.address
        return self.email

    def wait_code(self, timeout=180, poll=5) -> str:
        # Ждём письмо и автоматически извлекаем код подтверждения
        code = self.client.wait_for_code(self.email, timeout=timeout)
        if code:
            return code
        raise TimeoutError("Код не пришёл с почты")

    def close(self):
        # Закрываем сессию
        self.client.close()


def get_mail_client(backend: str):
    if backend == "mailtm":
        return MailTM()
    raise ValueError(f"Неизвестный backend: {backend}")
