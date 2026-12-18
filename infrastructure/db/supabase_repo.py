from datetime import datetime, timezone
from typing import Dict, List, Optional

from loguru import logger
from supabase import Client, create_client

from core.config import settings
from domain.errors import StorageError
from domain.ports import IMessageRepository


class SupabaseMessageRepository(IMessageRepository):
    """Хранилище на Supabase (Postgres + PostgREST), бесплатный тариф.

    Физическая модель (см. docs/DATA-MODEL.md):
      users    : user_id bigint PK, username text, created_at timestamptz
      messages : id bigint PK, sender_id bigint, receiver_id bigint,
                 telegram_message_id bigint, text text, ai_response text,
                 created_at timestamptz, ai_generated_at timestamptz,
                 unique (sender_id, telegram_message_id)
    """

    def __init__(self) -> None:
        self.client: Optional[Client] = None
        self.messages_table = settings.supabase_table
        self.users_table = settings.supabase_users_table
        self.bot_id = settings.bot_id

        if settings.supabase_configured:
            self.client = create_client(settings.supabase_url, settings.supabase_key)
            logger.info("SupabaseMessageRepository готов")
        else:
            logger.warning("Supabase не сконфигурирован — бот работает без истории")

    async def save(
        self,
        user_id: int,
        username: str,
        message_text: str,
        ai_response: Optional[str] = None,
        telegram_message_id: Optional[int] = None,
    ) -> Optional[int]:
        if self.client is None:
            return None

        now = datetime.now(timezone.utc).isoformat()

        try:
            # 1. Пользователя заводим/обновляем один раз (upsert по user_id).
            self.client.table(self.users_table).upsert(
                {"user_id": user_id, "username": username, "created_at": now},
                on_conflict="user_id",
            ).execute()

            # 2. Идемпотентная вставка: повторный update не создаёт дубль.
            result = (
                self.client.table(self.messages_table)
                .upsert(
                    {
                        "sender_id": user_id,
                        "receiver_id": self.bot_id,
                        "telegram_message_id": telegram_message_id,
                        "text": message_text,
                        "ai_response": ai_response,
                        "created_at": now,
                        "ai_generated_at": now if ai_response else None,
                    },
                    on_conflict="sender_id,telegram_message_id",
                    ignore_duplicates=True,
                )
                .execute()
            )
        except Exception as exc:
            logger.error(f"Supabase insert error: {type(exc).__name__}: {exc}")
            raise StorageError(str(exc)) from exc

        rows = result.data or []
        message_id = rows[0].get("id") if rows else None
        logger.info(f"Сохранено сообщение id={message_id} от user_id={user_id}")
        return message_id

    async def get_recent(self, user_id: int, limit: int = 5) -> List[Dict[str, str]]:
        """Последние шаги диалога: каждая строка превращается в пару вопрос/ответ."""
        if self.client is None:
            return []
        try:
            result = (
                self.client.table(self.messages_table)
                .select("text,ai_response,created_at")
                .eq("sender_id", user_id)
                .order("created_at", desc=True)
                .limit(limit)
                .execute()
            )
        except Exception as exc:
            logger.error(f"Supabase history error: {type(exc).__name__}: {exc}")
            return []

        history: List[Dict[str, str]] = []
        for row in reversed(result.data or []):  # от старых к новым
            if row.get("text"):
                history.append({"role": "user", "content": row["text"]})
            if row.get("ai_response"):
                history.append({"role": "assistant", "content": row["ai_response"]})
        return history

    async def get_total_count(self) -> int:
        if self.client is None:
            return 0
        try:
            result = (
                self.client.table(self.messages_table)
                .select("id", count="exact")
                .limit(1)
                .execute()
            )
            return int(result.count or 0)
        except Exception as exc:
            logger.error(f"Supabase count error: {type(exc).__name__}: {exc}")
            return 0

    async def get_user_message_count(self, user_id: int) -> int:
        if self.client is None:
            return 0
        try:
            result = (
                self.client.table(self.messages_table)
                .select("id", count="exact")
                .eq("sender_id", user_id)
                .limit(1)
                .execute()
            )
            return int(result.count or 0)
        except Exception as exc:
            logger.error(f"Supabase user count error: {type(exc).__name__}: {exc}")
            return 0

    async def delete_user_messages(self, user_id: int) -> int:
        if self.client is None:
            return 0
        try:
            result = (
                self.client.table(self.messages_table)
                .delete(count="exact")
                .eq("sender_id", user_id)
                .execute()
            )
            return int(result.count or 0)
        except Exception as exc:
            logger.error(f"Supabase delete error: {type(exc).__name__}: {exc}")
            raise StorageError(str(exc)) from exc
