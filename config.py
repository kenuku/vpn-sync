import os
from dotenv import load_dotenv

load_dotenv()

# Fallback temp-mail backend for providers without an explicit "mail_backend".
TEMP_MAIL_BACKEND = os.getenv("TEMP_MAIL_BACKEND", "mailtm")

KEYS_DIR = "keys"
SUBSCRIPTIONS_DIR = "subscriptions"
SUBSCRIPTION_FILE = "subscription.txt"

# Registry of VPN providers — the single place to add a new provider.
#
# Common fields:
#   name                    human-readable name
#   driver                  "browser" (Playwright + selectors) or "api" (pure HTTP)
#   enabled                 False to skip the provider entirely
#   mail_backend            temp_mail.py backend name (fallback: TEMP_MAIL_BACKEND)
#   mail_timeout            seconds to wait for the confirmation email (default 180)
#   refresh_cooldown_hours  min hours between refreshes when the health verdict is
#                           "unknown" (0 = refresh on every unknown verdict, as before)
#   valid_hosts             extra hostname substrings that mark a key as valid
#
# driver="browser" additionally requires:
#   signup_url, selectors{email,submit,code_input,code_submit},
#   sub_host, capture_hosts, trial_button_text, connect_button_text,
#   active_indicators, cabinet_url
#
# driver="api" (GaykaProvider) additionally requires:
#   api_base, site_url
#
# driver="parom" (ParomProvider) doesn't need email at all:
#   mail_backend: None отключает этапы временной почты в run_trial.py
#   (аккаунт создаёт POST /lk/signup — проверено live 2027-01-01).
#   Опционально: signup_url, trial_url, site_url.
#
# driver="nexel" (NexelProvider) — чистый HTTP, вход по email + 6-значному
# коду (POST /api/auth/email-code → verify-email-code → /api/user/trial →
# /api/user/subscriptions). Проверено live 2027-01-02.
#   Опционально: site_url. Здоровье ключа — чиховский data-panel на
#   странице sub.nexelvpn.ru (fetch_panel_state + evaluate_key_state).
#
# driver="apes" (ApesProvider) — чистый HTTP: регистрация по email +
# случайному паролю, 6-значный код, затем триал с proof-of-work
# (SHA-256, kind "work"; настоящие капчи сайта при этом не выдаются).
# Проверено live 2027-01-02. Опционально: site_url. Здоровье ключа —
# чиховский data-panel на sub.3apes.pro (браузерный UA ОБЯЗАТЕЛЬНО с
# Accept: text/html, иначе 502).

# driver="grana" (GranaProvider) — чистый HTTP, КОРОТКИЙ триал на 3 часа
# БЕЗ подтверждения почты: драйвер сам генерирует случайный gmail.com-
# адрес (thegranat.com блокирует одноразовые домены, но gmail.com
# пропускает — live 2027-01-02), регистрация сразу запускает триал,
# ссылка-подписка из GET /api/auth/me -> subscription.sub_url.
# mail_backend: None — почтовый backend не нужен (письмо-подтверждение не
# читается, SMAILPRO_API_KEY не требуется). Полный триал (~2 дня) требует
# подтверждения ящика на реальном домене — сознательно не используется.
# Здоровье — реальный vs stub sing-box конфиг + заголовок
# subscription-userinfo на sub.thegranat.com (см. evaluate_grana_key).

# driver="veilvpn" (VeilvpnProvider) — чистый HTTP, гостевой триал БЕЗ email:
# POST /api/cab/auth/guest (пустое тело) анонимно создаёт аккаунт,
# POST /api/cab/key со случайными метками устройства (br/fp) выдаёт
# триал-ключ — 3 дня / 5 ГБ, без email/капчи/Telegram (проверено live
# 2027-01-02). mail_backend: None — почтовый backend не нужен. Используются
# ОБА зеркала подписки (get.nodecache.ru + link.veilvpn.fans:8443 — решение
# пользователя 2027-01-02): обе ссылки в keys/veilvpn.txt и в
# subscription.txt; здоровье (evaluate_veilvpn_key) опрашивает оба.

PROVIDERS = {
    "chik_chirik": {
        "name": "Chik-Chirik VPN",
        "driver": "browser",
        "enabled": True,
        "mail_backend": "guerrilla",
        "signup_url": "https://chik-chirikvpn.com/registration",
        "interval_days": 2,
        "selectors": {
            "email":       "input[type='email'], input[name*='mail'], input[placeholder*='mail'], input[placeholder*='Почт']",
            "submit":      "button[type='submit'], button:has-text('Получить код'), button:has-text('Продолжить'), button:has-text('Далее')",
            "code_input":  "input[autocomplete='one-time-code'], input[inputmode='numeric'], input[name*='code'], input[placeholder*='код'], input[maxlength='6'], input[maxlength='4'], input[type='tel'], input[type='number']",
            "code_submit": "button[type='submit'], button:has-text('Войти'), button:has-text('Подтвердить'), button:has-text('Продолжить')",
        },
        "sub_host": "sub.chik-chirikvpn.com",
        "capture_hosts": ["chik-chirikvpn.com"],
        "trial_button_text": "попробовать бесплатно",
        "connect_button_text": "подключить vpn",
        "active_indicators": ["дня осталось", "дней осталось", "Действует до", "Ссылка на подписку"],
        "cabinet_url": "https://chik-chirikvpn.com/cabinet",
    },
    "gayka": {
        "name": "Gayka VPN",
        "driver": "api",
        "enabled": True,
        "mail_backend": "smailpro",
        "api_base": "https://app.gayka.me/api",
        "site_url": "https://app.gayka.me",
        # gayka.me rejects disposable-email domains at registration
        # ("Disposable email addresses are not allowed" — verified live
        # 2027-01-01): Guerrilla Mail, mail.tm, mailinator, temp-mail.org,
        # yopmail etc. are blocked. tempmail.lol's rotating pool domains are
        # ALSO blocked (verified live: 7v3.zombierecord.com -> 400), and
        # free-tier pool domains are not selectable — so tempmail.lol cannot
        # serve gayka. SmailPro (smailpro.com) hands out addresses on REAL
        # gmail.com/outlook.com domains (pool of owned accounts), which
        # gayka accepts (user verified a successful registration 2027-01-01).
        # Its API needs a paid-credits key in SMAILPRO_API_KEY (GitHub
        # secret for CI); without the key the provider is skipped.
        "refresh_cooldown_hours": 24,  # no reliable health signal for gayka keys yet
    },
    "parom": {
        "name": "Parom VPN",
        "driver": "parom",
        "enabled": True,
        # Почта не нужна: POST /lk/signup (пустое тело, same-origin
        # заголовки) анонимно создаёт аккаунт, POST /lk/trial активирует
        # трёхдневный триал и отдаёт ссылку-подписку
        # https://sub.parom.cc/<token> (проверено live 2027-01-01).
        # mail_backend: None — run_trial.py пропускает этапы временной почты.
        "mail_backend": None,
        "signup_url": "https://parom.cc/lk/signup",
        "trial_url": "https://parom.cc/lk/trial",
        "valid_hosts": ["sub.parom.cc"],
        # Сигнал здоровья достаточно хороший (sub.parom.cc: 404=dead,
        # 200+expire=alive), но 5xx при аварии — неоднозначны → cooldown
        # для вердикта "unknown".
        "refresh_cooldown_hours": 12,
    },
    "nexel": {
        "name": "Nexel VPN",
        "driver": "nexel",
        "enabled": True,
        # Вход (email + 6-значный код) nexel принимает и на guerrilla-доменах,
        # но триал выдаёт только «популярным» почтовым провайдерам:
        # POST /api/user/trial → {"error": "trial_email_not_allowed"}
        # (проверено live 2027-01-02). Поэтому backend — те же реальные
        # gmail.com-адреса smailpro, что и у gayka; без SMAILPRO_API_KEY
        # провайдер пропускается.
        "mail_backend": "smailpro",
        "site_url": "https://nexelvpn.ru",
        "valid_hosts": ["sub.nexelvpn.ru"],
        # Триал: 5 дней / 100 ГБ / 1 устройство, без карты.
        # Здоровье — чиховский data-panel на странице sub.nexelvpn.ru
        # (userStatus EXPIRED и т.п.), сигнал надёжен → cooldown для
        # "unknown" не нужен (как у chik): обновляем при каждом unknown.
    },
    "grana": {
        "name": "GRANA VPN",
        "driver": "grana",
        "enabled": True,
        # Короткий триал на 3 часа БЕЗ подтверждения почты (решение
        # пользователя 2027-01-02): драйвер сам генерирует случайный
        # gmail.com-адрес (thegranat.com отклоняет одноразовые домены —
        # «Одноразовая почта не подходит…» — но gmail.com пропускает,
        # проверено live 2027-01-02). Письмо-подтверждение не читается,
        # поэтому mail_backend: None — SMAILPRO_API_KEY не нужен и CI
        # гоняет провайдера без секретов.
        "mail_backend": None,
        "site_url": "https://thegranat.com",
        "valid_hosts": ["sub.thegranat.com", "sub.granavpn.com"],
        # Триал: ~3 часа / 80 ГБ (по live-ключу), без карты; капчи и
        # proof-of-work у сайта нет. Здоровье — НЕ data-panel (её у
        # thegranat нет: 404 «not found» браузерному UA), а реальный vs
        # stub sing-box конфиг + заголовок subscription-userinfo на
        # sub.thegranat.com; хост троттлит частые запросы → cooldown для
        # вердикта "unknown" (dead → обновление сразу, без cooldown).
        "refresh_cooldown_hours": 3,
    },

    "apes": {
        "name": "3Apes VPN",
        "driver": "apes",
        "enabled": True,
        # Регистрация (email + пароль + 6-значный код) и триал 3apes.pro
        # принимают guerrilla-домены (проверено live 2027-01-02:
        # регистрация → код → Bearer-токен → триал с proof-of-work →
        # ссылка-подписка ACTIVE). Backend по умолчанию — guerrilla,
        # никаких платных ключей не нужно.
        "mail_backend": "guerrilla",
        "site_url": "https://3apes.pro",
        "valid_hosts": ["sub.3apes.pro"],
        # Триал: 3 дня / 20 ГБ / 7 устройств, без карты.
        # Здоровье — чиховский data-panel на странице sub.3apes.pro
        # (userStatus ACTIVE/EXPIRED), сигнал надёжен → cooldown для
        # "unknown" не нужен (как у chik): обновляем при каждом unknown.
    },
    "veilvpn": {
        "name": "VeilVPN",
        "driver": "veilvpn",
        "enabled": True,
        # Гостевой триал БЕЗ email: POST /api/cab/auth/guest (пустое тело)
        # анонимно создаёт аккаунт, POST /api/cab/key со случайными метками
        # устройства (br/fp) выдаёт триал-ключ — 3 дня / 5 ГБ, без
        # email/капчи/Telegram (проверено live 2027-01-02). mail_backend:
        # None — почтовый backend не нужен, CI гоняет провайдера без
        # секретов (как parom/grana).
        "mail_backend": None,
        "site_url": "https://veilvpn.fans",
        # ОБА зеркала подписки (решение пользователя 2027-01-02:
        # использовать оба): основное get.nodecache.ru + запасное
        # link.veilvpn.fans:8443. Обе ссылки хранятся в keys/veilvpn.txt
        # (по одной в строке) и обе попадают в subscription.txt; клиент
        # берёт доступное с его сети зеркало.
        "valid_hosts": ["get.nodecache.ru", "link.veilvpn.fans"],
        # Триал: 3 дня / 5 ГБ, без карты; капчи и proof-of-work у сайта нет.
        # Зеркала АГРЕССИВНО троттлят частые запросы -> здоровье часто
        # «unknown» -> cooldown для вердикта «unknown» равен сроку триала
        # (72 ч): перезапись происходит при истечении триала, без растраты
        # триалов и без почасового спама. dead (404) -> обновление сразу,
        # без cooldown.
        "refresh_cooldown_hours": 72,
    },
}