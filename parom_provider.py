"""Паром VPN (parom.cc) — провайдер БЕЗ временной почты ("driver": "parom").

Поток проверен live 2027-01-01: два POST-запроса, без email, браузера
и капчи (секция «Нет Telegram?» на странице https://parom.cc/lk):

  1. POST https://parom.cc/lk/signup   (пустое тело)
     → 200-страница «Аккаунт создан»: код доступа
       <code id="access-code" class="code num"> (показывается один раз,
       боту не нужен) + сессионная cookie __Host-parom_s.
       Триал ещё НЕ активен.
  2. POST https://parom.cc/lk/trial    (пустое тело, та же сессия)
     → 200 (редирект на /lk?m=trial_started): «Пробный период активен
       ещё 3 дня» + ссылка-подписка <code id="sub-link">https://sub.parom.cc/<token>.
       Триал: 3 дня, 2 устройства, 10 ГБ, сервер Польша.

Важные детали (проверены live 2027-01-01):
  * POST без заголовков Origin/Referer/Sec-Fetch-Site → 403 «Forbidden»
    (сервер проверяет same-origin) — нужны браузерные навигационные
    заголовки.
  * Сессия после signup уже авторизована: отдельный вход по коду доступа
    (POST /lk/code {code=...}) не требуется.
  * Код доступа НЕ сохраняем: здоровье ключа проверяется по публичной
    странице sub.parom.cc (key_health.evaluate_parom_key), а обновление
    создаёт новый аккаунт. Так в публичном репозитории не оказывается
    учётных данных кабинета.

register() принимает email-аргумент только ради единообразия интерфейса
драйверов — он игнорируется.
"""
import logging
import re

import httpx

log = logging.getLogger(__name__)

SITE = "https://parom.cc"

# Сервер отвечает 403 «Forbidden» на POST без same-origin-заголовков
_NAV_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Origin": SITE,
    "Sec-Fetch-Site": "same-origin",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-User": "?1",
    "Sec-Fetch-Dest": "document",
    "Content-Type": "application/x-www-form-urlencoded",
}

ACCESS_CODE_RE = re.compile(r'id="access-code"[^>]*>\s*([0-9A-Za-z-]+)\s*<')
SUB_LINK_RE = re.compile(r'id="sub-link"[^>]*>\s*(https://[^\s<]+?)\s*<')


class ParomError(RuntimeError):
    def __init__(self, status: int, body: str):
        super().__init__(f"HTTP {status}: {body[:300]}")
        self.status = status
        self.body = body


class ParomProvider:
    """Драйвер для run_trial.py (register/finish/close), без почты."""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.site = (cfg.get("site_url") or SITE).rstrip("/")
        self.client = httpx.Client(timeout=30.0)
        self.access_code = None
        self.sub_url = None

    # ------------------------------------------------------------------ #
    # интерфейс драйвера
    # ------------------------------------------------------------------ #
    def register(self, email=None):
        """Создать аккаунт и активировать триал. Email не нужен."""
        signup_url = self.cfg.get("signup_url") or self.site + "/lk/signup"
        body = self._post(signup_url)
        if "Аккаунт создан" not in body:
            raise RuntimeError(
                "parom: на странице signup нет «Аккаунт создан»: "
                + body[:200]
            )
        m = ACCESS_CODE_RE.search(body)
        self.access_code = m.group(1) if m else None
        log.info("parom: аккаунт создан (код доступа %s)",
                 "есть" if self.access_code else "не найден на странице")

        trial_url = self.cfg.get("trial_url") or self.site + "/lk/trial"
        body = self._post(trial_url)
        m = SUB_LINK_RE.search(body)
        if not m:
            raise RuntimeError(
                "parom: на странице /lk/trial нет ссылки-подписки (sub-link): "
                + body[:200]
            )
        self.sub_url = m.group(1)
        log.info("parom: триал активирован, ссылка-подписка: %s", self.sub_url)

    @staticmethod
    def message_predicate(msg) -> bool:
        return False  # почта не нужна — оркестратор это не вызывает

    def confirm_from_message(self, msg):
        pass  # почта не нужна — оркестратор это не вызывает

    def finish(self) -> str:
        if not self.sub_url:
            raise RuntimeError("parom: register() не вызывался или не удался")
        return self.sub_url

    def close(self):
        self.client.close()

    # ------------------------------------------------------------------ #
    def _post(self, url: str) -> str:
        headers = dict(_NAV_HEADERS)
        headers["Referer"] = self.site + "/lk"
        r = self.client.post(url, content=b"", headers=headers,
                             follow_redirects=True)
        if r.status_code >= 400:
            raise ParomError(r.status_code, r.text or "")
        return r.text