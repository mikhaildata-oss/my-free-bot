from dataclasses import dataclass, field
from datetime import datetime, timezone


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(slots=True)
class Message:
    """Сущность «Сообщение пользователя» — ядро домена, без зависимостей от БД и SDK.

    Физическое представление (таблица `messages` в Supabase):
        user_id             -> sender_id            (bigint)
        telegram_message_id -> telegram_message_id  (bigint, уникален в паре с sender_id)
        username            -> username в таблице users
        text                -> text                  (text)
        message_id          -> id                    (bigint identity, заполняется БД)
        created_at          -> created_at            (timestamptz)
    """

    user_id: int
    text: str
    username: str = "unknown"
    telegram_message_id: int | None = None
    message_id: int | None = None
    created_at: datetime = field(default_factory=_utc_now)
