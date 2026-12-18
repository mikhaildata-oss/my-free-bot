"""Регистрация/снятие вебхука Telegram — шаг деплоя, который легко забыть.

Примеры:
    python -m scripts.set_webhook https://my-free-bot.onrender.com
    python -m scripts.set_webhook https://<id>.trycloudflare.com   # локально через cloudflared
    python -m scripts.set_webhook --delete
    python -m scripts.set_webhook --info
"""

import sys

import httpx

from core.config import settings

API = "https://api.telegram.org/bot{token}/{method}"


def _require_token() -> str:
    if not settings.bot_token:
        sys.exit("BOT_TOKEN не задан — добавь его в .env")
    return settings.bot_token


def main() -> None:
    token = _require_token()
    args = [arg for arg in sys.argv[1:]]

    with httpx.Client(timeout=20.0) as client:
        if "--info" in args:
            response = client.get(API.format(token=token, method="getWebhookInfo"))
            print(response.json())
            return

        if "--delete" in args:
            response = client.post(API.format(token=token, method="deleteWebhook"))
            print(response.json())
            return

        if not args:
            sys.exit("Укажи публичный https-адрес приложения, например https://my-free-bot.onrender.com")

        base_url = args[0].rstrip("/")
        payload = {
            "url": f"{base_url}/webhook",
            "allowed_updates": ["message", "callback_query"],
            "drop_pending_updates": True,
        }
        if settings.telegram_webhook_secret:
            payload["secret_token"] = settings.telegram_webhook_secret

        response = client.post(
            API.format(token=token, method="setWebhook"), json=payload
        )
        print(response.json())


if __name__ == "__main__":
    main()
