"""Composition root: единственное место, где выбираются конкретные реализации.

Слои выше (application, adapters) видят только порты из domain/ports.py.
"""

from typing import Optional

from loguru import logger

from core.config import AIProvider, settings
from domain.ports import IAIAdapter, IMessageRepository
from infrastructure.ai.groq_adapter import GroqAdapter
from infrastructure.ai.ollama_adapter import OllamaAdapter
from infrastructure.ai.resilient_adapter import FallbackAIAdapter
from infrastructure.cache import QuestionCache
from infrastructure.db.supabase_repo import SupabaseMessageRepository

OLLAMA_DEFAULT_HOST = "http://localhost:11434"


def _build_groq() -> Optional[IAIAdapter]:
    try:
        return GroqAdapter()
    except Exception as exc:
        logger.warning(f"Groq недоступен при старте: {exc}")
        return None


def _build_ollama() -> Optional[IAIAdapter]:
    try:
        return OllamaAdapter(host=settings.ollama_host or OLLAMA_DEFAULT_HOST)
    except Exception as exc:
        logger.warning(f"Ollama недоступен при старте: {exc}")
        return None


def init_ai_adapter() -> Optional[IAIAdapter]:
    """Собирает цепочку «основной провайдер → резервный провайдер → вежливый отказ».

    Резервный провайдер подключается только если он реально сконфигурирован:
    локальная Ollama на хостинге недоступна, поэтому там цепочка короткая.
    """
    if settings.ai_provider is AIProvider.OLLAMA:
        primary = _build_ollama()
        secondary = _build_groq() if settings.enable_ai_fallback else None
    else:
        primary = _build_groq()
        secondary = (
            _build_ollama()
            if settings.enable_ai_fallback and settings.ollama_configured
            else None
        )

    if primary is None and secondary is None:
        logger.error("Ни один AI-провайдер не сконфигурирован — /webhook будет отвечать 503")
        return None

    if primary is None:
        primary, secondary = secondary, None

    adapter: IAIAdapter = FallbackAIAdapter(primary, secondary)
    logger.success(f"AI готов: {adapter.get_model_name()}")
    return adapter


def init_message_repo() -> Optional[IMessageRepository]:
    repo = SupabaseMessageRepository()
    if repo.client is None:  # без ключей работаем без истории, но не падаем
        return None
    logger.success("Хранилище Supabase готово")
    return repo


def init_question_cache() -> QuestionCache | None:
    """Кэш повторяющихся вопросов: экономит квоту, не требует внешних сервисов."""
    if not settings.question_cache_enabled:
        return None
    cache = QuestionCache()
    logger.success(
        f"Кэш вопросов включён (ttl={settings.question_cache_ttl}с, "
        f"max={settings.question_cache_max_items})"
    )
    return cache
