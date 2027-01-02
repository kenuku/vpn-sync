"""Оркестратор триал-ботов: для каждого провайдера из config.PROVIDERS —

  1. health-вердикт текущего ключа (alive / dead / missing / unknown),
  2. при необходимости — новый временный email и новый триал через драйвер
     провайдера ("browser" = Playwright, "api" = чистый HTTP,
     "parom" = чистый HTTP без email, "nexel" = чистый HTTP email+код,
     "apes" = чистый HTTP email+пароль+код+proof-of-work,
     "grana" = чистый HTTP, короткий 3-часовой триал без чтения почты,
     "veilvpn" = чистый HTTP, гостевой триал без email — ОБА зеркала
     подписки попадают в общую подписку),
  3. объединение валидных ключей в subscriptions/<provider>.txt (per-provider,
     base64) и общий subscription.txt (base64-морг из всех ключей).

Запуск:  python run_trial.py [имя_провайдера ...]
Без аргументов обрабатываются все включённые провайдеры.
"""
import os
import sys
import base64
import glob
import json
import logging
from datetime import datetime, timezone

from config import (PROVIDERS, TEMP_MAIL_BACKEND, KEYS_DIR,
                    SUBSCRIPTIONS_DIR, SUBSCRIPTION_FILE)
from key_health import (check_url_reachable, evaluate_key_state,
                        evaluate_grana_key, evaluate_parom_key,
                        evaluate_veilvpn_key, fetch_panel_state)
from temp_mail import get_mail_client, required_env
from vpn_provider import BrowserDriver
from gayka_provider import GaykaProvider
from parom_provider import ParomProvider
from nexel_provider import NexelProvider
from apes_provider import ApesProvider
from grana_provider import GranaProvider
from veilvpn_provider import VeilvpnProvider

log = logging.getLogger(__name__)

DRIVERS = {
    "browser": BrowserDriver,
    "api": GaykaProvider,
    "parom": ParomProvider,
    "nexel": NexelProvider,
    "apes": ApesProvider,
    "grana": GranaProvider,
    "veilvpn": VeilvpnProvider,
}


def is_valid_key(val: str, cfg=None) -> bool:
    val = (val or "").strip()
    if not val or len(val) < 15:
        return False
    low = val.lower()

    # Хосты подписок, которые точно валидны для этого провайдера
    for host in (cfg or {}).get("valid_hosts") or []:
        if host.lower() in low:
            return True

    # Наши рабочие ссылки подписки Chik-Chirik
    if "sub.chik-chirikvpn.com" in low:
        return True

    if any(x in low for x in ("chatwood", "widget?website_token")):
        return False

    if any(val.startswith(p) for p in ("vless://", "vmess://", "trojan://", "ss://", "hy2://", "tuic://")):
        return True

    if ("/sub" in low or "subscription" in low or "clash" in low) and low.startswith("http"):
        return True
    return False


def mail_backend_for(cfg: dict):
    """Почтовый backend провайдера; явный mail_backend: None означает,
    что провайдеру почта вообще не нужна (Parom)."""
    if "mail_backend" in cfg:
        return cfg["mail_backend"]
    return TEMP_MAIL_BACKEND


def provider_skip_reason(name: str, cfg: dict):
    """Причина, по которой провайдера нужно пропустить, или None."""
    if not cfg.get("enabled", True):
        return "выключен в config.PROVIDERS"
    backend = mail_backend_for(cfg)
    if backend is not None:
        env = required_env(backend)
        if env and not os.getenv(env, "").strip():
            return f"нет {env} (нужен для backend {backend})"
    driver = cfg.get("driver")
    if driver not in DRIVERS:
        return f"неизвестный driver: {driver}"
    return None


# --------------------------------------------------------------------- #
# ключи и мета-данные провайдеров
# --------------------------------------------------------------------- #
def current_key_url(name: str):
    path = f"{KEYS_DIR}/{name}.txt"
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return f.read().strip() or None


def current_key_urls(name: str):
    """Все ссылки-подписки провайдера. keys/<name>.txt может быть
    multiline (veilvpn держит два зеркала — по ссылке в строке).
    Пустой список — ключа нет."""
    path = f"{KEYS_DIR}/{name}.txt"
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [line.strip() for line in f if line.strip()]


def _meta_path(name: str) -> str:
    return f"{KEYS_DIR}/{name}.meta.json"


def cooldown_active(name: str, cfg: dict) -> bool:
    """True, если до последнего обновления ещё не прошёл cooldown провайдера.

    Применяется только к вердикту "unknown" (нет надёжного health-сигнала),
    чтобы не заводить новый аккаунт каждый час зря. 0 / отсутствие поля —
    старое поведение: обновлять при каждом unknown.
    """
    hours = cfg.get("refresh_cooldown_hours", 0) or 0
    if hours <= 0:
        return False
    path = _meta_path(name)
    if not os.path.exists(path):
        return False
    try:
        with open(path, encoding="utf-8") as f:
            last = datetime.fromisoformat(json.load(f)["last_refresh_utc"])
    except Exception:
        return False
    elapsed_h = (datetime.now(timezone.utc) - last).total_seconds() / 3600
    return elapsed_h < hours


def touch_refresh(name: str):
    os.makedirs(KEYS_DIR, exist_ok=True)
    with open(_meta_path(name), "w", encoding="utf-8") as f:
        json.dump({"last_refresh_utc": datetime.now(timezone.utc).isoformat()}, f)


# --------------------------------------------------------------------- #
# обновление триала
# --------------------------------------------------------------------- #
def refresh_provider(name: str, cfg: dict) -> bool:
    log.info("→ Обновляем %s", cfg["name"])
    driver_cls = DRIVERS[cfg["driver"]]
    backend = mail_backend_for(cfg)
    driver = driver_cls(cfg)
    mail = None
    try:
        if backend is None:
            # Провайдер без почты (Parom, Grana): register() сам создаёт
            # аккаунт и активирует триал — временная почта не нужна.
            # None безопасен: ветка достижима только при mail_backend=None
            # (parom — register(email=None); grana — register(None), драйвер
            # сам генерирует случайный gmail-адрес).
            driver.register(None)  # type: ignore
        else:
            mail = get_mail_client(backend)
            email = mail.create()
            log.info("  Temp email: %s", email)
            driver.register(email)
            msg = mail.wait_message(
                timeout=cfg.get("mail_timeout", 180),
                predicate=driver.message_predicate,
            )
            driver.confirm_from_message(msg)
        sub_url = driver.finish()
        log.info("  Ключ: %s", sub_url)

        os.makedirs(KEYS_DIR, exist_ok=True)
        with open(f"{KEYS_DIR}/{name}.txt", "w", encoding="utf-8") as f:
            f.write(sub_url + "\n")
        touch_refresh(name)
        return True
    except Exception as e:
        log.exception("  Ошибка: %s", e)
        return False
    finally:
        try:
            driver.close()
        except Exception:
            pass
        if mail is not None:
            mail.close()


def key_verdict(name: str, cfg: dict) -> str:
    """Живой ли текущий ключ провайдера: alive / dead / missing / unknown."""
    urls = current_key_urls(name)
    if not urls:
        return "missing"
    driver = cfg.get("driver")
    if driver == "veilvpn":
        # Оба зеркала сразу (решение пользователя 2027-01-02): здоровье
        # опрашивает их по очереди; ключ жив, хотя бы одно зеркало отдаёт
        # реальный конфиг.
        valid = [u for u in urls if is_valid_key(u, cfg)]
        if not valid:
            log.info("%s: ключ неверного формата — обновляем", name)
            return "dead"
        return evaluate_veilvpn_key(valid)
    url = urls[0]
    if not is_valid_key(url, cfg):
        log.info("%s: ключ неверного формата — обновляем", name)
        return "dead"
    if driver in ("browser", "nexel", "apes"):
        # Страница статуса панели с data-panel (Chik-Chirik, Nexel, 3Apes
        # и совместимые с ними панели)
        return evaluate_key_state(fetch_panel_state(url))
    if cfg.get("driver") == "parom":
        # Публичные сигналы самой ссылки-подписки sub.parom.cc
        # (404 «Подписка не найдена» = dead; 200 + expire-заголовок = alive)
        return evaluate_parom_key(url)
    if cfg.get("driver") == "grana":
        # У thegranat.com нет data-panel (браузерному UA — 404 «not
        # found»); сигнал — сам sing-box конфиг по Clash UA: реальные
        # серверы = alive, заглушка = dead; заголовок subscription-userinfo
        # (если есть) дополнительно проверяет expire/трафик (проверено
        # live 2027-01-02, в т.ч. короткий 3-часовой триал)
        return evaluate_grana_key(url)
    # Прочие драйверы: публичного статус-пейджа нет — только слабая
    # проверка доступности URL
    return check_url_reachable(url)


# --------------------------------------------------------------------- #
# сборка подписок
# --------------------------------------------------------------------- #
def merge_subscriptions():
    known = set(PROVIDERS)
    for path in sorted(glob.glob(f"{KEYS_DIR}/*.txt")):
        pname = os.path.basename(path)[:-4]
        if pname not in known:
            log.warning("Ключ %s: провайдер не найден в config.PROVIDERS — пропускаем",
                        path)

    os.makedirs(SUBSCRIPTIONS_DIR, exist_ok=True)
    all_keys = []
    for name in PROVIDERS:
        urls = current_key_urls(name)
        if not urls:
            continue
        valid_urls = [u for u in urls if is_valid_key(u, PROVIDERS[name])]
        if not valid_urls:
            log.warning("Пропущен некорректный ключ провайдера %s: %s",
                        name, urls[0][:60])
            continue
        # per-provider файл: base64 списка ссылок (одна ссылка — как и
        # раньше; veilvpn держит два зеркала — обе попадают и сюда, и в
        # общую subscription.txt).
        encoded = base64.b64encode("\n".join(valid_urls).encode()).decode()
        with open(f"{SUBSCRIPTIONS_DIR}/{name}.txt", "w", encoding="utf-8") as f:
            f.write(encoded + "\n")
        all_keys.extend(valid_urls)

    if not all_keys:
        log.warning("Нет валидных ключей для объединения")
        return False

    content = "\n".join(all_keys)
    encoded = base64.b64encode(content.encode()).decode()
    with open(SUBSCRIPTION_FILE, "w", encoding="utf-8") as f:
        f.write(encoded + "\n")
    log.info("Объединено ключей: %d → %s (+ per-provider в %s/)",
             len(all_keys), SUBSCRIPTION_FILE, SUBSCRIPTIONS_DIR)
    return True


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")

    unknown = [n for n in argv if n not in PROVIDERS]
    if unknown:
        log.error("Неизвестные провайдеры: %s. Доступны: %s",
                  ", ".join(unknown), ", ".join(PROVIDERS))
        sys.exit(2)
    selected = argv or list(PROVIDERS)

    refreshed_any = False
    for name in selected:
        cfg = PROVIDERS[name]
        reason = provider_skip_reason(name, cfg)
        if reason:
            log.warning("%s: пропущен — %s", name, reason)
            continue

        verdict = key_verdict(name, cfg)
        if verdict == "alive":
            log.info("%s: подписка активна — пропускаем", name)
            continue
        if verdict == "unknown" and cooldown_active(name, cfg):
            log.info("%s: статус неизвестен, но cooldown ещё не прошёл — пропускаем",
                     name)
            continue
        # missing / dead / unknown → новый временный email и новый триал
        log.info("%s: статус=%s — обновляем", name, verdict)
        if refresh_provider(name, cfg):
            refreshed_any = True

    need_merge = refreshed_any or not os.path.exists(SUBSCRIPTION_FILE)
    if not need_merge:
        # per-provider файлы могли не создаться (например, первый запуск
        # после появления subscriptions/) — пересобираем, если чего-то не хватает
        for name in PROVIDERS:
            if current_key_url(name) and not os.path.exists(
                    f"{SUBSCRIPTIONS_DIR}/{name}.txt"):
                need_merge = True
                break

    if need_merge:
        merge_subscriptions()
    else:
        log.info("Обновлять нечего — подписка актуальна")


if __name__ == "__main__":
    main()