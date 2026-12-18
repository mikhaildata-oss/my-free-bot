"""Порты (интерфейсы) домена — «гексагональная» граница приложения.

Единственный контракт, который знают use cases. Реализации живут
в infrastructure/ (Supabase, Groq, Ollama) и подставляются в bootstrap.py.
"""

from abc import ABC, abstractmethod
from typing import Dict, List, Optional

from domain.entities import Message


class IAIAdapter(ABC):
    """Порт AI-провайдера. Реализации: GroqAdapter, OllamaAdapter, FallbackAIAdapter."""

    @abstractmethod
    async def generate_response(
        self,
        user_message: Message,
        history: Optional[List[Dict[str, str]]] = None,
    ) -> str:
        """Возвращает текст ответа. Бросает AIUnavailableError при сбое."""

    @abstractmethod
    def get_model_name(self) -> str:
        """Название модели — для логов, /health и мониторинга."""


class IMessageRepository(ABC):
    """Порт хранилища. Реализация: SupabaseMessageRepository."""

    @abstractmethod
    async def save(
        self,
        user_id: int,
        username: str,
        message_text: str,
        ai_response: Optional[str] = None,
    ) -> Optional[int]:
        """Сохраняет пару «сообщение + ответ AI». Возвращает id записи или None."""

    @abstractmethod
    async def get_total_count(self) -> int:
        """Сколько всего сообщений в базе."""

    @abstractmethod
    async def get_user_message_count(self, user_id: int) -> int:
        """Сколько сообщений у конкретного пользователя."""
