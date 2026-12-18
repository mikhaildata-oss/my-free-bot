from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder


def get_help_keyboard() -> InlineKeyboardMarkup:
    """Клавиатура для /help. Все callback_data обрабатываются в handlers.py."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="📖 Как использовать", callback_data="help_usage"),
        InlineKeyboardButton(text="🤖 О боте", callback_data="help_about"),
    )
    builder.row(InlineKeyboardButton(text="📊 Статистика", callback_data="stats"))
    builder.row(InlineKeyboardButton(text="🗑 Удалить мою историю", callback_data="delete_ask"))
    return builder.as_markup()


def get_delete_confirm_keyboard() -> InlineKeyboardMarkup:
    """Подтверждение необратимого действия: удаление истории диалога."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="✅ Да, удалить", callback_data="delete_confirm"),
        InlineKeyboardButton(text="↩️ Отмена", callback_data="delete_cancel"),
    )
    return builder.as_markup()
