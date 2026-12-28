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
            "email":       "input[data-email], input[type='email']",
            "submit":      "button[data-send], button[type='submit']",
            "code_input":  "input[data-code], input[inputmode='numeric'], input[name='code']",
            "code_submit": None,
        },
    },
    "chik_chirik": {
        "name": "Chik-Chirik VPN",
        "signup_url": "https://chik-chirikvpn.com/registration",
        "interval_days": 2,
        "selectors": {
            "email":       "input[type='email'], input[name='email']",
            "submit":      "button[type='submit']",
            "code_input":  "input[name='code'], input[inputmode='numeric'], input[type='tel']",
            "code_submit": "button[type='submit']",
        },
    },
}
