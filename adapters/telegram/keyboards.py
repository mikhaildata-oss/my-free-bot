from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder


def get_help_keyboard() -> InlineKeyboardMarkup:
    """Клавиатура для /help. Все три callback_data обрабатываются в handlers.py."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="📖 Как использовать", callback_data="help_usage"),
        InlineKeyboardButton(text="🤖 О боте", callback_data="help_about"),
    )
    builder.row(InlineKeyboardButton(text="📊 Статистика", callback_data="stats"))
    return builder.as_markup()
