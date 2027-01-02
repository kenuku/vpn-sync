# vpn-sync

GitHub Actions bot, который заводит бесплатные trial-подписки VPN-провайдеров
(через временные email-адреса или вовсе без почты — зависит от провайдера),
проверяет работоспособность ключей и выкладывает подписки в репозиторий. Запуск — раз в час (`.github/workflows/trial.yml`),
вручную через `workflow_dispatch` или локально: `python run_trial.py [провайдер]`.

## Подписки (URL для VPN-приложений)

Формат — base64 (тот же, что ожидает subscription.txt), каждая ссылка
открывается напрямую через raw.githubusercontent.com:

| Провайдер | Per-provider subscription | Сырой ключ |
|---|---|---|
| Chik-Chirik VPN | https://raw.githubusercontent.com/kenuku/vpn-sync/main/subscriptions/chik_chirik.txt | https://raw.githubusercontent.com/kenuku/vpn-sync/main/keys/chik_chirik.txt |
| Gayka VPN | https://raw.githubusercontent.com/kenuku/vpn-sync/main/subscriptions/gayka.txt | https://raw.githubusercontent.com/kenuku/vpn-sync/main/keys/gayka.txt |
| Parom VPN | https://raw.githubusercontent.com/kenuku/vpn-sync/main/subscriptions/parom.txt | https://raw.githubusercontent.com/kenuku/vpn-sync/main/keys/parom.txt |
| Nexel VPN | https://raw.githubusercontent.com/kenuku/vpn-sync/main/subscriptions/nexel.txt | https://raw.githubusercontent.com/kenuku/vpn-sync/main/keys/nexel.txt |
| 3Apes VPN | https://raw.githubusercontent.com/kenuku/vpn-sync/main/subscriptions/apes.txt | https://raw.githubusercontent.com/kenuku/vpn-sync/main/keys/apes.txt |

Общий (все провайдеры сразу):
https://raw.githubusercontent.com/kenuku/vpn-sync/main/subscription.txt

## Как устроено

- `config.py` — **реестр провайдеров** (`PROVIDERS`): единственное место, куда
  добавляется новый провайдер. Поля: `driver` (`browser` — Playwright+селекторы,
  `api` — чистый HTTP, `parom` — чистый HTTP без email, `nexel` — чистый HTTP
  email+код, `apes` — чистый HTTP email+пароль+код+proof-of-work), `mail_backend`
  (`None` = почта не нужна), `enabled`, `selectors`/`api_base` и т.д.
- `run_trial.py` — оркестратор: health-вердикт ключа → при необходимости новый
  триал через драйвер → сборка `subscriptions/<provider>.txt` + общего
  `subscription.txt`.
- `temp_mail.py` — временные почты: `guerrilla` (Guerrilla Mail API),
  `tempmail_lol` (tempmail.lol, нужен API-ключ) и `smailpro`
  (SmailPro/Sonjj — реальные gmail.com-адреса, нужен платный API-ключ).
- `vpn_provider.py` — browser-драйвер (селекторы из конфига).
- `gayka_provider.py` — api-драйвер для Gayka VPN.
- `parom_provider.py` — драйвер без почты для Parom VPN.
- `nexel_provider.py` — api-драйвер для Nexel VPN (вход по email + код).
- `apes_provider.py` — api-драйвер для 3Apes VPN (email + пароль + код +
  proof-of-work перед триалом).
- `key_health.py` — проверка ключей: для Chik-Chirik, Nexel и 3Apes — страница
  статуса панели (`data-panel`), для Parom — публичные сигналы ссылки-
  подписки sub.parom.cc (404 / expire-заголовок), для остальных — слабая
  проверка доступности URL.

## Провайдеры и их особенности

### Chik-Chirik VPN (driver=browser)
Регистрация на chik-chirikvpn.com через временную почту Guerrilla Mail,
код подтверждения — из письма. Health-check — по встроенному состоянию панели
на странице подписки (единственный достоверный источник; HTTP 200 и заголовок
`subscription-userinfo` могут врать — trial-аккаунты отключаются раньше срока).

### Gayka VPN (driver=api)
Личный кабинет app.gayka.me: регистрация по email → письмо со ссылкой
подтверждения → активация пробного периода (`/cabinet/subscription/trial`) →
ссылка подписки из `/cabinet/subscription`.

**Важно про почту:** gayka.me отклоняет одноразовые email-домены
(`400 "Disposable email addresses are not allowed"`, проверено живьём
2027-01-01). Guerrilla Mail, mail.tm, mailinator, temp-mail.org, yopmail и
прочие домены из стандартного blocklist (~12.7k) **не проходят**. Ротируемые
домены tempmail.lol тоже **не проходят** (проверено живьём:
`7v3.zombierecord.com` → 400), а на бесплатном тарифе домены там не
выбираются — tempmail.lol для gayka не подходит.

Рабочий вариант — **SmailPro** (smailpro.com): выдаёт адреса на НАСТОЯЩИХ
доменах gmail.com/outlook.com (пул арендованных аккаунтов, адрес —
dot-вариант). gayka.me такие принимает (проверено живой регистрацией
2027-01-01). API: `app.sonjj.com/v1/temp_gmail/*`, авторизация заголовком
`X-Api-Key`, credits списываются только за успешные ответы (~$0.003 за
полный цикл триала при $1.00/1000 credits).

Чтобы включить Gayka:
1. Зарегистрироваться на https://my.sonjj.com (регистрация с captcha —
   вручную) и скопировать API-ключ из dashboard.
2. Пополнить баланс credits (минимальный пакет; credits не сгорают).
3. Добавить ключ в GitHub secret `SMAILPRO_API_KEY`
   (локально — в `.env` или окружение).

Без ключа провайдер пропускается с предупреждением, остальные работают как раньше.

У gayka.me также есть rate-limit на регистрацию (~5-6 попыток за короткое
окно → 429); драйвер ретраит с backoff. Из-за отсутствия достоверного
health-сигнала для ключей gayka включён cooldown `refresh_cooldown_hours: 24`
(новый триал не чаще раза в сутки, пока не появится способ проверять ключи).

### Parom VPN (driver=parom, без почты)
Самый простой провайдер: почта, captcha и Telegram не нужны вообще.
`POST /lk/signup` (пустое тело + same-origin заголовки — без них 403)
анонимно создаёт аккаунт и показывает код доступа (боту он не нужен),
`POST /lk/trial` активирует триал на 3 дня (2 устройства, 10 ГБ) и отдаёт
ссылку-подписку `https://sub.parom.cc/<token>` (проверено живьём 2027-01-01).
Health-check достоверный: Clash-UA получает заголовок
`Subscription-Userinfo: expire=<unix>` (совпадает с реальным концом триала),
браузерный UA — публичную страницу статуса; неверный ключ → 404.
Ничего настраивать не нужно — провайдер включён из коробки.

### Nexel VPN (driver=nexel)
Вход по email + 6-значному коду (кабинет Next.js):
`POST /api/auth/email-code` → письмо «NNNNNN — код для входа в NexelVPN» →
`POST /api/auth/verify-email-code` → сессионная cookie →
`POST /api/user/trial` (триал: 5 дней, 100 ГБ, 1 устройство, без карты) →
`GET /api/user/subscriptions` → ссылка-подписка
`https://sub.nexelvpn.ru/<token>`. Всё проверено живьём 2027-01-02.

**Важно про почту:** nexel принимает домены Guerrilla Mail на этапе ВХОДА,
но триал выдаёт только «популярным» почтовым провайдерам — на guerrilla-
адресе `POST /api/user/trial` отвечает `{"error": "trial_email_not_allowed"}`
(проверено живьём). Поэтому провайдер использует тот же backend smailpro,
что и Gayka (реальные gmail.com-адреса): нужен API-ключ `SMAILPRO_API_KEY`
(см. раздел Gayka VPN). Без ключа провайдер пропускается с предупреждением.

Health-check — чиховский: страница подписки (браузерный UA) содержит
`data-panel` (base64-JSON: `userStatus` EXPIRED / `isActive` / `daysLeft` /
трафик); истёкший ключ → вердикт «dead» (проверено живьём на истёкшей
подписке). Неверный ключ → 502 → «unknown», а не «dead» (502 может быть
и аварией панели).

### 3Apes VPN (driver=apes)
Регистрация по email + случайному паролю (кабинет на Vite SPA):
`POST /api/client/auth/email/register` → письмо «Код для регистрации в
3Apes: NNNNNN» (6 цифр, 15 минут) → `POST .../register/confirm` →
Bearer-токен → `GET /api/client/trial` (триал: 3 дня, 20 ГБ, 7 устройств,
без карты) → `POST /api/client/trial` с proof-of-work →
`GET /api/client/subscriptions` → ссылка-подписка
`https://sub.3apes.pro/<short_uuid>`. Всё проверено живьём 2027-01-02.

**Проверка «вы не робот» перед триалом** — это proof-of-work (SHA-256:
nonce, при котором дайджест имеет 18 нулевых бит в начале), а не капча:
свой фронтенд 3apes считает его в JS по кнопке «Я не робот», человек
ничего не решает. Драйвер решает его сам (доли секунды) и выдерживает
клиентскую задержку 2.1 с. Настоящие капчи сайта (Turnstile / Yandex
SmartCaptcha, `kind: "captcha"`) при регистрации и триале не выдавались;
если вдруг выдадут — драйвер честно падает с ошибкой (обхода нет).

**Важно про почту:** 3apes принимает домены Guerrilla Mail и на
регистрацию, и на триал (проверено живьём) — backend guerrilla, никаких
платных ключей не нужно.

Health-check — чиховский: страница подписки с браузерным UA **обязательно
с заголовком `Accept: text/html`** (без него 3apes отвечает 502) содержит
`data-panel` (`userStatus` ACTIVE / EXPIRED, `isActive`, `daysLeft`,
трафик) — проверено живьём: свежий ключ → «alive», истёкший → «dead».
Неверный ключ → 502 → «unknown». Заголовок `subscription-userinfo` у
3apes честный (expire совпадает с датой истечения панели). Нюанс: YAML по
Clash-UA всегда содержит только заглушку-прокси «Ваше устройство не
поддерживается!» — и у активной подписки тоже, поэтому единственный
достоверный сигнал — data-panel.

## Как добавить провайдера

1. Добавить запись в `PROVIDERS` в `config.py`.
2. Если драйвер `browser` — указать `signup_url`, `selectors` и строки UI
   (кнопка триала, признаки активной подписки, host подписки).
3. Если драйвер `api` — написать модуль с интерфейсом
   `register(email)` / `message_predicate(msg)` / `confirm_from_message(msg)` /
   `finish() -> sub_url` / `close()` (образцы — `gayka_provider.py`,
   `nexel_provider.py`, `apes_provider.py`) и зарегистрировать его в `DRIVERS` в `run_trial.py`.
   Если провайдеру не нужна почта — `mail_backend: None` в конфиге и
   `register(None)` в драйвере (образец — `parom_provider.py`). Если у
   провайдера есть публичная страница статуса с `data-panel` — добавить
   драйвер в ветку `("browser", "nexel", "apes")` в `key_verdict`.
4. При необходимости — добавить хосты подписки в `valid_hosts`, чтобы
   `is_valid_key` не отбрасывал ключи.