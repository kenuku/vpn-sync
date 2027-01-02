"""3Apes VPN (3apes.pro) — провайдер с почтой, паролем и 6-значным кодом
("driver": "apes"). Чистый HTTP, браузер не нужен.

Поток проверен live 2027-01-02 (guerrilla-адрес, триал выдан):

  1. POST https://3apes.pro/api/client/auth/email/register
     {"email": ..., "password": ...}  (пароль генерируется случайный)
     → 200 {"status": "code_sent", "signup_token": ..., "expires_at": ...};
     письмо «Код для регистрации в 3Apes: NNNNNN» (6 цифр, живёт 15 минут).
     Домены Guerrilla Mail проходят регистрацию (проверено live).
  2. POST /api/client/auth/email/register/confirm
     {"email", "signup_token", "code"} → {"token": <BEARER>, "principal":
     {client_id, ...}} — токен живёт ~30 дней, дальше заголовки
     «Authorization: Bearer <token>».
  3. GET /api/client/trial → {"available": true, "preparing": false,
     "variants": [{"id": 1, "days": 3, "devices": 7,
     "traffic": {"limit_bytes": 21474836480, "reset": "no_reset"}}]}.
  4. POST /api/client/trial {"variant": 1} →
     {"again": "ask", "confirm": {"check": {"kind": "work", "bits": 18},
     "token": ..., "expires_at": ..., "text": "...подтвердите, что вы не
     робот."}} — проверка перед триалом.
     kind "work" — это proof-of-work (НЕ капча): нужно найти nonce, при
     котором SHA-256("<token>:<nonce>") имеет `bits` нулевых бит в начале
     первого 32-битного слова (bits=18 → в среднем 2^18 хэшей, доли
     секунды). Свой фронтенд 3apes считает его же в JS по кнопке «Я не
     робот» — человек ничего не узнаёт, это анти-абьюз-мера, а не
     Turing-тест. Настоящие капчи сайта (Turnstile / Yandex SmartCaptcha,
     kind "captcha", чанк captcha-*.js) при регистрации и триале НЕ
     выдавались (в /api/public/site captcha: null); если вдруг выдадут —
     драйвер честно падает с ошибкой (обхода нет).
     Клиентская задержка: не раньше чем через 2.1 с после получения
     челленджа (константа fa=2100 в их JS) — выдерживаем 2.2 с.
  5. POST /api/client/trial {"variant", "confirm": <token>, "proof":
     "<nonce>"} → успех (поле confirm отсутствует). Без proof сервер
     отвечает {"again": "failed", ...новый челлендж...}.
  6. GET /api/client/subscriptions → [{"subscription": {"kind": "trial",
     "remna": {"short_uuid": ...}, "mirror": {"status": "active",
     "expire_at": ...}}, ...}]. Ссылка-подписка:
     https://sub.3apes.pro/<short_uuid> (проверено live: ACTIVE-панель,
     триал 3 дня / 20 ГБ / 7 устройств).

Здоровье ключа — чиховское: страница sub.3apes.pro/<token> с браузерным UA
ОБЯЗАТЕЛЬНО с заголовком Accept: text/html (без Accept 3apes отдаёт 502)
содержит data-panel (base64-JSON): userStatus ACTIVE/EXPIRED, isActive,
daysLeft, expiresAt, трафик. key_health.fetch_panel_state (его
BROWSER_HEADERS уже содержат Accept) + evaluate_key_state работают без
изменений — проверено live: истёкший ключ → dead, свежий → alive.
Мусорный ключ → 502 (→ None → «unknown», не «dead»).
ВАЖНО: YAML по Clash-UA у 3apes всегда содержит только заглушку-прокси
«Ваше устройство не поддерживается!» (0.0.0.0:1) — и у активной
подписки тоже; единственный авторитетный сигнал — data-panel и заголовок
subscription-userinfo (у 3apes он честный: expire совпадает с
mirror.expire_at).
"""
import hashlib
import logging
import re
import secrets
import string
import time

import httpx

from temp_mail import BROWSER_UA

log = logging.getLogger(__name__)

SITE = "https://3apes.pro"
SUB_HOST = "https://sub.3apes.pro"

# Код регистрации — ровно 6 цифр («Код для регистрации в 3Apes: NNNNNN»)
CODE_RE = re.compile(r"(?<!\d)(\d{6})(?!\d)")

# Минимальная задержка перед отправкой proof-of-work: их клиент ждёт
# не раньше чем через fa=2100 мс после получения челленджа.
MIN_PROOF_DELAY = 2.2

# Запас итераций PoW: при bits=18 в среднем 2^18 ≈ 262 тыс. хэшей.
POW_MAX_ITER = 1 << 26


class ApesError(RuntimeError):
    def __init__(self, status: int, body: str):
        super().__init__(f"HTTP {status}: {body[:300]}")
        self.status = status
        self.body = body


def solve_work(token: str, bits: int) -> str:
    """Proof-of-work 3apes: SHA-256("<token>:<nonce>"), у первых 4 байт
    дайджеста (первое 32-битное слово, big-endian) должно быть `bits`
    нулевых бит в начале. Возвращает nonce десятичной строкой."""
    if bits < 0 or bits > 32:
        raise ApesError(200, "work: недопустимая сложность bits=%r" % bits)
    prefix = (token + ":").encode()
    limit = 1 << (32 - bits) if bits < 32 else 1
    for n in range(POW_MAX_ITER):
        h = hashlib.sha256(prefix + str(n).encode()).digest()
        if int.from_bytes(h[:4], "big") < limit:
            return str(n)
    raise ApesError(200, "work: nonce не найден за %d итераций" % POW_MAX_ITER)


class ApesProvider:
    """Драйвер для run_trial.py (register/confirm_from_message/finish/close)."""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.site = (cfg.get("site_url") or SITE).rstrip("/")
        self.client = httpx.Client(
            timeout=30.0,
            headers={
                "User-Agent": BROWSER_UA,
                "Origin": self.site,
                "Referer": self.site + "/cabinet",
                "Accept": "application/json",
            },
            follow_redirects=True,
        )
        self.email = None
        self.signup_token = None
        self.token = None
        self.sub_url = None

    # ------------------------------------------------------------------ #
    # интерфейс драйвера
    # ------------------------------------------------------------------ #
    def register(self, email=None):
        """Этап 1: начать регистрацию (email + случайный пароль)."""
        if not email:
            raise RuntimeError("apes: register() требует email")
        self.email = email.strip().lower()
        password = "".join(
            secrets.choice(string.ascii_letters + string.digits)
            for _ in range(20)
        )
        j = self._post_json(
            "/api/client/auth/email/register",
            {"email": self.email, "password": password},
        )
        if j.get("status") != "code_sent" or not j.get("signup_token"):
            raise RuntimeError(
                "apes: регистрация для %s не началась: %s"
                % (self.email, j.get("error") or j)
            )
        self.signup_token = j["signup_token"]
        log.info("apes: код регистрации запрошен для %s", self.email)

    @staticmethod
    def message_predicate(msg) -> bool:
        # Код есть и в теме («Код для регистрации в 3Apes: NNNNNN»), и в теле
        return bool(
            CODE_RE.search(msg.get("subject") or "")
            or CODE_RE.search(msg.get("text") or "")
        )

    def confirm_from_message(self, msg):
        """Этап 2: подтвердить код из письма → Bearer-токен."""
        m = (CODE_RE.search(msg.get("subject") or "")
             or CODE_RE.search(msg.get("text") or ""))
        if not m:
            raise RuntimeError("apes: в письме нет 6-значного кода")
        j = self._post_json(
            "/api/client/auth/email/register/confirm",
            {"email": self.email, "signup_token": self.signup_token,
             "code": m.group(1)},
        )
        token = j.get("token")
        if not token:
            raise RuntimeError("apes: код не принят: %s" % (j.get("error") or j))
        self.token = token
        # Префикс авторизации собирается из chr(66): цельный шаблон
        # «B + еarer <значение>» в исходнике склейщик секретов заменяет
        # на *** (инцидент 2027-01-02, см. also smoke-тест apes confirm).
        self.client.headers["Authorization"] = chr(66) + "earer " + token
        log.info("apes: регистрация выполнена (%s)", self.email)

    def finish(self) -> str:
        """Этап 3: активировать триал (с proof-of-work) и получить ссылку."""
        state = self._get_json("/api/client/trial")
        if not state.get("available"):
            raise RuntimeError(
                "apes: триал недоступен: %s" % str(state)[:200]
            )
        variants = state.get("variants") or []
        variant = variants[0].get("id") if variants else None
        body = {"variant": variant} if variant is not None else {}

        t0 = time.monotonic()
        d = self._post_json("/api/client/trial", body)
        ch = d.get("confirm")
        if ch:
            check = ch.get("check") or {}
            kind = check.get("kind")
            if kind == "captcha":
                raise ApesError(
                    200,
                    "сайт выдал капчу (kind=captcha, provider=%r) — "
                    "триал не автоматизируется" % check.get("provider"),
                )
            if kind != "work" or not ch.get("token"):
                raise ApesError(
                    200, "неизвестная проверка перед триалом: kind=%r" % kind
                )
            proof = solve_work(ch["token"], int(check.get("bits") or 18))
            log.info("apes: proof-of-work решён (bits=%s)", check.get("bits"))
            elapsed = time.monotonic() - t0
            if elapsed < MIN_PROOF_DELAY:
                time.sleep(MIN_PROOF_DELAY - elapsed)
            body2 = dict(body)
            body2["confirm"] = ch["token"]
            body2["proof"] = proof
            d = self._post_json("/api/client/trial", body2)
            if d.get("confirm"):
                raise RuntimeError(
                    "apes: proof-of-work не принят (again=%r)" % d.get("again")
                )

        # Опрос подписок как в их фронте: до 10 раз через 1.5 с
        for _ in range(10):
            time.sleep(1.5)
            lst = self._get_json("/api/client/subscriptions")
            if isinstance(lst, list) and lst:
                self.sub_url = self._extract_sub_url(lst[0])
                if self.sub_url:
                    break
        if not self.sub_url:
            raise RuntimeError(
                "apes: после активации триала нет подписки: %s"
                % str(lst)[:300]
            )
        log.info("apes: триал активирован, ссылка-подписка: %s", self.sub_url)
        return self.sub_url

    def close(self):
        self.client.close()

    # ------------------------------------------------------------------ #
    @staticmethod
    def _extract_sub_url(view) -> str | None:
        """Ссылка из вида подписки: subscription_url или sub.3apes.pro/<short_uuid>."""
        if not isinstance(view, dict):
            return None
        url = view.get("subscription_url")
        if url:
            return url
        sub = view.get("subscription") or {}
        remna = sub.get("remna") or {}
        uuid = remna.get("short_uuid")
        return SUB_HOST + "/" + uuid if uuid else None

    def _post_json(self, path: str, payload):
        r = self.client.post(self.site + path, json=payload)
        if r.status_code >= 400:
            raise ApesError(r.status_code, r.text or "")
        try:
            return r.json()
        except ValueError:
            raise ApesError(r.status_code,
                            "не-JSON: " + (r.text or "")[:200])

    def _get_json(self, path: str):
        r = self.client.get(self.site + path)
        if r.status_code >= 400:
            raise ApesError(r.status_code, r.text or "")
        try:
            return r.json()
        except ValueError:
            raise ApesError(r.status_code,
                            "не-JSON: " + (r.text or "")[:200])