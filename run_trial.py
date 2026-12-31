import os
import base64
import glob
import logging
import subprocess
from datetime import datetime, timezone
from config import PROVIDERS, TEMP_MAIL_BACKEND, KEYS_DIR, SUBSCRIPTION_FILE
from key_health import evaluate_key_state, fetch_panel_state
from temp_mail import get_mail_client
from vpn_provider import VPNProvider

log = logging.getLogger(__name__)


def is_valid_key(val: str) -> bool:
    val = (val or "").strip()
    if not val or len(val) < 15:
        return False
    low = val.lower()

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


def last_commit_date(path: str):
    if not os.path.exists(path):
        return None
    result = subprocess.run(
        ["git", "log", "-1", "--format=%ct", "--", path],
        capture_output=True, text=True
    )
    ts = result.stdout.strip()
    if not ts:
        return None
    return datetime.fromtimestamp(int(ts), tz=timezone.utc)


def needs_refresh(name: str, interval_days: int) -> bool:
    path = f"{KEYS_DIR}/{name}.txt"
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            existing = f.read().strip()
        if not is_valid_key(existing):
            log.info("%s: файл есть, но ключ некорректный — обновляем", name)
            return True

    last = last_commit_date(path)
    if last is None:
        log.info("%s: файла нет, обновляем", name)
        return True
    days = (datetime.now(timezone.utc) - last).days
    log.info("%s: обновлён %s (%d дн. назад, интервал %d)",
             name, last.date(), days, interval_days)
    return days >= interval_days


def refresh_provider(name: str, cfg: dict) -> bool:
    log.info("→ Обновляем %s", cfg["name"])
    mail = get_mail_client(TEMP_MAIL_BACKEND)
    vpn = VPNProvider(cfg, headless=True)
    try:
        email = mail.create()
        log.info("  Temp email: %s", email)
        vpn.register(email)
        code = mail.wait_code(timeout=180)
        log.info("  Код: %s", code)
        vpn.confirm(code)
        sub_url = vpn.get_subscription()
        log.info("  Ключ: %s", sub_url)

        os.makedirs(KEYS_DIR, exist_ok=True)
        with open(f"{KEYS_DIR}/{name}.txt", "w", encoding="utf-8") as f:
            f.write(sub_url + "\n")
        return True
    except Exception as e:
        log.exception("  Ошибка: %s", e)
        return False
    finally:
        vpn.close()
        mail.close()


def merge_subscriptions():
    keys = []
    for path in sorted(glob.glob(f"{KEYS_DIR}/*.txt")):
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if is_valid_key(line):
                    keys.append(line)
                elif line:
                    log.warning("Пропущен некорректный ключ из %s: %s", path, line[:60])

    if not keys:
        log.warning("Нет валидных ключей для объединения")
        return False

    content = "\n".join(keys)
    encoded = base64.b64encode(content.encode()).decode()

    with open(SUBSCRIPTION_FILE, "w", encoding="utf-8") as f:
        f.write(encoded + "\n")
    log.info("Объединено ключей: %d → %s", len(keys), SUBSCRIPTION_FILE)
    return True


def current_key_url(name: str):
    path = f"{KEYS_DIR}/{name}.txt"
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return f.read().strip() or None


def key_verdict(name: str) -> str:
    """Живой ли текущий ключ провайдера: alive / dead / missing / unknown."""
    url = current_key_url(name)
    if url is None:
        return "missing"
    if not is_valid_key(url):
        log.info("%s: ключ неверного формата — обновляем", name)
        return "dead"
    return evaluate_key_state(fetch_panel_state(url))


def main():
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")

    refreshed_any = False
    for name, cfg in PROVIDERS.items():
        verdict = key_verdict(name)
        if verdict == "alive":
            log.info("%s: подписка активна — пропускаем", name)
            continue
        if verdict == "unknown":
            # Страница статуса недоступна — страхуемся старой датной rule'ой,
            # чтобы не плодить триалы вслепую при сбое проверки
            if not needs_refresh(name, cfg["interval_days"]):
                log.info("%s: статус неизвестен, но ключ обновлялся недавно — пропускаем", name)
                continue
            log.info("%s: статус неизвестен и интервал вышел — обновляем", name)
        # missing / dead / unknown+интервал → новый временный email и новый триал
        if refresh_provider(name, cfg):
            refreshed_any = True

    if refreshed_any or not os.path.exists(SUBSCRIPTION_FILE):
        merge_subscriptions()
    else:
        log.info("Обновлять нечего — подписка актуальна")


if __name__ == "__main__":
    main()
