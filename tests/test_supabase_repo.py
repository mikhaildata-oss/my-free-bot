"""Тесты репозитория Supabase на фейковом PostgREST-клиенте.

Проверяется контракт физической модели (users upsert + идемпотентная запись
messages), история для памяти диалога, удаление истории и обработка ошибок.
"""

from datetime import datetime, timedelta, timezone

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
        self.ignore_duplicates = None
        self.filters = []
        self.order_by = None
        self.row_limit = None

    def upsert(self, data, on_conflict=None, ignore_duplicates=False):
        self.operation = "upsert"
        self.payload = data
        self.conflict = on_conflict
        self.ignore_duplicates = ignore_duplicates
        return self

    def select(self, *columns, count=None):
        self.operation = "select"
        self.payload = columns
        self.count_mode = count
        return self

    def delete(self, count=None):
        self.operation = "delete"
        self.count_mode = count
        return self

    def eq(self, field, value):
        self.filters.append((field, value))
        return self

    def order(self, column, desc=False):
        self.order_by = (column, desc)
        return self

    def limit(self, value):
        self.row_limit = value
        return self

    def execute(self):
        self.client.executed.append(self)
        if self.client.error:
            raise self.client.error

        if self.operation == "upsert":
            # как Supabase: при ignore_duplicates конфликт не возвращает строк
            if self.client.conflict_ignored and self.table_name == self.client.messages_table:
                return FakeResult(data=[])
            if self.table_name == self.client.messages_table:
                return FakeResult(data=[{"id": 42}])
            return FakeResult()

        if self.operation == "select":
            rows = self.client.select_rows if self.table_name == self.client.messages_table else []
            return FakeResult(data=rows, count=self.client.count)

        if self.operation == "delete":
            return FakeResult(count=self.client.count)

        return FakeResult()


class FakeClient:
    def __init__(self, count=0, error=None, select_rows=None, messages_table="messages"):
        self.count = count
        self.error = error
        self.select_rows = select_rows or []
        self.conflict_ignored = False
        self.messages_table = messages_table
        self.executed = []

    def table(self, name):
        return FakeQuery(self, name)


@pytest.fixture
def repo(monkeypatch):
    client = FakeClient(count=7)
    monkeypatch.setattr(repo_module, "create_client", lambda url, key: client)
    monkeypatch.setattr(repo_module.settings, "supabase_url", "https://example.supabase.co")
    monkeypatch.setattr(repo_module.settings, "supabase_key", "service-role-key")
    monkeypatch.setattr(repo_module.settings, "supabase_table", "messages")
    repository = SupabaseMessageRepository()
    repository.fake_client = client
    return repository


@pytest.mark.asyncio
async def test_save_writes_user_then_idempotent_message(repo):
    message_id = await repo.save(
        user_id=777,
        username="tester",
        message_text="привет",
        ai_response="ответ",
        telegram_message_id=55,
    )

    assert message_id == 42
    assert [query.operation for query in repo.fake_client.executed] == ["upsert", "upsert"]

    user_upsert, message_upsert = repo.fake_client.executed
    assert user_upsert.table_name == "users"
    assert user_upsert.payload["user_id"] == 777
    assert user_upsert.conflict == "user_id"

    assert message_upsert.table_name == "messages"
    assert message_upsert.payload["sender_id"] == 777
    assert message_upsert.payload["receiver_id"] == -1
    assert message_upsert.payload["telegram_message_id"] == 55
    assert message_upsert.payload["text"] == "привет"
    assert message_upsert.payload["ai_response"] == "ответ"
    assert message_upsert.payload["created_at"] == message_upsert.payload["ai_generated_at"]

    # идемпотентность обеспечивается парой колонок и флагом ignore_duplicates
    assert message_upsert.conflict == "sender_id,telegram_message_id"
    assert message_upsert.ignore_duplicates is True


@pytest.mark.asyncio
async def test_repeated_telegram_update_is_not_duplicated(repo):
    repo.fake_client.conflict_ignored = True

    message_id = await repo.save(
        user_id=1, username="u", message_text="привет", telegram_message_id=99
    )

    assert message_id is None
    assert repo.fake_client.executed[-1].operation == "upsert"


@pytest.mark.asyncio
async def test_save_without_ai_response_leaves_timestamp_empty(repo):
    await repo.save(user_id=1, username="u", message_text="вопрос")

    message_upsert = repo.fake_client.executed[-1]
    assert message_upsert.payload["ai_response"] is None
    assert message_upsert.payload["ai_generated_at"] is None


@pytest.mark.asyncio
async def test_save_maps_database_error_to_storage_error(repo):
    repo.fake_client.error = RuntimeError("relation does not exist")

    with pytest.raises(StorageError):
        await repo.save(user_id=1, username="u", message_text="x")


@pytest.mark.asyncio
async def test_get_recent_builds_history_from_newest_rows(repo):
    now = datetime.now(timezone.utc)
    repo.fake_client.select_rows = [
        {"text": "второй", "ai_response": "ответ2", "created_at": now.isoformat()},
        {
            "text": "первый",
            "ai_response": "ответ1",
            "created_at": (now - timedelta(minutes=1)).isoformat(),
        },
    ]

    history = await repo.get_recent(user_id=1, limit=2)

    assert history == [
        {"role": "user", "content": "первый"},
        {"role": "assistant", "content": "ответ1"},
        {"role": "user", "content": "второй"},
        {"role": "assistant", "content": "ответ2"},
    ]
    query = repo.fake_client.executed[-1]
    assert query.filters == [("sender_id", 1)]
    assert query.order_by == ("created_at", True)
    assert query.row_limit == 2


@pytest.mark.asyncio
async def test_get_recent_degrades_to_empty_list(repo):
    repo.fake_client.error = RuntimeError("db down")

    assert await repo.get_recent(user_id=1) == []


@pytest.mark.asyncio
async def test_read_counts_use_exact_count_and_user_filter(repo):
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
async def test_delete_user_messages_returns_deleted_count(repo):
    assert await repo.delete_user_messages(5) == 7

    query = repo.fake_client.executed[-1]
    assert query.operation == "delete"
    assert query.filters == [("sender_id", 5)]
    assert query.count_mode == "exact"


@pytest.mark.asyncio
async def test_delete_user_messages_raises_storage_error(repo):
    repo.fake_client.error = RuntimeError("permission denied")

    with pytest.raises(StorageError):
        await repo.delete_user_messages(5)


@pytest.mark.asyncio
async def test_repository_without_credentials_is_noop(monkeypatch):
    monkeypatch.setattr(repo_module.settings, "supabase_url", "")
    monkeypatch.setattr(repo_module.settings, "supabase_key", "")
    repository = SupabaseMessageRepository()

    assert repository.client is None
    assert await repository.save(user_id=1, username="u", message_text="x") is None
    assert await repository.get_total_count() == 0
    assert await repository.get_user_message_count(1) == 0
    assert await repository.get_recent(1) == []
    assert await repository.delete_user_messages(1) == 0


def test_repository_stores_configured_table_names(monkeypatch):
    monkeypatch.setattr(repo_module.settings, "supabase_url", "https://example.supabase.co")
    monkeypatch.setattr(repo_module.settings, "supabase_key", "key")
    monkeypatch.setattr(repo_module.settings, "supabase_table", "custom_messages")
    monkeypatch.setattr(repo_module.settings, "bot_id", -5)
    monkeypatch.setattr(repo_module, "create_client", lambda url, key: FakeClient())

    repository = SupabaseMessageRepository()

    assert repository.messages_table == "custom_messages"
    assert repository.bot_id == -5
