"""Проверка работоспособности текущей подписки (key health check).

Страница статуса провайдера (отдаётся по subscription-URL «браузерным»
клиентам) встраивает состояние панели в атрибут
<div id="sbpg" data-panel="..."> — base64-JSON с полями
isActive / userStatus / expiresAt / трафик. Достаточно обычного HTTP-запроса
с браузерными заголовками, JS-рендер не нужен.

Важно: заголовок subscription-userinfo (expire=...) — номинальный и может
противоречить реальному статусу: провайдер отключал trial-аккаунты
(userStatus=DISABLED, daysLeft=0) раньше срока. Ориентир — только
состояние из data-panel.
"""
import base64
import json
import logging
import re
import time
from datetime import datetime, timezone

import httpx

log = logging.getLogger(__name__)

# Сервер отдаёт страницу статуса только «браузерным» клиентам:
# остальным User-Agent'ам — конфиг-заглушка («Приложение не поддерживается»).
BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

PANEL_RE = re.compile(r'data-panel="([^"]+)"')

# userStatus, при которых ключ точно мёртв
DEAD_STATUSES = {"DISABLED", "DELETED", "BLOCKED", "EXPIRED"}


def fetch_panel_state(sub_url: str, attempts: int = 3, retry_delay: int = 10):
    """Загрузить страницу статуса и вернуть распарсенный JSON состояния панели.

    Возвращает None, если страницу не удалось получить/распарсить после всех
    попыток — это «неизвестно», а не «мертво»; вызывающий код не должен
    принимать решение о новом триале вслепую.
    """
    last_err = "unknown error"
    for attempt in range(1, attempts + 1):
        try:
            r = httpx.get(sub_url, headers=BROWSER_HEADERS, timeout=20.0,
                          follow_redirects=True)
            if r.status_code != 200:
                last_err = f"HTTP {r.status_code}"
            else:
                m = PANEL_RE.search(r.text)
                if not m:
                    last_err = "no data-panel in page"
                else:
                    b64 = m.group(1)
                    return json.loads(
                        base64.b64decode(b64 + "=" * (-len(b64) % 4))
                    )
        except Exception as e:
            last_err = f"{type(e).__name__}: {e}"
        log.warning("key health: попытка %d/%d не удалась: %s",
                    attempt, attempts, last_err)
        if attempt < attempts:
            time.sleep(retry_delay)
    log.error("key health: страница недоступна после %d попыток (%s)",
              attempts, last_err)
    return None


def check_url_reachable(sub_url: str, attempts: int = 3, retry_delay: int = 10) -> str:
    """Слабый health-сигнал для провайдеров без публичной страницы статуса.

    Устойчивые сетевые ошибки / HTTP 5xx после всех попыток → 'dead'.
    Всё остальное → 'unknown': доступность страницы не доказывает
    работоспособность ключа (см. docstring модуля — 200 у Chik-Chirik
    отдаётся и для отключённых trial-аккаунтов), но и «мертвым» без
    панель-данных ключ объявлять нельзя.
    """
    if not sub_url.lower().startswith(("http://", "https://")):
        # Не-HTTP ключ (vless:// и т.п.) — по URL не проверяем в принципе
        return "unknown"

    last_err = "unknown error"
    for attempt in range(1, attempts + 1):
        try:
            r = httpx.get(sub_url, headers=BROWSER_HEADERS, timeout=20.0,
                          follow_redirects=True)
            if r.status_code < 500:
                # Страница отвечает — живость без авторизованной панели
                # не утверждаем, но и не мёртвим ключ
                return "unknown"
            last_err = f"HTTP {r.status_code}"
        except Exception as e:
            last_err = f"{type(e).__name__}: {e}"
        log.warning("key health (%s): попытка %d/%d не удалась: %s",
                    sub_url[:60], attempt, attempts, last_err)
        if attempt < attempts:
            time.sleep(retry_delay)
    log.error("key health (%s): недоступен после %d попыток (%s)",
              sub_url[:60], attempts, last_err)
    return "dead"


def evaluate_key_state(state) -> str:
    """Вернуть 'alive' | 'dead' | 'unknown' по состоянию панели."""
    if state is None:
        return "unknown"
    resp = state.get("response")
    if not isinstance(resp, dict):
        return "unknown"

    if resp.get("isFound") is False:
        log.info("key health: подписка не найдена в панели")
        return "dead"

    user = resp.get("user")
    if not isinstance(user, dict) or "isActive" not in user:
        # структура страницы изменилась — лучше не трогать ключ
        log.warning("key health: неожиданная структура data-panel: %s",
                    str(state)[:200])
        return "unknown"

    status = str(user.get("userStatus") or "").upper()
    if status in DEAD_STATUSES:
        log.info("key health: userStatus=%s", status)
        return "dead"

    if not user.get("isActive"):
        log.info("key health: isActive=false (daysLeft=%s)",
                 user.get("daysLeft"))
        return "dead"

    expires = user.get("expiresAt")
    if expires:
        try:
            dt = datetime.fromisoformat(str(expires).replace("Z", "+00:00"))
            if dt <= datetime.now(timezone.utc):
                log.info("key health: срок истёк %s", expires)
                return "dead"
        except ValueError:
            pass

    try:
        used = int(user.get("trafficUsedBytes") or 0)
        limit = int(user.get("trafficLimitBytes") or 0)
        if limit and used >= limit:
            log.info("key health: трафик исчерпан (%s/%s)", used, limit)
            return "dead"
    except (TypeError, ValueError):
        pass

    return "alive"


# --------------------------------------------------------------------- #
# Паром (parom.cc)
# --------------------------------------------------------------------- #
# Ссылка-подписка проверяется без входа, по двум публичным сигналам
# (проверено live 2027-01-01):
#   * Clash UA → 200 + заголовок Subscription-Userinfo: expire=<unix ts>
#     (заголовок точно совпадает с реальным концом триал-периода);
#   * браузерный UA → 200-публичная страница «Пробный период активен
#     ещё N дней» или 404 «Подписка не найдена».
# Неверный/истёкший ключ → 404 (браузер) или 502 (Clash); 5xx и сетевые
# ошибки неоднозначны (может быть авария провайдера) → "unknown",
# решение об обновлении принимает cooldown провайдера.

CLASH_HEADERS = {
    "User-Agent": "clash-verge/v1.5.0",
    "Accept": "*/*",
}

PAROM_NOT_FOUND_RE = re.compile(r"Подписка не найдена")
PAROM_ACTIVE_RE = re.compile(
    r"Пробный период активен|Подписка активна|активен ещё", re.I)
# Мёртвые состояния (формулировки страницы подтверждены живьём 2027-01-02):
#  * истечение триала;
#  * device-flag: «Пробный период уже был… устройство уже получало пробный
#    период на другом аккаунте, поэтому второй закрыт» — parom закрывает
#    триал, если устройство уже использовало триал на ДРУГОМ аккаунте
#    (один триал на устройство, навсегда). В этом случае expire-заголовок
#    усекается до момента закрытия — probe #1 всё равно даёт "dead".
#  * исчерпание трафика: «Пробный трафик закончился» — download>=total в
#    заголовке, НО expire= остаётся в будущем (заголовок ВРЁТ — тот же
#    урок, что у chik: никогда не верить 200/заголовку без подтверждения).
PAROM_EXPIRED_RE = re.compile(
    r"Пробный период (закончен|закончился|истёк|истек)|"
    r"Пробный период уже был|второй закрыт|уже получал|"
    r"подписка истекла|срок действия истёк|срок истёк|не активна|"
    r"трафик закончился|трафик исчерпан", re.I)


def _parom_probe_once(sub_url: str):
    """Один проход обоих проб: "alive"/"dead" или None (неоднозначно).

    Заголовок Subscription-Userinfo может врать о состоянии (доказано:
    у исчерпанного трафика expire= остаётся в будущем), поэтому вердикт
    "alive" по одному заголовку не принимается — его подтверждает страница.
    """
    header_alive = False
    # 1) машиночитаемый сигнал: Subscription-Userinfo для Clash UA
    try:
        r = httpx.get(sub_url, headers=CLASH_HEADERS, timeout=20.0)
        if r.status_code == 200:
            ui = r.headers.get("subscription-userinfo", "")
            fields = {k: int(v) for k, v in re.findall(r"(\w+)=(\d+)", ui)}
            expire = fields.get("expire")
            if expire is not None:
                dt = datetime.fromtimestamp(expire, timezone.utc)
                if dt <= datetime.now(timezone.utc):
                    log.info("key health (parom): подписка истекла %s", dt)
                    return "dead"
                header_alive = True
                log.info("key health (parom): expire-заголовок обещает активность до %s", dt)
            download = fields.get("download", 0)
            total = fields.get("total", 0)
            if total and download >= total:
                log.info("key health (parom): трафик исчерпан (%s/%s байт)", download, total)
                return "dead"
        elif r.status_code == 404:
            return "dead"
    except Exception as e:
        log.warning("key health (parom): Clash-проба не удалась: %s", e)

    # 2) публичная страница для браузерного UA
    try:
        r = httpx.get(sub_url, headers=BROWSER_HEADERS, timeout=20.0,
                      follow_redirects=True)
        if r.status_code == 404:
            return "dead"
        if r.status_code == 200:
            if PAROM_NOT_FOUND_RE.search(r.text):
                log.info("key health (parom): страница говорит «подписка не найдена»")
                return "dead"
            if PAROM_EXPIRED_RE.search(r.text):
                log.info("key health (parom): страница говорит о смерти подписки")
                return "dead"
            if PAROM_ACTIVE_RE.search(r.text):
                return "alive"
    except Exception as e:
        log.warning("key health (parom): проб страницы не удалась: %s", e)

    # 3) страница не дала вердикта — откатываемся к заголовку
    if header_alive:
        log.info("key health (parom): страница неоднозначна, верим expire-заголовку")
        return "alive"
    return None


def evaluate_parom_key(sub_url: str, attempts: int = 2,
                       retry_delay: int = 5) -> str:
    """Вердикт здоровья ссылки-подписки Парома: alive/dead/unknown.

    "unknown" — только если оба проба неоднозначны (5xx/сеть/изменилась
    страница); решение об обновлении при этом принимает cooldown.
    """
    for attempt in range(1, attempts + 1):
        verdict = _parom_probe_once(sub_url)
        if verdict:
            return verdict
        if attempt < attempts:
            time.sleep(retry_delay)
    log.warning("key health (parom): нет однозначного сигнала после %d попыток",
                attempts)
    return "unknown"


# --------------------------------------------------------------------- #
# GRANA (thegranat.com / sub.thegranat.com)
# --------------------------------------------------------------------- #
# Страницы статуса (data-panel) у thegranat НЕТ: браузерный UA получает
# 404 «not found» и у истёкшего, и у мусорного ключа (проверено live
# 2027-01-02). Вместо этого сигнал — сам sing-box JSON, который
# ссылка-подписка отдаёт «приложенческим» UA (clash/sing-box/happ/
# karing/v2rayng — проверено live):
#   * живой ключ → 200 + реальный конфиг (~170–178 КБ, 86+ vless-серверов
#     «🇪🇺 Автовыбор»); заголовок subscription-userinfo обычно присутствует
#     (expire честный: +3 ч у короткого триала, ~2 сут у полного — live),
#     но сразу после регистрации может ещё не быть;
#   * истёкший ключ → 200 + заглушка ~450 Б (vless 127.0.0.1:1, нулевой
#     uuid, remarks «Лимит устройств: 2…»).
# Вердикт: заглушка = dead (конфиг и есть продукт; заголовок — вторичная
# метаданные); реальный конфиг = alive (при наличии заголовка дополнительно
# проверяем expire/трафик). Хост троттлит частые запросы (серия проб →
# ConnectTimeout), поэтому сетевые ошибки/5xx — «unknown» (решение
# принимает cooldown), а не «dead».

GRANA_STUB_ADDRESSES = {"", "127.0.0.1", "0.0.0.0", "::1", "localhost"}


def _grana_config_is_stub(body: str) -> bool:
    """True, если в sing-box JSON нет ни одного реального vless-сервера."""
    try:
        cfg = json.loads(body)
    except ValueError:
        return True
    if not isinstance(cfg, list):
        return True
    for entry in cfg:
        for ob in (entry or {}).get("outbounds") or []:
            if ob.get("protocol") != "vless":
                continue
            for v in ((ob.get("settings") or {}).get("vnext")) or []:
                addr = str(v.get("address") or "").strip()
                if addr and addr not in GRANA_STUB_ADDRESSES:
                    return False
    return True


def evaluate_grana_key(sub_url: str, attempts: int = 3,
                       retry_delay: int = 10) -> str:
    """Вердикт здоровья ссылки-подписки GRANA: alive/dead/unknown.

    Сигнал — сам sing-box конфиг по Clash UA: реальные серверы = alive,
    заглушка (127.0.0.1, нулевой uuid) = dead. При наличии заголовка
    subscription-userinfo дополнительно проверяем expire/трафик (expire
    честный и для короткого 3-часового, и для полного триала — проверено
    live). Сетевые ошибки/5xx → «unknown» (хост троттлит — не объявляем
    ключ мёртвым вслепую).
    """
    last_err = "unknown error"
    for attempt in range(1, attempts + 1):
        try:
            r = httpx.get(sub_url, headers=CLASH_HEADERS, timeout=20.0,
                          follow_redirects=True)
        except Exception as e:
            last_err = f"{type(e).__name__}: {e}"
            log.warning("key health (grana): попытка %d/%d не удалась: %s",
                        attempt, attempts, last_err)
            if attempt < attempts:
                time.sleep(retry_delay)
            continue
        if r.status_code == 404:
            log.info("key health (grana): 404 — ключ не найден")
            return "dead"
        if r.status_code != 200:
            last_err = f"HTTP {r.status_code}"
            log.warning("key health (grana): попытка %d/%d: %s",
                        attempt, attempts, last_err)
            if attempt < attempts:
                time.sleep(retry_delay)
            continue
        fields = {k: int(v) for k, v in
                  re.findall(r"(\w+)=(\d+)",
                             r.headers.get("subscription-userinfo", "") or "")}
        stub = _grana_config_is_stub(r.text)
        if stub:
            # Заглушка = ни одного реального vless-сервера = мёртв. Это
            # сигнал истечения thegranat (live: у истёкшего ключа ~450 Б
            # заглушка с 127.0.0.1). Заголовок userinfo, если он есть, —
            # вторичная метаданные; продукт — конфиг.
            log.info("key health (grana): конфиг — заглушка, ключ мёртв")
            return "dead"
        # Реальный конфиг = подписка работает. Заголовок (если есть) лишь
        # дополнительно проверяет expire/трафик; его отсутствие сразу
        # после регистрации живость не отменяет.
        if fields:
            expire = fields.get("expire")
            if expire is not None:
                dt = datetime.fromtimestamp(expire, timezone.utc)
                if dt <= datetime.now(timezone.utc):
                    log.info("key health (grana): подписка истекла %s", dt)
                    return "dead"
            download = fields.get("download", 0)
            total = fields.get("total", 0)
            if total and download >= total:
                log.info("key health (grana): трафик исчерпан (%s/%s байт)",
                         download, total)
                return "dead"
            log.info("key health (grana): активна (userinfo=%s)",
                     r.headers.get("subscription-userinfo"))
        else:
            log.info("key health (grana): активна (реальный конфиг, без "
                     "userinfo-заголовка)")
        return "alive"
    log.error("key health (grana): нет сигнала после %d попыток (%s)",
              attempts, last_err)
    return "unknown"


# --------------------------------------------------------------------- #
# VeilVPN (veilvpn.fans — зеркала get.nodecache.ru / link.veilvpn.fans:8443)
# --------------------------------------------------------------------- #
# У провайдера ДВА равноценных зеркала-хоста подписки (один и тот же token
# ключа, разные хосты) — решение пользователя 2027-01-02: использовать оба.
# Зеркала договорены по User-Agent: Clash UA -> профиль Clash/mihomo (YAML),
# обычный UA -> base64-список vless-ссылок (проверено live 2027-01-02).
# Заголовок subscription-userinfo НЕ содержит поля expire (только
# upload/download/total, причём total=0 — лимит 5 ГБ в заголовке не
# отдаётся), поэтому сигнал истечения берём из самого конфига: реальный
# профиль = alive, 404 = dead. Зеркала АГРЕССИВНО троттлят частые запросы
# (серия проб -> ConnectTimeout), поэтому сетевые ошибки/5xx -> "unknown"
# (решение принимает cooldown), а не "dead" — мёртвым вслепую ключ
# объявлять нельзя.

def _veilvpn_config_is_real(body: str) -> bool:
    """True, если тело ответа — реальный конфиг (Clash YAML с proxies или
    base64-список vless/vmess/trojan/ss-ссылок), а не пустая заглушка."""
    b = (body or "").strip()
    if not b:
        return False
    # профиль Clash/mihomo (Clash UA)
    if "proxies:" in b and ("vless" in b or "type:" in b):
        return True
    # base64-список ссылок (обычный UA)
    try:
        dec = base64.b64decode(
            b + "=" * (-len(b) % 4)).decode("utf-8", "replace")
        if any(p in dec for p in ("vless://", "vmess://", "trojan://", "ss://")):
            return True
    except Exception:
        pass
    return False


def _veilvpn_probe_once(sub_url: str):
    """Одна проба одного зеркала: "alive"/"dead" или None (неоднозначно)."""
    try:
        r = httpx.get(sub_url, headers=CLASH_HEADERS, timeout=20.0,
                      follow_redirects=True)
    except Exception as e:
        log.warning("key health (veilvpn): проба %s не удалась: %s",
                    sub_url[:50], e)
        return None
    if r.status_code == 404:
        log.info("key health (veilvpn): %s — 404, ключ не найден", sub_url[:50])
        return "dead"
    if r.status_code != 200:
        log.warning("key health (veilvpn): %s — HTTP %s",
                    sub_url[:50], r.status_code)
        return None
    if _veilvpn_config_is_real(r.text):
        log.info("key health (veilvpn): %s — реальный конфиг", sub_url[:50])
        return "alive"
    # 200, но конфига нет — неоднозначно (мог истечь или временная заглушка):
    # мёртвым вслепую не объявляем.
    log.warning("key health (veilvpn): %s — 200 без конфига", sub_url[:50])
    return None


def evaluate_veilvpn_key(sub_urls) -> str:
    """Вердикт здоровья подписки VeilVPN (список зеркал): alive/dead/unknown.

    «Использовать оба зеркала» (решение пользователя 2027-01-02): опрашиваем
    каждое по очереди. Хотя бы одно зеркало отдало реальный конфиг -> "alive"
    (клиенту есть рабочее зеркало); ни одного конфига, но хотя бы одно
    зеркало чётко сказало 404 -> "dead"; иначе -> "unknown" (зеркала
    троттлят — решение об обновлении принимает cooldown провайдера).
    """
    if isinstance(sub_urls, str):
        sub_urls = [sub_urls]
    verdicts = []
    for url in sub_urls:
        v = _veilvpn_probe_once(url)
        verdicts.append(v)
        if v == "alive":
            return "alive"  # рабочего зеркала достаточно
    if any(v == "dead" for v in verdicts):
        return "dead"
    log.warning("key health (veilvpn): нет однозначного сигнала от зеркал %s",
                verdicts)
    return "unknown"
