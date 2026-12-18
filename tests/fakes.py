"""Фейковые реализации портов и транспорта — переиспользуются юнит- и BDD-тестами.

Никакой сети: AI отвечает мгновенно, репозиторий хранит строки в списке,
Telegram-сессия перехватывает исходящие методы вместо HTTP-запроса.
"""

from datetime import datetime, timezone
from typing import Any, Dict, List

from aiogram.client.session.base import BaseSession
from aiogram.methods import TelegramMethod
from aiogram.types import Chat
from aiogram.types import Message as TgMessage

from domain.entities import Message
from domain.errors import AIUnavailableError
from domain.ports import IAIAdapter, IMessageRepository


class FakeAI(IAIAdapter):
    """AI, который отвечает заданным текстом или падает по команде."""

    def __init__(self, reply: str = "тестовый ответ", fail: bool = False, model: str = "fake-ai"):
        self.reply = reply
        self.fail = fail
        self.model = model
        self.calls = 0
        self.last_message: Message | None = None

    async def generate_response(self, user_message, history=None) -> str:
        self.calls += 1
        self.last_message = user_message
        if self.fail:
            raise AIUnavailableError("квота исчерпана")
        return self.reply

    def get_model_name(self) -> str:
        return self.model


class FakeRepo(IMessageRepository):
    """Хранилище в памяти, повторяющее контракт Supabase-репозитория."""

    def __init__(self, fail: bool = False):
        self.rows: List[Dict[str, Any]] = []
        self.fail = fail

    async def save(self, user_id, username, message_text, ai_response=None):
        if self.fail:
            raise RuntimeError("db down")
        self.rows.append(
            {
                "sender_id": user_id,
                "username": username,
                "text": message_text,
                "ai_response": ai_response,
            }
        )
        return len(self.rows)

    async def get_total_count(self) -> int:
        return len(self.rows)

    async def get_user_message_count(self, user_id: int) -> int:
        return sum(1 for row in self.rows if row["sender_id"] == user_id)


class FakeSession(BaseSession):
    """Подмена HTTP-сессии aiogram: исходящие методы складываются в список.

    Позволяет проверять, *что именно* бот отправил (текст, parse_mode, число
    сообщений), не обращаясь к api.telegram.org.
    """

    def __init__(self) -> None:
        super().__init__()
        self.requests: List[TelegramMethod] = []

    async def close(self) -> None:
        return None

    async def make_request(
        self,
        bot,
        method: TelegramMethod,
        timeout: float | None = None,
    ) -> Any:
        self.requests.append(method)
        returning = getattr(method, "__returning__", None)
        if returning is TgMessage:
            return TgMessage(
                message_id=len(self.requests),
                date=datetime.now(timezone.utc),
                chat=Chat(id=getattr(method, "chat_id", 1), type="private"),
                text=getattr(method, "text", None),
            )
        return True

    async def stream_content(self, *args, **kwargs):
        yield b""

    # --- удобные хелперы для ассертов ---

    def sent_texts(self) -> List[str]:
        return [
            request.text
            for request in self.requests
            if getattr(request, "text", None) is not None
        ]

    def reset(self) -> None:
        self.requests.clear()
