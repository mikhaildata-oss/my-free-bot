"""Фейковые реализации портов и транспорта — переиспользуются юнит- и BDD-тестами.

Никакой сети: AI отвечает мгновенно, репозиторий хранит строки в списке,
Telegram-сессия перехватывает исходящие методы вместо HTTP-запроса.
"""

from datetime import datetime, timezone
from typing import Any, Dict, List

from aiogram.client.session.base import BaseSession
from aiogram.methods import SendMessage, TelegramMethod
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
        self.last_history: list = []

    async def generate_response(self, user_message, history=None) -> str:
        self.calls += 1
        self.last_message = user_message
        self.last_history = list(history or [])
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

    async def save(
        self,
        user_id,
        username,
        message_text,
        ai_response=None,
        telegram_message_id=None,
    ):
        if self.fail:
            raise RuntimeError("db down")

        # идемпотентность как в Supabase: повторный update не создаёт дубль
        if telegram_message_id is not None:
            for row in self.rows:
                if (
                    row["sender_id"] == user_id
                    and row.get("telegram_message_id") == telegram_message_id
                ):
                    return row["id"]

        row = {
            "id": len(self.rows) + 1,
            "sender_id": user_id,
            "username": username,
            "telegram_message_id": telegram_message_id,
            "text": message_text,
            "ai_response": ai_response,
        }
        self.rows.append(row)
        return row["id"]

    async def get_recent(self, user_id: int, limit: int = 5):
        rows = [row for row in self.rows if row["sender_id"] == user_id][-limit:]
        history = []
        for row in rows:
            if row.get("text"):
                history.append({"role": "user", "content": row["text"]})
            if row.get("ai_response"):
                history.append({"role": "assistant", "content": row["ai_response"]})
        return history

    async def get_total_count(self) -> int:
        return len(self.rows)

    async def get_user_message_count(self, user_id: int) -> int:
        return sum(1 for row in self.rows if row["sender_id"] == user_id)

    async def delete_user_messages(self, user_id: int) -> int:
        if self.fail:
            raise RuntimeError("db down")
        before = len(self.rows)
        self.rows = [row for row in self.rows if row["sender_id"] != user_id]
        return before - len(self.rows)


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
        """Тексты только тех сообщений, которые увидит пользователь.

        AnswerCallbackQuery тоже имеет поле text (всплывающая подсказка),
        поэтому фильтруем по типу SendMessage.
        """
        return [
            request.text
            for request in self.requests
            if isinstance(request, SendMessage) and request.text is not None
        ]

    def reset(self) -> None:
        self.requests.clear()
