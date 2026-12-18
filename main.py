"""Единственная точка входа: FastAPI-приложение + вебхук Telegram.

Схема: Telegram → POST /webhook → aiogram Dispatcher → use case → Groq/Ollama → Supabase.
Подробно: docs/ARCHITECTURE.md.
"""

import os
import sys
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, Optional

import uvicorn
from aiogram import Bot, Dispatcher, types
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from loguru import logger

from adapters.telegram.handlers import build_router
from application.services import ApplicationServices
from bootstrap import init_ai_adapter, init_message_repo
from core.config import settings
from core.prompts import (
    BUDGET_EXHAUSTED_REPLY,
    DAILY_LIMIT_REPLY,
    RATE_LIMIT_REPLY,
)
from infrastructure.error_handler import ErrorHandlingMiddleware
from infrastructure.rate_limit import (
    GlobalBudgetLimiter,
    SlidingWindowRateLimiter,
    UpdateDedupCache,
)

VERSION = "1.1.0"


@dataclass
class AppState:
    ai: Optional[Any] = None
    repo: Optional[Any] = None
    services: Optional[ApplicationServices] = None
    bot: Optional[Bot] = None
    dp: Optional[Dispatcher] = None
    limiter: Optional[SlidingWindowRateLimiter] = None
    budget: Optional[GlobalBudgetLimiter] = None
    dedup: UpdateDedupCache = field(default_factory=UpdateDedupCache)


state = AppState()


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Bootstrapping bot...")

    state.ai = init_ai_adapter()
    state.repo = init_message_repo()
    state.services = ApplicationServices(state.ai, state.repo)
    state.limiter = SlidingWindowRateLimiter(
        per_minute=settings.rate_limit_per_minute,
        per_day=settings.rate_limit_per_day,
    )
    state.budget = GlobalBudgetLimiter(
        per_minute=settings.global_minute_request_budget,
        per_day=settings.global_daily_request_budget,
    )

    if settings.bot_token:
        state.bot = Bot(token=settings.bot_token)
        state.dp = Dispatcher()
        state.dp.update.outer_middleware(ErrorHandlingMiddleware())
        state.dp.include_router(build_router(state.services))
        logger.success("Telegram Dispatcher готов")
    else:
        logger.warning("BOT_TOKEN не задан — вебхук принимать некому (/webhook вернёт 503)")

    if not settings.telegram_webhook_secret:
        logger.warning(
            "TELEGRAM_WEBHOOK_SECRET не задан — вебхук принимает любые запросы. "
            "Задай секрет и зарегистрируй его через scripts/set_webhook.py"
        )

    yield

    if state.bot is not None:
        await state.bot.session.close()
    if state.ai is not None and hasattr(state.ai, "aclose"):
        await state.ai.aclose()
    logger.info("Bot stopped")


OPENAPI_TAGS = [
    {
        "name": "service",
        "description": "Служебные эндпоинты: проверка живости и метаданные сервиса.",
    },
    {
        "name": "telegram",
        "description": (
            "Вебхук Telegram Bot API. Регистрируется через scripts/set_webhook.py. "
            "Запросы без корректного заголовка X-Telegram-Bot-Api-Secret-Token отклоняются."
        ),
    },
]

app = FastAPI(
    title="My Free Bot",
    version=VERSION,
    lifespan=lifespan,
    summary="AI-ассистент в Telegram на бесплатном стеке",
    description=(
        "Бот отвечает на сообщения через LLM (Groq free tier, резерв — локальная Ollama), "
        "сохраняет пары «вопрос + ответ» в Supabase и защищает бесплатную квоту "
        "персональными лимитами и общим бюджетом.\n\n"
        "Документация проекта: README.md и каталог docs/. Контракт API: openapi.yaml."
    ),
    openapi_tags=OPENAPI_TAGS,
    contact={"name": "my-free-bot", "url": "https://github.com/mikhaildata-oss/my-free-bot"},
    license_info={"name": "License not specified"},
)


@app.get(
    "/",
    tags=["service"],
    summary="Метаданные сервиса",
    description="Точка входа для человека: версия, ссылка на Swagger и health-check.",
)
async def root() -> dict:
    return {
        "service": "my-free-bot",
        "version": VERSION,
        "docs": "/docs",
        "health": "/health",
    }


@app.get(
    "/health",
    tags=["service"],
    summary="Проверка живости",
    description=(
        "Возвращает статус сервиса, используемую модель, хранилище и остаток "
        "бесплатного бюджета AI. Используется UptimeRobot и health-check Render."
    ),
    responses={200: {"description": "Сервис отвечает, статус healthy или degraded"}},
)
async def health_check() -> dict:
    ai_ready = state.ai is not None
    storage_ready = state.repo is not None
    bot_ready = state.bot is not None
    return {
        "status": "healthy" if (ai_ready and bot_ready) else "degraded",
        "ai": state.ai.get_model_name() if ai_ready else None,
        "storage": "supabase" if storage_ready else None,
        "telegram": bot_ready,
        "free_tier_budget_left": state.budget.remaining() if state.budget else None,
    }


@app.head(
    "/health",
    tags=["service"],
    summary="Проверка живости (HEAD)",
    description=(
        "Облегчённая проверка для мониторинга: тот же статус, без тела ответа. "
        "Используется UptimeRobot, чтобы не тратить трафик."
    ),
    responses={200: {"description": "Сервис отвечает"}},
)
async def health_check_head() -> dict:
    return await health_check()


def _extract_user(data: dict) -> Optional[dict]:
    """Достаёт автора update из message или callback_query."""
    for key in ("message", "edited_message", "callback_query"):
        payload = data.get(key)
        if isinstance(payload, dict):
            author = payload.get("from")
            if isinstance(author, dict):
                return author
    return None


def _is_ai_request(data: dict) -> bool:
    """Только свободный текст тратит квоту AI. /start, /help и кнопки — бесплатны."""
    message = data.get("message") or data.get("edited_message")
    if not isinstance(message, dict):
        return False
    text = (message.get("text") or "").strip()
    return bool(text) and not text.startswith("/")


def _chat_id(data: dict) -> Optional[int]:
    message = data.get("message") or data.get("edited_message")
    if isinstance(message, dict):
        return (message.get("chat") or {}).get("id")
    callback = data.get("callback_query")
    if isinstance(callback, dict):
        return (callback.get("message") or {}).get("chat", {}).get("id")
    return None


@app.post(
    "/webhook",
    tags=["telegram"],
    summary="Приём обновлений Telegram",
    description=(
        "Принимает update от Telegram, проверяет секрет и дубликаты, применяет лимиты "
        "и передаёт сообщение в aiogram Dispatcher. Всегда отвечает 200 на валидный "
        "update, чтобы Telegram не зациклил повторные доставки."
    ),
    responses={
        200: {"description": "ok, duplicate, rate_limited или budget_exhausted"},
        400: {"description": "Тело запроса не является JSON"},
        403: {"description": "Неверный X-Telegram-Bot-Api-Secret-Token"},
        503: {"description": "Бот не инициализирован (нет BOT_TOKEN)"},
    },
)
async def webhook(request: Request) -> JSONResponse:
    # 1. Проверка секрета: без неё кто угодно может слать боту поддельные update.
    if settings.telegram_webhook_secret:
        provided = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
        if provided != settings.telegram_webhook_secret:
            logger.warning("Отклонён вебхук с неверным секретом")
            raise HTTPException(status_code=403, detail="forbidden")

    if state.dp is None or state.bot is None:
        raise HTTPException(status_code=503, detail="bot not initialized")

    try:
        data = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="invalid json")

    # 2. Идемпотентность: Telegram повторяет доставку, если не получил 200 быстро.
    update_id = data.get("update_id")
    if isinstance(update_id, int) and state.dedup.is_duplicate(update_id):
        return JSONResponse({"status": "duplicate"})

    # 3. Защита бесплатных квот. Проверяем только запросы, которые тратят AI-квоту.
    if _is_ai_request(data):
        user = _extract_user(data)
        chat_id = _chat_id(data)

        async def _reply(text: str) -> None:
            if chat_id:
                try:
                    await state.bot.send_message(chat_id, text)
                except Exception as exc:
                    logger.warning(f"Не удалось отправить ответ о лимите: {exc}")

        if user and isinstance(user.get("id"), int) and state.limiter:
            verdict = state.limiter.check(user["id"])
            if verdict != "ok":
                await _reply(DAILY_LIMIT_REPLY if verdict == "day" else RATE_LIMIT_REPLY)
                return JSONResponse({"status": "rate_limited", "reason": verdict})

        if state.budget:
            budget_verdict = state.budget.check()
            if budget_verdict != "ok":
                logger.warning(f"Общий бюджет AI исчерпан ({budget_verdict})")
                await _reply(BUDGET_EXHAUSTED_REPLY)
                return JSONResponse({"status": "budget_exhausted", "reason": budget_verdict})

    # 4. Передаём update в aiogram — дальше работают обычные хендлеры.
    try:
        update = types.Update.model_validate(data)
        await state.dp.feed_webhook_update(state.bot, update)
    except Exception as exc:
        # Отвечаем 200, чтобы Telegram не зациклил повторные доставки.
        logger.error(f"Ошибка обработки update: {type(exc).__name__}: {exc}")
        return JSONResponse({"status": "error", "message": str(exc)})

    return JSONResponse({"status": "ok"})


if __name__ == "__main__":
    logger.remove()
    logger.add(sys.stdout, level="INFO")
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", 8000)))
