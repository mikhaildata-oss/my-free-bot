"""Тесты репозитория Supabase на фейковом PostgREST-клиенте.

Проверяется контракт физической модели (users upsert + messages insert),
обработка ошибок и работа без сконфигурированного хранилища.
"""

import pytest

import infrastructure.db.supabase_repo as repo_module
from domain.errors import StorageError
from infrastructure.db.supabase_repo import SupabaseMessageRepository


class FakeResult:
    def __init__(self, data=None, count=None):
        self.data = data or []
        self.count = count


class FakeQuery:
    def __init__(self, client, table):
        self.client = client
        self.table_name = table
        self.operation = None
        self.payload = None
        self.count_mode = None
        self.conflict = None
        self.filters = []

    def upsert(self, data, on_conflict=None):
        self.operation = "upsert"
        self.payload = data
        self.conflict = on_conflict
        return self

    def insert(self, data):
        self.operation = "insert"
        self.payload = data
        return self

    def select(self, *columns, count=None):
        self.operation = "select"
        self.payload = columns
        self.count_mode = count
        return self

    def eq(self, field, value):
        self.filters.append((field, value))
        return self

    def limit(self, _value):
        return self

    def execute(self):
        self.client.executed.append(self)
        if self.client.error:
            raise self.client.error
        if self.operation == "insert":
            return FakeResult(data=[{"id": 42}])
        if self.operation == "select":
            return FakeResult(data=[{"id": 1}], count=self.client.count)
        return FakeResult()


class FakeClient:
    def __init__(self, count=0, error=None):
        self.count = count
        self.error = error
        self.executed = []

    def table(self, name):
        return FakeQuery(self, name)


@pytest.fixture
def repo(monkeypatch):
    client = FakeClient(count=7)
    monkeypatch.setattr(repo_module, "create_client", lambda url, key: client)
    monkeypatch.setattr(
        repo_module.settings, "supabase_url", "https://example.supabase.co"
    )
    monkeypatch.setattr(repo_module.settings, "supabase_key", "service-role-key")
    monkeypatch.setattr(repo_module.settings, "supabase_table", "messages")
    repository = SupabaseMessageRepository()
    repository.fake_client = client
    return repository


@pytest.mark.asyncio
async def test_save_writes_user_then_message(repo):
    message_id = await repo.save(
        user_id=777, username="tester", message_text="привет", ai_response="ответ"
    )

    assert message_id == 42
    operations = [query.operation for query in repo.fake_client.executed]
    assert operations == ["upsert", "insert"]

    upsert, insert = repo.fake_client.executed
    assert upsert.table_name == "users"
    assert upsert.payload == {
        "user_id": 777,
        "username": "tester",
        "created_at": upsert.payload["created_at"],
    }
    assert upsert.conflict == "user_id"

    assert insert.table_name == "messages"
    assert insert.payload["sender_id"] == 777
    assert insert.payload["receiver_id"] == -1
    assert insert.payload["text"] == "привет"
    assert insert.payload["ai_response"] == "ответ"
    assert insert.payload["created_at"] == insert.payload["ai_generated_at"]


@pytest.mark.asyncio
async def test_save_without_ai_response_leaves_timestamp_empty(repo):
    await repo.save(user_id=1, username="u", message_text="вопрос")

    insert = repo.fake_client.executed[-1]
    assert insert.payload["ai_response"] is None
    assert insert.payload["ai_generated_at"] is None


@pytest.mark.asyncio
async def test_save_maps_database_error_to_storage_error(repo):
    repo.fake_client.error = RuntimeError("relation does not exist")

    with pytest.raises(StorageError):
        await repo.save(user_id=1, username="u", message_text="x")


@pytest.mark.asyncio
async def test_counts_use_exact_count_and_user_filter(repo):
    assert await repo.get_total_count() == 7
    assert await repo.get_user_message_count(123) == 7

    total_query, user_query = repo.fake_client.executed[-2:]
    assert total_query.count_mode == "exact"
    assert total_query.filters == []
    assert user_query.filters == [("sender_id", 123)]


@pytest.mark.asyncio
async def test_counts_degrade_to_zero_on_error(repo):
    repo.fake_client.error = RuntimeError("db down")

    assert await repo.get_total_count() == 0
    assert await repo.get_user_message_count(1) == 0


@pytest.mark.asyncio
async def test_repository_without_credentials_is_noop(monkeypatch):
    monkeypatch.setattr(repo_module.settings, "supabase_url", "")
    monkeypatch.setattr(repo_module.settings, "supabase_key", "")
    repository = SupabaseMessageRepository()

    assert repository.client is None
    assert await repository.save(user_id=1, username="u", message_text="x") is None
    assert await repository.get_total_count() == 0
    assert await repository.get_user_message_count(1) == 0


def test_repository_stores_configured_table_names(monkeypatch):
    monkeypatch.setattr(repo_module.settings, "supabase_url", "https://example.supabase.co")
    monkeypatch.setattr(repo_module.settings, "supabase_key", "key")
    monkeypatch.setattr(repo_module.settings, "supabase_table", "custom_messages")
    monkeypatch.setattr(repo_module.settings, "bot_id", -5)
    monkeypatch.setattr(repo_module, "create_client", lambda url, key: FakeClient())

    repository = SupabaseMessageRepository()

    assert repository.messages_table == "custom_messages"
    assert repository.bot_id == -5
