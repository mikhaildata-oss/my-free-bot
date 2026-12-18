from enum import Enum
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class AIProvider(str, Enum):
    """Доступные AI-провайдеры. Оба варианта бесплатны (см. docs/FREE-TIER.md)."""

    GROQ = "groq"      # облачный, бесплатный тариф Groq
    OLLAMA = "ollama"  # локальный, полностью бесплатный


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- AI ---
    ai_provider: AIProvider = AIProvider.GROQ
    enable_ai_fallback: bool = True      # при сбое основного провайдера пробуем резервный
    groq_api_key: str = ""
    # ВАЖНО: с 16.08.2026 Groq снял llama-3.1-8b-instant с бесплатного тарифа.
    # Актуальные бесплатные модели: openai/gpt-oss-20b, openai/gpt-oss-120b, qwen/...
    groq_model: str = "openai/gpt-oss-20b"
    # Пусто = Ollama не используется как резерв (на хостинге локальной модели нет).
    # Для локального запуска укажи OLLAMA_HOST=http://localhost:11434
    ollama_host: str = ""
    ollama_model: str = "llama3.1:8b"
    ai_timeout_seconds: float = 20.0
    ai_max_tokens: int = 500
    ai_temperature: float = 0.7
    ai_history_depth: int = 5          # сколько прошлых шагов диалога подставлять в промпт

    # Кэш повторяющихся вопросов — экономия квоты (см. infrastructure/cache.py)
    question_cache_enabled: bool = True
    question_cache_ttl: int = 3600      # секунды жизни записи
    question_cache_max_items: int = 200

    # --- Supabase ---
    supabase_url: str = ""
    supabase_key: str = ""
    supabase_table: str = "messages"
    supabase_users_table: str = "users"
    bot_id: int = -1                     # «отправитель-бот» в таблице messages (receiver_id)

    # --- Telegram ---
    bot_token: str = ""
    telegram_webhook_secret: str = ""    # X-Telegram-Bot-Api-Secret-Token
    telegram_message_limit: int = 4000   # Telegram режет сообщения > 4096 символов

    # --- Защита бесплатного тарифа от перегрузки ---
    rate_limit_per_minute: int = 6      # на одного пользователя
    rate_limit_per_day: int = 20        # на одного пользователя

    # Общий бюджет на весь бот: квота Groq считается НА ОРГАНИЗАЦИЮ, а не на юзера.
    # Держим запас, чтобы 429 не прилетал посреди диалога.
    global_minute_request_budget: int = 8
    global_daily_request_budget: int = 80

    @property
    def supabase_configured(self) -> bool:
        return bool(self.supabase_url and self.supabase_key)

    @property
    def groq_configured(self) -> bool:
        return bool(self.groq_api_key)

    @property
    def ollama_configured(self) -> bool:
        return bool(self.ollama_host)


settings = Settings()
