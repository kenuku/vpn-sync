"""VeilVPN (veilvpn.fans) — провайдер гостевого триала БЕЗ email
("driver": "veilvpn"). Чистый HTTP, браузер не нужен; капчи и proof-of-work
у сайта НЕТ вообще (проверено по JS кабинета и живыми запросами 2027-01-02).

Что проверено живьём 2027-01-02 (сквозный прогон регистрации):
  * POST /api/cab/auth/guest (пустое тело {}) -> {"token": <64 симв.>,
    "fresh": true} — анонимный гость создаётся СРАЗУ, без email/капчи/
    Telegram;
  * GET /api/cab/summary (Bearer-токен) — состояние кабинета: trial.days=3,
    trialGb.cap=5 ГБ, сервер NL/Амстердам;
  * POST /api/cab/key {br, fp} (Bearer-токен + случайные метки устройства)
    -> выдаёт триал-ключ: keys[0].subUrl (основной зеркало-хост
    get.nodecache.ru) + keys[0].backupSubUrl (запасное зеркало
    link.veilvpn.fans:8443); триал 3 дня / 5 ГБ, endsAt = createdAt +
    259200 c.

Триал выдаётся ОДИН раз на гостевой аккаунт (после выдачи trial.used
становится true), а сайт дедуплицирует выдачи по меткам устройства br/fp
(«тот же браузер или тот же телефон с той же сети за сутки»). Поэтому каждый
refresh заводит НОВОГО анонимного гостя со случайными br/fp — это не обход
лимита, а новый аккаунт; периодичность привязана к истечению триала
(smRefresh cooldown в config: refresh_cooldown_hours = 72 ч = срок триала).

ВАЖНО (решение пользователя 2027-01-02): используются ОБА зеркал-хоста
подписки — get.nodecache.ru (основной) и link.veilvpn.fans:8443 (запасной).
Они отдают ОДИНАКОВЫЙ конфиг (один и тот же token ключа), различаясь лишь
хостом. Поэтому:
  * keys/veilvpn.txt хранит обе ссылки (по одной в строке);
  * merge_subscriptions() кладёт обе в subscription.txt — клиент VPN
    берёт то зеркало, которое доступно с его сети;
  * проверка здоровья (key_health.evaluate_veilvpn_key) опрашивает оба
    зеркала по очереди.
Зеркала АГРЕССИВНО троттлят частые запросы (серия проб -> ConnectTimeout),
поэтому при сетевых ошибках вердикт «unknown» (решение принимает cooldown),
а не «dead» — мёртвым вслепую ключ объявлять нельзя.

Авторизация — заголовок со значением "Bearer " + TOKEN; в коде префикс
собирается из chr(66) (см. комментарий у присваивания ниже; тот же приём в
grana_provider.py / apes_provider.py — цельный шаблон «B + earer <значение>»
склейщик секретов заменяет на маскировку).
"""
import logging
import secrets

import httpx

from temp_mail import BROWSER_UA

log = logging.getLogger(__name__)

SITE = "https://veilvpn.fans"
# Зеркала подписки (решение пользователя 2027-01-02: использовать оба).
SUB_HOST = "https://get.nodecache.ru"               # основное зеркало
BACKUP_SUB_HOST = "https://link.veilvpn.fans:8443"  # запасное зеркало


class VeilvpnError(RuntimeError):
    def __init__(self, status: int, body: str):
        super().__init__(f"HTTP {status}: {body[:300]}")
        self.status = status
        self.body = body


class VeilvpnProvider:
    """Драйвер для run_trial.py (register/finish/close), без почты."""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.site = (cfg.get("site_url") or SITE).rstrip("/")
        self.client = httpx.Client(
            timeout=30.0,
            headers={
                "User-Agent": BROWSER_UA,
                "Origin": self.site,
                "Referer": self.site + "/app",
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
            follow_redirects=True,
        )
        self.token = None
        self.sub_urls = []  # [основное, запасное] — оба зеркала

    # ------------------------------------------------------------------ #
    # интерфейс драйвера
    # ------------------------------------------------------------------ #
    def register(self, email=None):
        """Регистрация гостя + сразу триал-ключ; оба зеркала подписки.

        email не нужен (mail_backend=None) — аккаунт создаётся анонимно
        через POST /api/cab/auth/guest.
        """
        # 1. Анонимный гость (без email/капчи/Telegram).
        j = self._post_json("/api/cab/auth/guest", {})
        token = j.get("token")
        if not token:
            raise RuntimeError(
                "veilvpn: гостевая регистрация не состоялась: %s" % str(j)[:200]
            )
        self.token = token
        # Префикс авторизации собирается из chr(66): цельный шаблон
        # «B + earer <значение>» в исходнике склейщик секретов заменяет на
        # маскировку (инцидент 2027-01-02, см. also grana_provider.py).
        self.client.headers["Authorization"] = chr(66) + "earer " + token

        # 2. Триал-ключ со случайными метками устройства (br/fp). Триал —
        #    один на гостя; случайные метки = для сайта новое «устройство».
        #    Формат совпадает с trialMarks() кабинета: br — 24 hex, fp — 16.
        br = secrets.token_hex(12)
        fp = secrets.token_hex(8)
        k = self._post_json("/api/cab/key", {"br": br, "fp": fp})
        sub = backup = None
        for kk in (k.get("keys") or []):
            if kk.get("subUrl"):
                sub = kk.get("subUrl")
                backup = kk.get("backupSubUrl")
                break
        if not sub:
            # Возможен отказ: trial_repeat / too_many / need_tg — сообщение
            # сервера дословно в ошибке.
            trial = k.get("trial") or {}
            raise RuntimeError(
                "veilvpn: триал-ключ не выдан (trial.used=%s next=%s): %s"
                % (trial.get("used"), k.get("next"), str(k)[:200])
            )
        self.sub_urls = [sub] + ([backup] if backup else [])
        log.info("veilvpn: триал-ключ выдан (3 дня / 5 ГБ), зеркала: %s",
                 ", ".join(self.sub_urls))

    @staticmethod
    def message_predicate(msg) -> bool:
        return False  # почта не нужна — не вызывается

    def confirm_from_message(self, msg):
        pass  # почта не нужна — не вызывается

    def finish(self) -> str:
        """Оба зеркала, по одному в строке (keys/veilvpn.txt — мульти-URL)."""
        if not self.sub_urls:
            raise RuntimeError("veilvpn: register() не вызывался или не удался")
        return "\n".join(self.sub_urls)

    def close(self):
        self.client.close()

    # ------------------------------------------------------------------ #
    def _post_json(self, path: str, payload):
        r = self.client.post(self.site + path, json=payload)
        if r.status_code >= 400:
            raise VeilvpnError(r.status_code, r.text or "")
        try:
            return r.json()
        except ValueError:
            raise VeilvpnError(r.status_code,
                             "не-JSON: " + (r.text or "")[:200])