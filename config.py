import os
from dotenv import load_dotenv

load_dotenv()

TEMP_MAIL_BACKEND = os.getenv("TEMP_MAIL_BACKEND", "mailtm")
KEYS_DIR = "keys"
SUBSCRIPTION_FILE = "subscription.txt"

PROVIDERS = {
    "nexel": {
        "name": "NexelVPN",
        "signup_url": "https://nexelvpn.ru/auth",
        "interval_days": 4,
        "selectors": {
            "email":      "input[type='email'], input[name*='mail'], input[placeholder*='mail'], input[placeholder*='Почт']",
            "submit":     "button[type='submit'], button:has-text('Продолжить'), button:has-text('Получить код'), button:has-text('Далее')",
            "code_input": "input[autocomplete='one-time-code'], input[inputmode='numeric'], input[name*='code'], input[placeholder*='код'], input[maxlength='6'], input[maxlength='4'], input[type='tel'], input[type='number']",
            "code_submit":"button[type='submit'], button:has-text('Войти'), button:has-text('Подтвердить'), button:has-text('Продолжить')",
        },
    },
    "chik_chirik": {
        "name": "Chik-Chirik VPN",
        "signup_url": "https://chik-chirikvpn.com/registration",
        "interval_days": 2,
        "selectors": {
            "email":      "input[type='email'], input[name*='mail'], input[placeholder*='mail'], input[placeholder*='Почт']",
            "submit":     "button[type='submit'], button:has-text('Получить код'), button:has-text('Продолжить'), button:has-text('Далее')",
            "code_input": "input[autocomplete='one-time-code'], input[inputmode='numeric'], input[name*='code'], input[placeholder*='код'], input[maxlength='6'], input[maxlength='4'], input[type='tel'], input[type='number']",
            "code_submit":"button[type='submit'], button:has-text('Войти'), button:has-text('Подтвердить'), button:has-text('Продолжить')",
        },
    },
}
