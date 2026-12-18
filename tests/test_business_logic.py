"""Юнит-тесты бизнес-логики на фейковых портах (без сети и без БД)."""

import pytest

from application.services import ApplicationServices
from application.use_cases.get_stats import GetStatsUseCase
from application.use_cases.process_message import ProcessMessageUseCase
from core.prompts import GRACEFUL_FALLBACK
from domain.entities import Message
from domain.errors import AIUnavailableError
from domain.ports import IAIAdapter, IMessageRepository
from infrastructure.ai.resilient_adapter import FallbackAIAdapter


class FakeAI(IAIAdapter):
    def __init__(self, reply: str = "ответ", fail: bool = False):
        self.reply = reply
        self.fail = fail
        self.calls = 0

    async def generate_response(self, user_message, history=None) -> str:
        self.calls += 1
        if self.fail:
            raise AIUnavailableError("quota")
        return self.reply

    def get_model_name(self) -> str:
        return "fake"


class FakeRepo(IMessageRepository):
    def __init__(self, fail: bool = False):
        self.rows = []
        self.fail = fail

    async def save(self, user_id, username, message_text, ai_response=None):
        if self.fail:
            raise RuntimeError("db down")
        self.rows.append(
            {
                "sender_id": user_id,
                "username": username,
                "text": message_text,
                "ai_response": ai_response,
            }
        )
        return len(self.rows)

    async def get_total_count(self) -> int:
        return len(self.rows)

    async def get_user_message_count(self, user_id: int) -> int:
        return sum(1 for row in self.rows if row["sender_id"] == user_id)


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


def test_commands_do_not_consume_ai_quota():
    from main import _is_ai_request

    assert _is_ai_request({"message": {"text": "привет"}}) is True
    assert _is_ai_request({"message": {"text": "/start"}}) is False
    assert _is_ai_request({"callback_query": {"data": "stats"}}) is False


def test_webhook_enforces_global_budget(monkeypatch):
    from fastapi.testclient import TestClient

    from core.config import settings
    from infrastructure.rate_limit import GlobalBudgetLimiter
    from main import app, state

    monkeypatch.setattr(settings, "bot_token", "123456:AAHfake-token_for_tests_only")
    monkeypatch.setattr(settings, "telegram_webhook_secret", "")

    with TestClient(app) as client:
        state.budget = GlobalBudgetLimiter(per_minute=1, per_day=1)
        payload = {
            "update_id": 999,
            "message": {
                "message_id": 1,
                "date": 0,
                "chat": {"id": 1, "type": "private"},
                "from": {"id": 1, "is_bot": False, "first_name": "T"},
                "text": "привет",
            },
        }
        assert client.post("/webhook", json=payload).status_code == 200
        payload["update_id"] = 1000
        second = client.post("/webhook", json=payload)
        assert second.json()["status"] == "budget_exhausted"
