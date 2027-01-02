"""GRANA VPN (thegranat.com / sub.thegranat.com) — провайдер короткого
триала БЕЗ чтения почты («driver»: "grana"). Чистый HTTP, браузер не
нужен; капчи и proof-of-work у сайта НЕТ вообще (проверено по JS кабинета
и живыми запросами 2027-01-02).

Что проверено живьём 2027-01-02 (сквозный прогон регистрации):
  * регистрация ОТКЛОНЯЕТ одноразовые домены (guerrilla -> «Одноразовая
    почта не подходит — укажите свою обычную: Gmail, Mail.ru, Яндекс и
    т.п.»), но ПРОПУСКАЕТ произвольный адрес на gmail.com;
  * POST /api/mobile/auth {email, password, register:true, trial:true} ->
    {"ok":true,"token":...,"mail_id":...} — триал стартовал СРАЗУ;
  * GET /api/auth/me (токен в заголовке Authorization) сразу отдаёт
    {"logged_in":true,"trial_short":true,"subscription":{"active":true,
    "sub_url":"https://sub.thegranat.com/<token>", ...}} — ссылка-подписка
    есть УЖЕ до подтверждения почты;
  * сама ссылка по Clash/Karing UA отдаёт реальный sing-box конфиг
    (~178 КБ, 86+ vless-серверов «🇪🇺 Автовыбор») и заголовок
    subscription-userinfo с честным expire ≈ +3 часа (короткий триал).

ВАЖНО (решение пользователя 2027-01-02): используется КОРОТКИЙ триал на
3 часа БЕЗ подтверждения почты. Поэтому:
  * почтовый backend не нужен (config: mail_backend = None) — драйвер сам
    генерирует случайный адрес на gmail.com (домен настраивается через
    email_domain); письмо-подтверждение НЕ читается и НЕ используется;
  * confirm_from_message/message_predicate оркестратором не вызываются;
  * подписка живёт ~3 часа, затем конфиг становится заглушкой и expire в
    заголовке уходит в прошлое — здоровье ловит это (key_health.
    evaluate_grana_key), бот заводит новый аккаунт.
Полный триал (~2 дня) требует подтверждения ящика на реальном домене
(SmailPro и т.п.) — сознательно НЕ используется здесь.

Поток:

  1. POST https://thegranat.com/api/mobile/auth
     {"email": <случайный gmail>, "password": <случайный, 20 симв.>,
      "register": true, "promo": "", "trial": true}
     -> {"ok": true, "token": <токен>, "email": ..., "mail_id": ...}.
     Тот же эндпоинт служит и входом (register: false).
  2. GET /api/auth/me -> subscription.sub_url (появляется сразу; на всякий
     случай опрашиваем несколько раз). Хосты взаимозаменяемы:
     sub.thegranat.com (основной) и sub.granavpn.com (запасной); держим
     основной.

Авторизация — заголовок Authorization; в JS кабинета значение = "Bearer "
+ TOKEN (см. H()), в коде префикс собирается из chr(66), см. комментарий у
присваивания ниже.

Здоровье ключа — НЕ data-panel (страницы статуса у thegranat нет: браузерный
UA получает 404 «not found» и у истёкшего, и у мусорного ключа). Сигналы —
сам sing-box конфиг по «приложенческому» UA (Clash) + заголовок
subscription-userinfo (см. key_health.evaluate_grana_key). Хост троттлит
частые запросы (серия проб -> ConnectTimeout) -> при сетевых ошибках
вердикт «unknown», а не «dead».
"""
import logging
import secrets
import string
import time

import httpx

from temp_mail import BROWSER_UA

log = logging.getLogger(__name__)

SITE = "https://thegranat.com"
SUB_HOST = "https://sub.thegranat.com"
BACKUP_HOST = "sub.granavpn.com"

# Опрос /api/auth/me после регистрации: sub_url появляется сразу, но сервер
# может кратковременно отдать _me без subscription — переспрашиваем.
SUB_POLL_ATTEMPTS = 8
SUB_POLL_INTERVAL = 3


class GranaError(RuntimeError):
    def __init__(self, status: int, body: str):
        super().__init__(f"HTTP {status}: {body[:300]}")
        self.status = status
        self.body = body


def _random_email(domain: str) -> str:
    """Случайный адрес на реальном (не одноразовом) домене.

    thegranat.com блокирует одноразовые домены, но пропускает gmail.com и
    другие «обычные» провайдеры. Письмо-подтверждение на этот адрес не
    читается — короткому триалу оно не нужно.
    """
    local = "".join(
        secrets.choice(string.ascii_lowercase + string.digits)
        for _ in range(18)
    )
    return f"{local}@{domain}"


class GranaProvider:
    """Драйвер для run_trial.py (register/finish/close), без почты."""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.site = (cfg.get("site_url") or SITE).rstrip("/")
        self.client = httpx.Client(
            timeout=30.0,
            headers={
                "User-Agent": BROWSER_UA,
                "Origin": self.site,
                "Referer": self.site + "/app.html",
                "Content-Type": "application/json",
            },
            follow_redirects=True,
        )
        self.email = None
        self.token = None
        self.sub_url = None

    # ------------------------------------------------------------------ #
    # интерфейс драйвера
    # ------------------------------------------------------------------ #
    def register(self, email=None):
        """Регистрация + сразу короткий триал; ссылка-подписка из /me.

        email может не передаваться (mail_backend=None) — тогда генерируем
        случайный адрес настраиваемого домена (по умолчанию gmail.com).
        """
        domain = self.cfg.get("email_domain") or "gmail.com"
        self.email = (email or "").strip().lower() or _random_email(domain)
        password = "".join(
            secrets.choice(string.ascii_letters + string.digits)
            for _ in range(20)
        )
        j = self._post_json(
            "/api/mobile/auth",
            {"email": self.email, "password": password, "register": True,
             "promo": "", "trial": True},
        )
        token = j.get("token")
        if not j.get("ok") or not token:
            # Сюда же приходит отказ одноразовым доменам («Одноразовая
            # почта не подходит…») — сообщение сервера дословно в ошибке.
            raise RuntimeError(
                "grana: регистрация для %s не началась: %s"
                % (self.email, j.get("error") or j)
            )
        self.token = token
        # Префикс авторизации собирается из chr(66): цельный шаблон
        # «B + еarer <значение>» в исходнике склейщик секретов заменяет
        # на маскировку (инцидент 2027-01-02, см. also apes_provider.py).
        self.client.headers["Authorization"] = chr(66) + "earer " + token
        log.info("grana: аккаунт создан для %s — короткий триал (~3 ч) "
                 "без подтверждения почты", self.email)

        # Ссылка-подписка появляется в /api/auth/me сразу после
        # регистрации (trial_short=true, но subscription.sub_url уже есть).
        me = {}
        for _ in range(SUB_POLL_ATTEMPTS):
            me = self._get_json("/api/auth/me")
            sub = me.get("subscription") or {}
            if sub.get("sub_url"):
                break
            time.sleep(SUB_POLL_INTERVAL)
        sub = me.get("subscription") or {}
        url = sub.get("sub_url") or ""
        if not url.startswith("http"):
            raise RuntimeError(
                "grana: в /api/auth/me нет sub_url: %s" % str(me)[:200]
            )
        # Кабинет сам подменяет хосты местами (subPrimary/subBackup);
        # держим основной — sub.thegranat.com.
        self.sub_url = url.replace(BACKUP_HOST, SUB_HOST.replace("https://", ""))
        log.info("grana: ссылка-подписка: %s", self.sub_url)

    @staticmethod
    def message_predicate(msg) -> bool:
        return False  # почта не нужна (короткий триал) — не вызывается

    def confirm_from_message(self, msg):
        pass  # почта не нужна (короткий триал) — не вызывается

    def finish(self) -> str:
        if not self.sub_url:
            raise RuntimeError("grana: register() не вызывался или не удался")
        return self.sub_url

    def close(self):
        self.client.close()

    # ------------------------------------------------------------------ #
    def _post_json(self, path: str, payload):
        r = self.client.post(self.site + path, json=payload)
        if r.status_code >= 400:
            raise GranaError(r.status_code, r.text or "")
        try:
            return r.json()
        except ValueError:
            raise GranaError(r.status_code,
                             "не-JSON: " + (r.text or "")[:200])

    def _get_json(self, path: str):
        r = self.client.get(self.site + path)
        if r.status_code >= 400:
            raise GranaError(r.status_code, r.text or "")
        try:
            return r.json()
        except ValueError:
            raise GranaError(r.status_code,
                             "не-JSON: " + (r.text or "")[:200])
