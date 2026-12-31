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
