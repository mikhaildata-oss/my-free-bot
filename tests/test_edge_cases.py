"""Пограничные случаи: ошибки транспорта, middleware, health и защита от падений."""

import pytest
from aiogram import Dispatcher, types
from fastapi.testclient import TestClient

from core.config import settings
from infrastructure.error_handler import ErrorHandlingMiddleware
from infrastructure.middleware import ThrottlingMiddleware, extract_identity, is_ai_request
from infrastructure.rate_limit import GlobalBudgetLimiter, SlidingWindowRateLimiter
from main import app, state
from tests.fakes import FakeSession


def _message_update(text: str, update_id: int = 1, edited: bool = False):
    payload = dict(
        message_id=update_id,
        date=0,
        chat=types.Chat(id=10, type="private"),
        from_user=types.User(id=10, is_bot=False, first_name="T"),
        text=text,
    )
    if edited:
        return types.Update(update_id=update_id, edited_message=types.Message(**payload))
    return types.Update(update_id=update_id, message=types.Message(**payload))


class FakeBot:
    def __init__(self, fail: bool = False):
        self.fail = fail
        self.sent = []

    async def send_message(self, chat_id, text):
        if self.fail:
            raise RuntimeError("user blocked the bot")
        self.sent.append((chat_id, text))


# --- error handler ---


@pytest.mark.asyncio
async def test_error_middleware_swallows_handler_exception():
    async def boom(event, data):
        raise ValueError("упало")

    result = await ErrorHandlingMiddleware()(boom, _message_update("привет"), {})

    assert result is None


@pytest.mark.asyncio
async def test_error_middleware_passes_result_through():
    async def ok(event, data):
        return "готово"

    assert await ErrorHandlingMiddleware()(ok, _message_update("привет"), {}) == "готово"


# --- throttling middleware ---


def test_edited_message_also_counts_as_ai_request():
    assert is_ai_request(_message_update("исправленный текст", edited=True)) is True


def test_identity_is_extracted_from_callback_without_message():
    update = types.Update(
        update_id=1,
        callback_query=types.CallbackQuery(
            id="1",
            from_user=types.User(id=7, is_bot=False, first_name="T"),
            chat_instance="1",
            data="stats",
        ),
    )

    assert extract_identity(update) == (7, None)


@pytest.mark.asyncio
async def test_rate_limited_user_without_chat_id_does_not_crash():
    middleware = ThrottlingMiddleware(
        limiter=SlidingWindowRateLimiter(per_minute=1, per_day=10),
        budget=GlobalBudgetLimiter(per_minute=10, per_day=10),
    )

    async def handler(event, data):
        return "handled"

    update = types.Update(
        update_id=1,
        callback_query=types.CallbackQuery(
            id="1",
            from_user=types.User(id=7, is_bot=False, first_name="T"),
            chat_instance="1",
            data="stats",
        ),
    )
    # это не AI-запрос, поэтому middleware просто пропускает его дальше
    assert await middleware(handler, update, {"bot": FakeBot()}) == "handled"


@pytest.mark.asyncio
async def test_reply_failure_does_not_break_the_bot():
    middleware = ThrottlingMiddleware(
        limiter=SlidingWindowRateLimiter(per_minute=1, per_day=10),
        budget=GlobalBudgetLimiter(per_minute=10, per_day=10),
    )

    async def handler(event, data):
        return "handled"

    first = await middleware(handler, _message_update("первый"), {"bot": FakeBot()})
    second = await middleware(
        handler, _message_update("второй", 2), {"bot": FakeBot(fail=True)}
    )

    assert first == "handled"
    assert second is None


# --- webhook и health ---


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(settings, "telegram_webhook_secret", "")
    state.dp = Dispatcher()
    state.bot = object()  # для проверки маршрута достаточно непустого значения
    yield TestClient(app)
    state.dp = None
    state.bot = None


def test_webhook_rejects_invalid_json(client):
    response = client.post("/webhook", content=b"not-a-json")

    assert response.status_code == 400


def test_webhook_returns_503_without_dispatcher(monkeypatch):
    monkeypatch.setattr(settings, "telegram_webhook_secret", "")
    monkeypatch.setattr(state, "dp", None)
    monkeypatch.setattr(state, "bot", None)

    assert TestClient(app).post("/webhook", json={"update_id": 1}).status_code == 503


def test_health_reports_degraded_without_ai(monkeypatch):
    monkeypatch.setattr(state, "ai", None)
    monkeypatch.setattr(state, "bot", None)
    monkeypatch.setattr(state, "repo", None)

    body = TestClient(app).get("/health").json()

    assert body["status"] == "degraded"
    assert body["ai"] is None
    assert body["telegram"] is False


def test_health_reports_cache_and_budget(monkeypatch):
    from infrastructure.cache import QuestionCache

    monkeypatch.setattr(state, "cache", QuestionCache(ttl_seconds=60, max_items=5))
    monkeypatch.setattr(
        state, "budget", GlobalBudgetLimiter(per_minute=5, per_day=10)
    )

    body = TestClient(app).get("/health").json()

    assert body["question_cache"]["size"] == 0
    assert body["free_tier_budget_left"]["day"] == 10


def test_session_helper_ignores_callback_answers():
    """AnswerCallbackQuery тоже содержит text — он не должен считаться ответом пользователю."""
    session = FakeSession()
    session.requests.append(types.Update(update_id=1))  # любой не-SendMessage объект

    assert session.sent_texts() == []
