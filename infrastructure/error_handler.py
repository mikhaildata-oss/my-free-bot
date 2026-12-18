from typing import Any, Awaitable, Callable, Dict

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject
from loguru import logger


class ErrorHandlingMiddleware(BaseMiddleware):
    """Ловит любое исключение в хендлерах, чтобы бот не «падал» на одном update."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        try:
            return await handler(event, data)
        except Exception as exc:  # намеренно широко: это последний рубеж
            logger.error(f"💥 Unhandled error: {type(exc).__name__}: {exc}")
            return None
