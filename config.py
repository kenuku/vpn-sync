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
            "email":       "input[type='email'], input[name='email'], input[placeholder*='mail']",
            "submit":      "button[type='submit'], button:has-text('Продолжить'), button:has-text('Получить код')",
            "code_input":  "input[type='text'], input[inputmode='numeric'], input[name*='code']",
            "code_submit": "button[type='submit'], button:has-text('Войти'), button:has-text('Подтвердить')",
        },
    },
    "chik_chirik": {
        "name": "Chik-Chirik VPN",
        "signup_url": "https://chik-chirikvpn.com/registration",
        "interval_days": 2,
        "selectors": {
            "email":       "input[type='email'], input[name='email'], input[name='login']",
            "submit":      "button[type='submit'], button:has-text('Получить код'), button:has-text('Продолжить')",
            "code_input":  "input[name='code'], input[inputmode='numeric'], input[type='tel'], input[type='text']",
            "code_submit": "button[type='submit'], button:has-text('Войти'), button:has-text('Подтвердить')",
        },
    },
}
