"""Nexel VPN (nexelvpn.ru) — провайдер с почтой и 6-значным кодом
("driver": "nexel"). Чистый HTTP, браузер не нужен.

Поток проверен live 2027-01-02:

  1. POST https://nexelvpn.ru/api/auth/email-code  {"email": ...}
     → 200 {"ok": true}; письмо с темой «NNNNNN — код для входа в
     NexelVPN» (6-значный код есть и в теме, и в теле).
     Домены Guerrilla Mail проходят этап ВХОДА (проверено live).
  2. POST /api/auth/verify-email-code {"email", "code"} → {"ok": true}
     + сессионная cookie (кабинет Next.js, /dashboard).
  3. POST /api/user/trial (пустое тело) → {"ok": true} — триал активирован:
     5 дней, 100 ГБ, 1 устройство, без карты. Возможные ошибки:
       trial_already_used      — пробный период уже был на аккаунте;
       trial_device_used       — триал уже брали с этого браузера/устройства;
       trial_email_not_allowed — nexel НЕ даёт триал на эту почту: нужен
                                 «популярный» провайдер (Яндекс, Mail.ru,
                                 Gmail и т.п.). Проверено live 2027-01-02:
                                 guerrilla-адрес проходит вход, но триал
                                 получает {"error": "trial_email_not_allowed"};
       trial_not_offered       — аккаунту триал не предложен.
  4. GET /api/user/subscriptions → {"subscriptions": [{subUrl, status,
     trafficUsedGb, ...}]} → subUrl = https://sub.nexelvpn.ru/<token>.

Здоровье ключа — чиховское: публичная страница sub.nexelvpn.ru/<token>
(браузерный UA) содержит data-panel (base64-JSON): userStatus EXPIRED /
isActive / daysLeft / expiresAt / трафик. key_health.fetch_panel_state +
evaluate_key_state эту структуру уже обрабатывают (EXPIRED входит в
DEAD_STATUSES) — проверено live на истёкшем ключе: вердикт «dead».
Мусорный ключ → 502 (fetch_panel_state → None → «unknown», не «dead»:
502 может быть и аварией, как у parom).

Почта: временная почта нужна только для входа, но сам триал nexel
выдаёт лишь на «популярные» почтовые домены — поэтому в config у
провайдера backend smailpro (реальные gmail.com-адреса), как у gayka.
Без SMAILPRO_API_KEY провайдер пропускается (run_trial.provider_skip_reason).
"""
import logging
import re

import httpx

from temp_mail import BROWSER_UA

log = logging.getLogger(__name__)

SITE = "https://nexelvpn.ru"

# Код входа — ровно 6 цифр (поле data-code на /auth, maxlength=6)
CODE_RE = re.compile(r"(?<!\d)(\d{6})(?!\d)")

# Коды ошибок POST /api/user/trial (соответствие текстов из фронтенда)
TRIAL_ERRORS = {
    "trial_already_used": "пробный период уже был на этом аккаунте",
    "trial_device_used": "пробный период уже брали с этого браузера/устройства",
    "trial_email_not_allowed": (
        "nexel не даёт триал на эту почту — нужен популярный провайдер "
        "(Яндекс, Mail.ru, Gmail и т.п.)"
    ),
    "trial_not_offered": "аккаунту пробный период не предложен",
}


class NexelError(RuntimeError):
    def __init__(self, status: int, body: str):
        super().__init__(f"HTTP {status}: {body[:300]}")
        self.status = status
        self.body = body


class NexelProvider:
    """Драйвер для run_trial.py (register/confirm/finish/close)."""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.site = (cfg.get("site_url") or SITE).rstrip("/")
        self.client = httpx.Client(
            timeout=30.0,
            headers={
                "User-Agent": BROWSER_UA,
                "Origin": self.site,
                "Referer": self.site + "/auth",
                "Accept": "application/json",
            },
            follow_redirects=True,
        )
        self.email = None
        self.sub_url = None

    # ------------------------------------------------------------------ #
    # интерфейс драйвера
    # ------------------------------------------------------------------ #
    def register(self, email=None):
        """Этап 1: запросить код входа на почту."""
        if not email:
            raise RuntimeError("nexel: register() требует email")
        self.email = email.strip().lower()
        j = self._post_json("/api/auth/email-code", {"email": self.email})
        if not (j.get("ok") or j.get("sent")):
            raise RuntimeError(
                "nexel: не удалось запросить код для %s: %s"
                % (self.email, j.get("error") or j.get("_s") or j)
            )
        log.info("nexel: код входа запрошен для %s", self.email)

    @staticmethod
    def message_predicate(msg) -> bool:
        # Код есть и в теме («NNNNNN — код для входа в NexelVPN»), и в теле
        return bool(
            CODE_RE.search(msg.get("subject") or "")
            or CODE_RE.search(msg.get("text") or "")
        )

    def confirm_from_message(self, msg):
        """Этап 2: подтвердить код из письма → сессионная cookie."""
        m = (CODE_RE.search(msg.get("subject") or "")
             or CODE_RE.search(msg.get("text") or ""))
        if not m:
            raise RuntimeError("nexel: в письме нет 6-значного кода")
        j = self._post_json("/api/auth/verify-email-code",
                            {"email": self.email, "code": m.group(1)})
        if not j.get("ok"):
            raise RuntimeError(
                "nexel: код не принят: %s" % (j.get("error") or j)
            )
        log.info("nexel: вход выполнен (%s)", self.email)

    def finish(self) -> str:
        """Этап 3: активировать триал и получить ссылку-подписку."""
        j = self._post_json("/api/user/trial", None)
        if not j.get("ok"):
            err = j.get("error") or ""
            raise RuntimeError(
                "nexel: триал не активирован: %s"
                % (TRIAL_ERRORS.get(err) or err or j)
            )
        r = self.client.get(self.site + "/api/user/subscriptions")
        if r.status_code >= 400:
            raise NexelError(r.status_code, r.text or "")
        data = r.json()
        for sub in data.get("subscriptions") or []:
            if sub.get("subUrl"):
                self.sub_url = sub["subUrl"]
                break
        if not self.sub_url:
            vpn = data.get("vpn") or {}
            self.sub_url = vpn.get("subUrl") or None
        if not self.sub_url:
            raise RuntimeError(
                "nexel: в /api/user/subscriptions нет subUrl: %s"
                % str(data)[:300]
            )
        log.info("nexel: триал активирован, ссылка-подписка: %s", self.sub_url)
        return self.sub_url

    def close(self):
        self.client.close()

    # ------------------------------------------------------------------ #
    def _post_json(self, path: str, payload):
        url = self.site + path
        r = (self.client.post(url, json=payload) if payload is not None
             else self.client.post(url))
        if r.status_code >= 400:
            raise NexelError(r.status_code, r.text or "")
        try:
            return r.json()
        except ValueError:
            raise NexelError(r.status_code,
                             "не-JSON: " + (r.text or "")[:200])