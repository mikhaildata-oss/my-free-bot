"""Тесты AI-адаптеров: контракт порта и корректная обработка сбоев провайдеров.

Сеть не используется: Groq-клиент подменяется объектом-заглушкой,
Ollama — через httpx.MockTransport.
"""

import json
from types import SimpleNamespace

import httpx
import pytest

from core.prompts import SYSTEM_PROMPT
from domain.entities import Message
from domain.errors import AIUnavailableError
from infrastructure.ai.groq_adapter import GroqAdapter
from infrastructure.ai.ollama_adapter import OllamaAdapter


def _message(text: str = "привет") -> Message:
    return Message(user_id=1, text=text, username="tester")


class _FakeCompletions:
    def __init__(self, content: str | None = None, error: Exception | None = None):
        self.content = content
        self.error = error
        self.calls: list[dict] = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=self.content))]
        )


def _groq_with(content=None, error=None) -> tuple[GroqAdapter, _FakeCompletions]:
    adapter = GroqAdapter.__new__(GroqAdapter)  # без реального клиента и без ключа
    adapter.model = "openai/gpt-oss-20b"
    completions = _FakeCompletions(content=content, error=error)
    adapter.client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    return adapter, completions


def test_groq_requires_api_key(monkeypatch):
    from core.config import settings

    monkeypatch.setattr(settings, "groq_api_key", "")
    with pytest.raises(AIUnavailableError):
        GroqAdapter()


@pytest.mark.asyncio
async def test_groq_returns_model_answer():
    adapter, completions = _groq_with(content="  ответ модели  ")

    assert await adapter.generate_response(_message()) == "ответ модели"
    assert completions.calls[0]["model"] == "openai/gpt-oss-20b"


@pytest.mark.asyncio
async def test_groq_sends_system_prompt_and_history():
    adapter, completions = _groq_with(content="ok")

    await adapter.generate_response(
        _message("вопрос"),
        history=[{"role": "user", "content": "старое"}, {"role": "assistant", "content": "ответ"}],
    )

    messages = completions.calls[0]["messages"]
    assert messages[0] == {"role": "system", "content": SYSTEM_PROMPT}
    assert messages[1]["content"] == "старое"
    assert messages[-1] == {"role": "user", "content": "вопрос"}


@pytest.mark.asyncio
async def test_groq_maps_provider_error_to_domain_error():
    adapter, _ = _groq_with(error=RuntimeError("429 rate limit"))

    with pytest.raises(AIUnavailableError):
        await adapter.generate_response(_message())


@pytest.mark.asyncio
async def test_groq_treats_empty_answer_as_unavailable():
    adapter, _ = _groq_with(content="   ")

    with pytest.raises(AIUnavailableError):
        await adapter.generate_response(_message())


def _ollama(handler) -> OllamaAdapter:
    return OllamaAdapter(
        host="http://ollama.test",
        model="llama3.1:8b",
        transport=httpx.MockTransport(handler),
    )


@pytest.mark.asyncio
async def test_ollama_returns_answer_and_hits_chat_endpoint():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"message": {"content": "локальный ответ"}})

    answer = await _ollama(handler).generate_response(_message("привет"))

    assert answer == "локальный ответ"
    assert captured["url"] == "http://ollama.test/api/chat"
    assert captured["body"]["stream"] is False
    assert captured["body"]["messages"][-1]["content"] == "привет"


@pytest.mark.asyncio
async def test_ollama_http_error_becomes_domain_error():
    adapter = _ollama(lambda request: httpx.Response(500, json={"error": "boom"}))

    with pytest.raises(AIUnavailableError):
        await adapter.generate_response(_message())


@pytest.mark.asyncio
async def test_ollama_connection_error_becomes_domain_error():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    with pytest.raises(AIUnavailableError):
        await _ollama(handler).generate_response(_message())


def test_model_names_are_explicit_for_monitoring():
    adapter = OllamaAdapter(host="http://ollama.test", model="llama3.1:8b")
    assert adapter.get_model_name() == "ollama:llama3.1:8b"
