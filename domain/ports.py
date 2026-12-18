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
        telegram_message_id: Optional[int] = None,
    ) -> Optional[int]:
        """Сохраняет пару «сообщение + ответ AI». Возвращает id записи или None.

        Повторная запись с тем же (user_id, telegram_message_id) не создаёт дубль —
        это защита от повторной доставки update на уровне БД.
        """

    @abstractmethod
    async def get_recent(self, user_id: int, limit: int = 5) -> List[Dict[str, str]]:
        """Последние шаги диалога в формате messages для промпта (role/content)."""

    @abstractmethod
    async def get_total_count(self) -> int:
        """Сколько всего сообщений в базе."""

    @abstractmethod
    async def get_user_message_count(self, user_id: int) -> int:
        """Сколько сообщений у конкретного пользователя."""

    @abstractmethod
    async def delete_user_messages(self, user_id: int) -> int:
        """Удаляет историю пользователя. Возвращает число удалённых записей."""


class IQuestionCache(ABC):
    """Порт кэша повторяющихся вопросов. Реализация: infrastructure/cache.py."""

    @abstractmethod
    def get(self, question: str) -> Optional[str]:
        """Возвращает закэшированный ответ или None."""

    @abstractmethod
    def set(self, question: str, answer: str) -> None:
        """Запоминает ответ на вопрос."""
