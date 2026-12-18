"""Ограничители бесплатной квоты на уровне aiogram-middleware.

Почему middleware, а не код вебхука: лимиты должны применяться к любому
транспорту (сегодня вебхук, завтра long-polling) и не дублироваться.
Middleware видит только те update, которые реально тратят AI-квоту:
свободный текст. Команды, кнопки и медиа проходят без ограничений.

Порядок проверок:
  1. личный лимит пользователя (в минуту и в сутки);
  2. общий бюджет бота на организацию (квота Groq считается на организацию).
"""

from typing import Any, Awaitable, Callable, Dict, Optional, Tuple

from aiogram import BaseMiddleware
from aiogram.types import Message as TgMessage
from aiogram.types import TelegramObject, Update
from loguru import logger

from core.prompts import BUDGET_EXHAUSTED_REPLY, DAILY_LIMIT_REPLY, RATE_LIMIT_REPLY
from infrastructure.rate_limit import GlobalBudgetLimiter, SlidingWindowRateLimiter


def is_ai_request(update: Any) -> bool:
    """Тратит ли этот update квоту AI: только свободный текст, не команда."""
    if not isinstance(update, Update):
        return False
    message = update.message or update.edited_message
    if not isinstance(message, TgMessage):
        return False
    text = (message.text or "").strip()
    return bool(text) and not text.startswith("/")


def extract_identity(update: Update) -> Tuple[Optional[int], Optional[int]]:
    """Возвращает (user_id, chat_id) автора update."""
    message = update.message or update.edited_message
    if isinstance(message, TgMessage):
        return (message.from_user.id if message.from_user else None, message.chat.id)

    callback = update.callback_query
    if callback is not None:
        chat_id = callback.message.chat.id if callback.message else None
        return (callback.from_user.id, chat_id)

    return (None, None)


class ThrottlingMiddleware(BaseMiddleware):
    """Блокирует запросы сверх лимита и объясняет это пользователю человеческим текстом."""

    def __init__(
        self,
        limiter: SlidingWindowRateLimiter,
        budget: GlobalBudgetLimiter,
    ) -> None:
        self.limiter = limiter
        self.budget = budget

    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        if not is_ai_request(event):
            return await handler(event, data)

        update: Update = event  # type: ignore[assignment]
        user_id, chat_id = extract_identity(update)
        bot = data.get("bot")

        async def reply(text: str) -> None:
            if bot is not None and chat_id is not None:
                try:
                    await bot.send_message(chat_id, text)
                except Exception as exc:  # сеть/бот заблокирован пользователем
                    logger.warning(f"Не удалось отправить ответ о лимите: {exc}")

        if user_id is not None:
            verdict = self.limiter.check(user_id)
            if verdict != "ok":
                logger.info(f"Лимит пользователя {user_id}: {verdict}")
                await reply(DAILY_LIMIT_REPLY if verdict == "day" else RATE_LIMIT_REPLY)
                return None

        budget_verdict = self.budget.check()
        if budget_verdict != "ok":
            logger.warning(f"Общий бюджет AI исчерпан ({budget_verdict})")
            await reply(BUDGET_EXHAUSTED_REPLY)
            return None

        return await handler(event, data)
