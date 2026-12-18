"""Транспортный слой Telegram на aiogram 3.

Один транспорт на весь продукт: FastAPI принимает вебхук и передаёт update
в Dispatcher (см. main.py). Раньше в handlers.py была вторая, независимая
запись в Supabase — из-за неё каждое сообщение сохранялось дважды.
"""

from typing import Optional

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery
from aiogram.types import Message as TgMessage
from loguru import logger

from adapters.telegram import keyboards
from adapters.telegram.utils import split_text
from application.services import ApplicationServices
from domain.entities import Message as DomainMessage

START_TEXT = (
    "🤖 <b>AI-бот запущен!</b>\n"
    "Напиши любой вопрос — отвечу. Справка: /help"
)

HELP_TEXT = (
    "📖 <b>Как пользоваться</b>\n\n"
    "• Просто напиши сообщение — я отвечу.\n"
    "• /stats — сколько сообщений мы уже обсудили.\n"
    "• /help — эта справка.\n\n"
    "Бот работает на бесплатных тарифах AI, поэтому у каждого пользователя "
    "есть мягкий лимит сообщений в минуту."
)

DELETE_ASK_TEXT = (
    "🗑 <b>Удалить историю?</b>\n\n"
    "Будут удалены все сохранённые вопросы и ответы из базы. "
    "Отменить это действие нельзя."
)

ABOUT_TEXT = (
    "🤖 <b>О боте</b>\n\n"
    "AI-ассистент в Telegram на бесплатных технологиях: "
    "Groq (LLM), Supabase (история), Render (хостинг).\n"
    "Без подписок и без рекламы."
)


def _user_or_none(message: TgMessage):
    return message.from_user


def build_router(services: Optional[ApplicationServices] = None) -> Router:
    """Собирает Router с хендлерами (идиоматично для aiogram 3).

    Фабрика, а не глобальный объект: тесты создают изолированный Router
    с фейковыми AI и репозиторием, не трогая продакшн-состояние.
    """
    router = Router(name="telegram")
    @router.message(Command("start"))
    async def cmd_start(message: TgMessage) -> None:
        await message.answer(START_TEXT, parse_mode="HTML")

    @router.message(Command("help"))
    async def cmd_help(message: TgMessage) -> None:
        await message.answer(
            HELP_TEXT,
            parse_mode="HTML",
            reply_markup=keyboards.get_help_keyboard(),
        )

    @router.message(Command("stats"))
    async def cmd_stats(message: TgMessage) -> None:
        user = _user_or_none(message)
        if user is None or services is None:
            await message.answer("📊 Статистика временно недоступна.")
            return

        stats = await services.get_stats.execute(user.id)
        await message.answer(
            "📊 <b>Статистика</b>\n"
            f"Всего сообщений: {stats['total_messages']}\n"
            f"Твоих сообщений: {stats['user_messages']}",
            parse_mode="HTML",
        )

    @router.message(Command("delete_me"))
    async def cmd_delete_me(message: TgMessage) -> None:
        await message.answer(
            DELETE_ASK_TEXT,
            parse_mode="HTML",
            reply_markup=keyboards.get_delete_confirm_keyboard(),
        )

    @router.callback_query(F.data == "delete_ask")
    async def cb_delete_ask(callback: CallbackQuery) -> None:
        await callback.message.answer(
            DELETE_ASK_TEXT,
            parse_mode="HTML",
            reply_markup=keyboards.get_delete_confirm_keyboard(),
        )
        await callback.answer()

    @router.callback_query(F.data == "delete_confirm")
    async def cb_delete_confirm(callback: CallbackQuery) -> None:
        if services is None:
            await callback.answer("Удаление недоступно", show_alert=True)
            return

        deleted = await services.delete_my_data.execute(callback.from_user.id)
        await callback.message.answer(
            f"🗑 Удалено записей: {deleted}. История диалога очищена."
        )
        await callback.answer("Готово")

    @router.callback_query(F.data == "delete_cancel")
    async def cb_delete_cancel(callback: CallbackQuery) -> None:
        await callback.message.answer("Отменено — история осталась на месте.")
        await callback.answer()

    @router.message(F.text & ~F.text.startswith("/"))
    async def handle_ai(message: TgMessage) -> None:
        user = _user_or_none(message)
        if user is None or services is None or services.process_message is None:
            await message.answer("⚠️ AI временно недоступен. Попробуй позже.")
            return

        domain_message = DomainMessage(
            user_id=user.id,
            text=message.text or "",
            username=user.username or "unknown",
            telegram_message_id=message.message_id,
        )

        try:
            response, _ = await services.process_message.execute(domain_message)
        except Exception as exc:
            logger.error(f"Ошибка обработки сообщения: {type(exc).__name__}: {exc}")
            await message.answer("⚠️ Не получилось обработать сообщение. Попробуй ещё раз.")
            return

        for chunk in split_text(response):
            await message.answer(chunk)

    @router.callback_query(F.data == "help_usage")
    async def cb_help_usage(callback: CallbackQuery) -> None:
        await callback.message.answer(HELP_TEXT, parse_mode="HTML")
        await callback.answer()

    @router.callback_query(F.data == "help_about")
    async def cb_help_about(callback: CallbackQuery) -> None:
        await callback.message.answer(ABOUT_TEXT, parse_mode="HTML")
        await callback.answer()

    @router.callback_query(F.data == "stats")
    async def cb_stats(callback: CallbackQuery) -> None:
        if services is None:
            await callback.answer("Статистика недоступна", show_alert=True)
            return
        stats = await services.get_stats.execute(callback.from_user.id)
        await callback.message.answer(
            f"📊 Всего: {stats['total_messages']} · твоих: {stats['user_messages']}"
        )
        await callback.answer()

    return router
