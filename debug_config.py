"""Диагностика окружения без утечки секретов.

Запуск: python -m debug_config
Ключи никогда не печатаются целиком — только признак «задан/не задан».
"""

from core.config import settings


def _masked(value: str) -> str:
    if not value:
        return "НЕ ЗАДАН"
    return f"задан (…{value[-4:]})"


def main() -> None:
    print(f"AI_PROVIDER            : {settings.ai_provider.value}")
    print(f"GROQ_API_KEY           : {_masked(settings.groq_api_key)}")
    print(f"GROQ_MODEL             : {settings.groq_model}")
    print(f"OLLAMA_HOST            : {settings.ollama_host or 'НЕ ЗАДАН'}")
    print(f"SUPABASE_URL           : {settings.supabase_url or 'НЕ ЗАДАН'}")
    print(f"SUPABASE_KEY           : {_masked(settings.supabase_key)}")
    print(f"SUPABASE_TABLE         : {settings.supabase_table}")
    print(f"BOT_TOKEN              : {_masked(settings.bot_token)}")
    print(f"TELEGRAM_WEBHOOK_SECRET: {_masked(settings.telegram_webhook_secret)}")
    print(f"RATE_LIMIT_PER_MINUTE  : {settings.rate_limit_per_minute}")
    print(f"RATE_LIMIT_PER_DAY     : {settings.rate_limit_per_day}")


if __name__ == "__main__":
    main()
