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
| GRANA VPN | https://raw.githubusercontent.com/kenuku/vpn-sync/main/subscriptions/grana.txt | https://raw.githubusercontent.com/kenuku/vpn-sync/main/keys/grana.txt |
| VeilVPN | https://raw.githubusercontent.com/kenuku/vpn-sync/main/subscriptions/veilvpn.txt | https://raw.githubusercontent.com/kenuku/vpn-sync/main/keys/veilvpn.txt |

Общий (все провайдеры сразу):
https://raw.githubusercontent.com/kenuku/vpn-sync/main/subscription.txt

## Как устроено

- `config.py` — **реестр провайдеров** (`PROVIDERS`): единственное место, куда
  добавляется новый провайдер. Поля: `driver` (`browser` — Playwright+селекторы,
  `api` — чистый HTTP, `parom` — чистый HTTP без email, `nexel` — чистый HTTP
  email+код, `apes` — чистый HTTP email+пароль+код+proof-of-work,
  `grana` — чистый HTTP, короткий 3-часовой триал без чтения почты,
  `veilvpn` — чистый HTTP, гостевой триал без email; два зеркала
  подписки), `mail_backend`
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
- `grana_provider.py` — api-драйвер для GRANA VPN (случайный gmail.com-адрес,
  короткий 3-часовой триал без чтения почты; одноразовые домены сайт отклоняет).
- `veilvpn_provider.py` — api-драйвер для VeilVPN (гостевой триал без email;
  `finish()` возвращает обе ссылки-зеркала подписки построчно).
- `key_health.py` — проверка ключей: для Chik-Chirik, Nexel и 3Apes — страница
  статуса панели (`data-panel`), для Parom — публичные сигналы ссылки-
  подписки sub.parom.cc (404 / expire-заголовок), для GRANA — реальный vs
  stub sing-box конфиг + заголовок subscription-userinfo на sub.thegranat.com,
  для VeilVPN — реальный конфиг по Clash-UA на одном из двух зеркал
  (get.nodecache.ru / link.veilvpn.fans), для остальных — слабая проверка
  доступности URL.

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

### GRANA VPN (driver=grana)
Регистрация на thegranat.com по случайному gmail.com-адресу + случайному
паролю (`mail_backend: None` — почту читать не нужно; драйвер сам генерирует
адрес 18 символов @ gmail.com). Кабинет — одностраничное приложение с
инлайн-JS; форма API проверена по его коду и живым запросам:
`POST /api/mobile/auth` {email, password, register: true, trial: true} →
Bearer-токен → `GET /api/auth/me` → subscription.sub_url — ссылка-подписка
`https://sub.thegranat.com/<token>` (запасной хост sub.granavpn.com; кабинет
сам подменяет хосты местами). Ссылку-подтверждение драйвер не читает и не
переходит по ней.

**Триал:** короткий — 3 часа / 80 ГБ (проверено живьём: заголовок
subscription-userinfo отдаёт честный expire ≈ +3 ч от регистрации). Полный
триал (~2 дня) требует подтверждения почты на реальном домене — сознательно
не используется: бот просто обновляет короткий триал примерно раз в 3 часа.
thegranat.com отклоняет одноразовые домены на регистрации («Одноразовая почта
не подходит — укажите свою обычную: Gmail, Mail.ru, Яндекс и т.п.» — проверено
живьём 2027-01-02), поэтому драйвер использует только настоящие gmail.com
адреса. Без карты; капчи и proof-of-work у сайта нет вообще.

Health-check — НЕ data-panel (у thegranat его нет: браузерному UA 404
«not found» и у истёкшего, и у мусорного ключа). Вместо этого сигнал — сам
sing-box конфиг по «приложенческому» UA (Clash и подобные — проверено живьём):
реальные серверы (86+ vless «🇪🇺 Автовыбор») = «alive», заглушка (~450 Б,
vless 127.0.0.1:1, нулевой uuid) = «dead» — это и есть сигнал истечения
thegranat. При наличии заголовка subscription-userinfo (он появляется через
несколько минут после регистрации) дополнительно проверяются expire/трафик;
его отсутствие сразу после регистрации живость не отменяет. Хост троттлит
частые запросы (серия проб → ConnectTimeout), поэтому при сетевых ошибках
вердикт «unknown» (решение об обновлении принимает cooldown), а не «dead».
Проверено живьём 2027-01-02: свежий 3-часовой ключ → «alive», истёкший
пример → «dead».

### VeilVPN (driver=veilvpn)
Регистрация на veilvpn.fans вообще без email и капчи: драйвер вызывает
`POST /api/cab/auth/guest` {} → гостевой Bearer-токен, затем `POST /api/cab/key`
со случайными метками `{br: 24 hex, fp: 16 hex}` (имитация браузера и
отпечатка — триал даётся «тому же браузеру или тому же телефону в той же сети
раз в 24 ч», поэтому метки каждый раз новые). В ответе `keys[0].subUrl`
(основное зеркало) и `keys[0].backupSubUrl` (резервное) — **обе ссылки
попадают в подписку** (решение пользователя 2027-01-02: клиент использует то
зеркало, которое доступно в его сети). `mail_backend: None`, почта не нужна.

**Триал:** 3 дня / 5 ГБ на гостевой аккаунт (проверено живьём: API-ответ
`trial.days=3`, `trialGb.cap=5000000000`). Повторный триал с того же
«браузера»/сети в течение 24 ч сайт отклоняет (`trial_repeat`), поэтому бот
берёт свежие случайные метки и обновляется по cooldown = длине триала (72 ч),
а не по дате.

Зеркала подписки: основное `https://get.nodecache.ru/sub/<token>`, резервное
`https://link.veilvpn.fans:8443/sub/<token>` (один и тот же токен в пути). По
«приложенческому» UA (Clash) отдают Clash/mihomo YAML-профиль, по дефолтному
UA — base64-список vless-ссылок. Health-check (в отличие от grana) опрашивает
**оба зеркала**: ключ «alive», если хотя бы одно отдаёт реальный конфиг;
«dead», если оба 404; «unknown» при сетевых ошибках/троттлинге (решение
принимает cooldown). Заголовок subscription-userinfo у veilvpn отдаёт
`total=0` (лимит 5 ГБ в нём не заявлен), поэтому сигнал живости — наличие
реального конфига, а не expire-заголовка. Хосты троттлят частые запросы
(серия проб → ConnectTimeout), поэтому при сетевых ошибках вердикт «unknown»,
а не «dead».

## Как добавить провайдера

1. Добавить запись в `PROVIDERS` в `config.py`.
2. Если драйвер `browser` — указать `signup_url`, `selectors` и строки UI
   (кнопка триала, признаки активной подписки, host подписки).
3. Если драйвер `api` — написать модуль с интерфейсом
   `register(email)` / `message_predicate(msg)` / `confirm_from_message(msg)` /
   `finish() -> sub_url` / `close()` (образцы — `gayka_provider.py`,
   `nexel_provider.py`, `apes_provider.py`, `grana_provider.py`) и
   зарегистрировать его в `DRIVERS` в `run_trial.py`.
   Если провайдеру не нужна почта — `mail_backend: None` в конфиге и
   `register(None)` в драйвере (образцы — `parom_provider.py`,
   `grana_provider.py`). Если у
   провайдера есть публичная страница статуса с `data-panel` — добавить
   драйвер в ветку `("browser", "nexel", "apes")` в `key_verdict`; если
   вместо неё есть свои сигналы у самой ссылки-подписки — отдельная ветка
   в `key_verdict` + функция в `key_health.py` (образец — grana →
   `evaluate_grana_key`).
   Провайдер может держать несколько ссылок-подписок (зеркала): `finish()`
   возвращает их через `\n`, ключ кладётся в `keys/<provider>.txt` построчно,
   а оркестратор (`current_key_urls`) и health опрашивают все строки
   (образец — veilvpn → `evaluate_veilvpn_key`).
4. При необходимости — добавить хосты подписки в `valid_hosts`, чтобы
   `is_valid_key` не отбрасывал ключи.