from datetime import datetime, timezone
from typing import Optional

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
                 text text, ai_response text, created_at timestamptz,
                 ai_generated_at timestamptz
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

            # 2. Вопрос и ответ AI хранятся в одной записи (одна запись = один диалог-шаг).
            result = self.client.table(self.messages_table).insert(
                {
                    "sender_id": user_id,
                    "receiver_id": self.bot_id,
                    "text": message_text,
                    "ai_response": ai_response,
                    "created_at": now,
                    "ai_generated_at": now if ai_response else None,
                }
            ).execute()
        except Exception as exc:
            logger.error(f"Supabase insert error: {type(exc).__name__}: {exc}")
            raise StorageError(str(exc)) from exc

        row = (result.data or [{}])[0]
        message_id = row.get("id")
        logger.info(f"Сохранено сообщение id={message_id} от user_id={user_id}")
        return message_id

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
