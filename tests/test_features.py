"""Тесты новых возможностей: память диалога, кэш вопросов, удаление истории, /health/deep."""

import pytest
from fastapi.testclient import TestClient

import bootstrap
import infrastructure.cache as cache_module
from application.services import ApplicationServices
from application.use_cases.delete_my_data import DeleteMyDataUseCase
from application.use_cases.process_message import ProcessMessageUseCase
from core.prompts import GRACEFUL_FALLBACK
from domain.entities import Message
from infrastructure.cache import QuestionCache, normalize_question
from main import app, state
from tests.fakes import FakeAI, FakeRepo

# --- Кэш вопросов ---


def test_normalize_question_ignores_case_spaces_and_punctuation():
    assert normalize_question("  Привет,   КАК Дела?! ") == "привет, как дела"


def test_cache_returns_answer_for_repeated_question():
    cache = QuestionCache(ttl_seconds=60, max_items=10)

    cache.set("Что ты умеешь?", "Отвечаю на вопросы")
    assert cache.get("что ты умеешь") == "Отвечаю на вопросы"
    assert cache.stats()["hits"] == 1


def test_cache_ignores_too_short_questions():
    cache = QuestionCache(ttl_seconds=60, max_items=10)

    cache.set("да", "ага")
    assert cache.get("да") is None


def test_cache_expires_after_ttl(monkeypatch):
    clock = {"now": 1000.0}
    monkeypatch.setattr(cache_module.time, "monotonic", lambda: clock["now"])
    cache = QuestionCache(ttl_seconds=10, max_items=10)

    cache.set("вопрос дня", "ответ")
    clock["now"] += 11
    assert cache.get("вопрос дня") is None


def test_cache_evicts_oldest_items_when_full():
    cache = QuestionCache(ttl_seconds=60, max_items=2)

    cache.set("первый вопрос", "1")
    cache.set("второй вопрос", "2")
    cache.set("третий вопрос", "3")

    assert cache.get("первый вопрос") is None
    assert cache.get("третий вопрос") == "3"
    assert cache.stats()["size"] == 2


def test_cache_clear_resets_stats():
    cache = QuestionCache(ttl_seconds=60, max_items=5)
    cache.set("вопрос", "ответ")
    cache.get("вопрос")

    cache.clear()

    assert cache.stats() == {"size": 0, "hits": 0, "misses": 0, "hit_rate": 0.0}


def test_cache_can_be_disabled(monkeypatch):
    monkeypatch.setattr(bootstrap.settings, "question_cache_enabled", False)

    assert bootstrap.init_question_cache() is None


# --- Память диалога и кэш в сценарии ---


@pytest.mark.asyncio
async def test_history_is_passed_to_ai_from_storage():
    repo = FakeRepo()
    await repo.save(
        user_id=1, username="u", message_text="меня зовут Михаил", ai_response="приятно"
    )
    ai = FakeAI("ответ")
    use_case = ProcessMessageUseCase(ai, repo)

    await use_case.execute(Message(user_id=1, text="как меня зовут?"))

    assert ai.last_history == [
        {"role": "user", "content": "меня зовут Михаил"},
        {"role": "assistant", "content": "приятно"},
    ]


@pytest.mark.asyncio
async def test_repeated_question_is_answered_from_cache_without_ai_call():
    repo = FakeRepo()
    ai = FakeAI("ответ из модели")
    cache = QuestionCache(ttl_seconds=60, max_items=10)
    use_case = ProcessMessageUseCase(ai, repo, cache)

    first = await use_case.execute(Message(user_id=1, text="что ты умеешь?"))
    second = await use_case.execute(Message(user_id=1, text="Что ты умеешь"))

    assert first[0] == second[0] == "ответ из модели"
    assert ai.calls == 1                      # второй раз модель не вызывалась
    assert len(repo.rows) == 2                # но обе пары сохранены для статистики
    assert cache.stats()["hits"] == 1


@pytest.mark.asyncio
async def test_cache_does_not_store_graceful_fallback():
    """Временный сбой провайдера не должен «залипать» в кэше на час."""
    cache = QuestionCache(ttl_seconds=60, max_items=10)
    use_case = ProcessMessageUseCase(FakeAI(GRACEFUL_FALLBACK), None, cache)

    await use_case.execute(Message(user_id=1, text="вопрос про погоду"))

    assert cache.stats()["size"] == 0


@pytest.mark.asyncio
async def test_cache_keeps_normal_answer():
    cache = QuestionCache(ttl_seconds=60, max_items=10)
    use_case = ProcessMessageUseCase(FakeAI("нормальный ответ"), None, cache)

    await use_case.execute(Message(user_id=1, text="вопрос про погоду"))

    assert cache.stats()["size"] == 1


# --- Удаление истории ---


@pytest.mark.asyncio
async def test_delete_my_data_removes_only_own_rows():
    repo = FakeRepo()
    await repo.save(user_id=1, username="a", message_text="моё")
    await repo.save(user_id=2, username="b", message_text="чужое")

    deleted = await DeleteMyDataUseCase(repo).execute(user_id=1)

    assert deleted == 1
    assert [row["sender_id"] for row in repo.rows] == [2]


@pytest.mark.asyncio
async def test_delete_my_data_is_safe_without_storage():
    assert await DeleteMyDataUseCase(None).execute(user_id=1) == 0


def test_services_expose_delete_use_case():
    services = ApplicationServices(FakeAI(), FakeRepo())

    assert services.delete_my_data is not None


# --- /health/deep ---


def test_deep_health_reports_missing_storage(monkeypatch):
    monkeypatch.setattr(state, "repo", None)

    response = TestClient(app).get("/health/deep")

    assert response.status_code == 503
    assert response.json()["status"] == "degraded"


def test_deep_health_touches_database_and_returns_counts(monkeypatch):
    repo = FakeRepo()
    repo.rows = [{"sender_id": 1}, {"sender_id": 1}]
    monkeypatch.setattr(state, "repo", repo)
    monkeypatch.setattr(state, "ai", None)
    monkeypatch.setattr(state, "budget", None)

    response = TestClient(app).get("/health/deep")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["messages"] == 2
    assert body["storage"] == "supabase"


def test_service_facade_without_ai_keeps_read_only_features():
    services = ApplicationServices(None, FakeRepo())

    assert services.process_message is None
    assert services.get_stats is not None
    assert services.delete_my_data is not None
