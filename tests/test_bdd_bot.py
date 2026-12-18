"""Шаги BDD-сценариев: собирают приложение с фейковым Telegram и фейковыми портами.

Проверяется весь путь транспорта: HTTP /webhook → aiogram Dispatcher → use case →
фейковый AI → фейковое хранилище → исходящее сообщение в перехваченную сессию.
"""

from dataclasses import dataclass, field

import pytest
from aiogram import Bot, Dispatcher
from fastapi.testclient import TestClient
from pytest_bdd import given, parsers, scenarios, then, when

from adapters.telegram.handlers import build_router
from application.services import ApplicationServices
from core.config import settings
from infrastructure.ai.resilient_adapter import FallbackAIAdapter
from infrastructure.cache import QuestionCache
from infrastructure.middleware import ThrottlingMiddleware
from infrastructure.rate_limit import (
    GlobalBudgetLimiter,
    SlidingWindowRateLimiter,
    UpdateDedupCache,
)
from main import app, state
from tests.fakes import FakeAI, FakeRepo, FakeSession

scenarios("features/bot.feature")

SECRET = "s3cret"
CHAT_ID = 777
USER_ID = 777


@dataclass
class World:
    ai: FakeAI = field(default_factory=FakeAI)
    repo: FakeRepo = field(default_factory=FakeRepo)
    session: FakeSession = field(default_factory=FakeSession)
    limiter: SlidingWindowRateLimiter = field(
        default_factory=lambda: SlidingWindowRateLimiter(per_minute=100, per_day=100)
    )
    budget: GlobalBudgetLimiter = field(
        default_factory=lambda: GlobalBudgetLimiter(per_minute=100, per_day=100)
    )
    dedup: UpdateDedupCache = field(default_factory=UpdateDedupCache)
    cache: QuestionCache = field(
        default_factory=lambda: QuestionCache(ttl_seconds=600, max_items=50)
    )
    client: TestClient = field(default_factory=lambda: TestClient(app))
    responses: list = field(default_factory=list)
    no_services: bool = False
    bot: Bot | None = None
    dp: Dispatcher | None = None

    @property
    def services(self) -> ApplicationServices | None:
        if self.no_services:
            return None
        return ApplicationServices(FallbackAIAdapter(self.ai), self.repo, self.cache)

    def rebuild(self) -> None:
        """Пересобирает транспорт под текущие фейки и публикует состояние в main.state."""
        self.bot = Bot(token="42:TEST", session=self.session)
        self.dp = Dispatcher()
        self.dp.update.outer_middleware(
            ThrottlingMiddleware(limiter=self.limiter, budget=self.budget)
        )
        self.dp.include_router(build_router(self.services))

        state.ai = self.ai
        state.repo = self.repo
        state.services = self.services
        state.bot = self.bot
        state.dp = self.dp
        state.limiter = self.limiter
        state.budget = self.budget
        state.dedup = self.dedup

    def post_callback(self, update_id: int, data: str):
        self.rebuild()
        payload = {
            "update_id": update_id,
            "callback_query": {
                "id": str(update_id),
                "from": {"id": USER_ID, "is_bot": False, "first_name": "Тест"},
                "chat_instance": "1",
                "data": data,
                "message": {
                    "message_id": update_id,
                    "date": 0,
                    "chat": {"id": CHAT_ID, "type": "private"},
                },
            },
        }
        response = self.client.post(
            "/webhook",
            json=payload,
            headers={"X-Telegram-Bot-Api-Secret-Token": SECRET},
        )
        self.responses.append(response)
        return response

    def post(self, update_id: int, text: str, secret: str = SECRET):
        self.rebuild()
        payload = {
            "update_id": update_id,
            "message": {
                "message_id": update_id,
                "date": 0,
                "chat": {"id": CHAT_ID, "type": "private"},
                "from": {"id": USER_ID, "is_bot": False, "first_name": "Тест"},
                "text": text,
            },
        }
        headers = {"X-Telegram-Bot-Api-Secret-Token": secret} if secret else {}
        response = self.client.post("/webhook", json=payload, headers=headers)
        self.responses.append(response)
        return response

    def last_sent(self) -> str:
        texts = self.session.sent_texts()
        return texts[-1] if texts else ""


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setattr(settings, "telegram_webhook_secret", SECRET)
    world = World()
    world.rebuild()
    yield world
    state.bot = None
    state.dp = None


# --- Дано ---


@given("работающие AI и хранилище")
def _working_ai_and_storage(world: World):
    world.ai = FakeAI()
    world.repo = FakeRepo()


@given(parsers.parse('запущен бот с секретом "{secret}"'))
def _bot_with_secret(world: World, secret: str):
    settings.telegram_webhook_secret = secret
    world.rebuild()


@given(parsers.parse("лимит {per_minute:d} сообщение в минуту"))
def _minute_limit(world: World, per_minute: int):
    world.limiter = SlidingWindowRateLimiter(per_minute=per_minute, per_day=1000)


@given(parsers.parse("лимит бота {per_day:d} вызов AI в сутки"))
def _daily_budget(world: World, per_day: int):
    world.budget = GlobalBudgetLimiter(per_minute=1000, per_day=per_day)


@given("AI всегда падает")
def _failing_ai(world: World):
    world.ai = FakeAI(fail=True)


@given("в хранилище уже есть 2 записи пользователя")
def _existing_rows(world: World):
    world.repo.rows.extend(
        [
            {"sender_id": USER_ID, "username": "Тест", "text": "a", "ai_response": "b"},
            {"sender_id": USER_ID, "username": "Тест", "text": "c", "ai_response": "d"},
        ]
    )


@given("хранилище недоступно")
def _broken_storage(world: World):
    world.repo = FakeRepo(fail=True)


@given("бот запущен без AI")
def _no_services(world: World):
    world.no_services = True


@given("AI возвращает длинный ответ")
def _long_answer(world: World):
    world.ai = FakeAI(reply="а" * 9000)


# --- Когда ---


@when(parsers.parse('я отправляю сообщение "{text}" с update_id {update_id:d}'))
def _send_message(world: World, text: str, update_id: int):
    world.post(update_id=update_id, text=text)


@when(
    parsers.parse(
        'я отправляю сообщение "{text}" с update_id {update_id:d} и неверным секретом'
    )
)
def _send_with_wrong_secret(world: World, text: str, update_id: int):
    world.post(update_id=update_id, text=text, secret="not-a-secret")


@when(parsers.parse('я нажимаю кнопку "{data}" с update_id {update_id:d}'))
def _press_button(world: World, data: str, update_id: int):
    world.post_callback(update_id=update_id, data=data)


@when(parsers.parse("я повторно отправляю тот же update {update_id:d}"))
def _resend(world: World, update_id: int):
    world.post(update_id=update_id, text="привет")


# --- Тогда ---


@then(parsers.parse('бот отвечает "{expected}"'))
def _reply_equals(world: World, expected: str):
    assert world.last_sent() == expected


@then(parsers.parse('бот отвечает текстом, содержащим "{fragment}"'))
def _reply_contains(world: World, fragment: str):
    assert fragment in world.last_sent(), world.session.sent_texts()


@then(parsers.parse('в хранилище появляется запись с вопросом "{question}" и ответом "{answer}"'))
def _row_saved_with_answer(world: World, question: str, answer: str):
    assert world.repo.rows, "в хранилище нет записей"
    assert world.repo.rows[-1]["text"] == question
    assert world.repo.rows[-1]["ai_response"] == answer


@then(parsers.parse('в хранилище появляется запись с вопросом "{question}"'))
def _row_saved(world: World, question: str):
    assert world.repo.rows, "в хранилище нет записей"
    assert world.repo.rows[-1]["text"] == question


@then("в хранилище только одна запись")
def _exactly_one_row(world: World):
    assert len(world.repo.rows) == 1, world.repo.rows


@then("в хранилище нет записей")
def _no_rows(world: World):
    assert world.repo.rows == []


@then("в ответе есть кнопки")
def _has_keyboard(world: World):
    last = world.session.requests[-1]
    assert getattr(last, "reply_markup", None) is not None


@then(parsers.parse('AI получил историю с сообщением "{fragment}"'))
def _history_contains(world: World, fragment: str):
    contents = [item["content"] for item in world.ai.last_history]
    assert fragment in contents, contents


@then(parsers.parse("AI вызывался {times:d} раз"))
def _ai_calls(world: World, times: int):
    assert world.ai.calls == times, world.ai.calls


@then(parsers.parse("в хранилище {count:d} записи"))
def _rows_count(world: World, count: int):
    assert len(world.repo.rows) == count, world.repo.rows


@then("AI не вызывался")
def _ai_not_called(world: World):
    assert world.ai.calls == 0


@then("ответ не использует HTML-разметку")
def _no_html(world: World):
    from aiogram.client.default import Default

    last = world.session.requests[-1]
    parse_mode = getattr(last, "parse_mode", None)
    # aiogram подставляет sentinel Default('parse_mode'), если режим явно не задан
    assert parse_mode is None or isinstance(parse_mode, Default), parse_mode


@then("повторный ответ не отправлялся")
def _single_reply(world: World):
    assert len(world.session.sent_texts()) == 1, world.session.sent_texts()


@then(parsers.parse("бот отправляет {count:d} сообщения подряд"))
def _many_messages(world: World, count: int):
    sent = world.session.sent_texts()
    assert len(sent) == count, f"отправлено {len(sent)} сообщений: {[len(s) for s in sent]}"
    assert all(len(text) <= settings.telegram_message_limit for text in sent)


@then(parsers.parse("ответ сервера {status:d}"))
def _status(world: World, status: int):
    assert world.responses[-1].status_code == status
