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
