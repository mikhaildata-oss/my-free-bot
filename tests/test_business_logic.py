"""Юнит-тесты бизнес-логики на фейковых портах (без сети и без БД)."""

import pytest
from aiogram import types

from application.services import ApplicationServices
from application.use_cases.get_stats import GetStatsUseCase
from application.use_cases.process_message import ProcessMessageUseCase
from core.prompts import GRACEFUL_FALLBACK
from domain.entities import Message
from infrastructure.ai.resilient_adapter import FallbackAIAdapter
from infrastructure.middleware import ThrottlingMiddleware, is_ai_request
from infrastructure.rate_limit import GlobalBudgetLimiter, SlidingWindowRateLimiter
from tests.fakes import FakeAI, FakeRepo


@pytest.mark.asyncio
async def test_process_message_saves_pair_question_and_answer():
    repo = FakeRepo()
    use_case = ProcessMessageUseCase(FakeAI("привет!"), repo)

    response, message_id = await use_case.execute(Message(user_id=42, text="привет"))

    assert response == "привет!"
    assert message_id == 1
    assert repo.rows[0]["text"] == "привет"
    assert repo.rows[0]["ai_response"] == "привет!"


@pytest.mark.asyncio
async def test_process_message_works_without_storage():
    use_case = ProcessMessageUseCase(FakeAI("ответ"), None)

    response, message_id = await use_case.execute(Message(user_id=1, text="x"))

    assert response == "ответ"
    assert message_id is None


@pytest.mark.asyncio
async def test_fallback_switches_to_secondary_provider():
    primary, secondary = FakeAI(fail=True), FakeAI("резерв")
    adapter = FallbackAIAdapter(primary, secondary)

    assert await adapter.generate_response(Message(user_id=1, text="x")) == "резерв"
    assert primary.calls == 1 and secondary.calls == 1


@pytest.mark.asyncio
async def test_fallback_returns_polite_message_when_everything_is_down():
    adapter = FallbackAIAdapter(FakeAI(fail=True), FakeAI(fail=True))

    assert await adapter.generate_response(Message(user_id=1, text="x")) == GRACEFUL_FALLBACK


@pytest.mark.asyncio
async def test_stats_reads_real_counts_from_repository():
    repo = FakeRepo()
    await repo.save(1, "a", "первое")
    await repo.save(2, "b", "второе")

    stats = await GetStatsUseCase(repo).execute(user_id=1)

    assert stats == {"total_messages": 2, "user_messages": 1, "status": "ok"}


@pytest.mark.asyncio
async def test_stats_is_safe_without_repository():
    stats = await GetStatsUseCase(None).execute(user_id=1)
    assert stats["status"] == "storage_disabled"


def test_services_facade_tolerates_missing_ai():
    services = ApplicationServices(None, FakeRepo())
    assert services.process_message is None
    assert services.get_stats is not None


def test_global_budget_limits_whole_bot_not_per_user():
    from infrastructure.rate_limit import GlobalBudgetLimiter

    budget = GlobalBudgetLimiter(per_minute=2, per_day=3)
    assert budget.check() == "ok"
    assert budget.check() == "ok"
    assert budget.check() == "minute"   # минутный бюджет исчерпан
    assert budget.remaining()["minute"] == 0


def _update(text=None, callback_data=None, update_id=1):
    if callback_data is not None:
        return types.Update(
            update_id=update_id,
            callback_query=types.CallbackQuery(
                id=str(update_id),
                from_user=types.User(id=1, is_bot=False, first_name="T"),
                chat_instance="1",
                data=callback_data,
            ),
        )
    return types.Update(
        update_id=update_id,
        message=types.Message(
            message_id=update_id,
            date=0,
            chat=types.Chat(id=1, type="private"),
            from_user=types.User(id=1, is_bot=False, first_name="T"),
            text=text,
        ),
    )


def test_commands_do_not_consume_ai_quota():
    assert is_ai_request(_update("привет")) is True
    assert is_ai_request(_update("/start")) is False
    assert is_ai_request(_update(callback_data="stats")) is False


@pytest.mark.asyncio
async def test_throttling_middleware_blocks_when_budget_is_spent():
    budget = GlobalBudgetLimiter(per_minute=10, per_day=1)
    middleware = ThrottlingMiddleware(
        limiter=SlidingWindowRateLimiter(per_minute=10, per_day=10), budget=budget
    )
    calls = []

    async def handler(event, data):
        calls.append(event)
        return "handled"

    class FakeBot:
        def __init__(self):
            self.sent = []

        async def send_message(self, chat_id, text):
            self.sent.append((chat_id, text))

    bot = FakeBot()
    data = {"bot": bot}

    assert await middleware(handler, _update("первый"), data) == "handled"
    assert await middleware(handler, _update("второй", update_id=2), data) is None
    assert len(calls) == 1
    assert "лимит AI на весь бот исчерпан" in bot.sent[-1][1]


@pytest.mark.asyncio
async def test_throttling_middleware_lets_commands_through():
    middleware = ThrottlingMiddleware(
        limiter=SlidingWindowRateLimiter(per_minute=1, per_day=1),
        budget=GlobalBudgetLimiter(per_minute=1, per_day=1),
    )

    async def handler(event, data):
        return "handled"

    assert await middleware(handler, _update("/start"), {}) == "handled"
    assert await middleware(handler, _update("/help", update_id=2), {}) == "handled"
