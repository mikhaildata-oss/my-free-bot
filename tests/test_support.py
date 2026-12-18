"""Тесты вспомогательных сценариев: скрипт вебхука, диагностика окружения, события домена."""

import sys
from types import SimpleNamespace

import pytest

import scripts.set_webhook as set_webhook
from core.config import settings
from domain.entities import Message
from domain.events import AIResponseGenerated, UserMessageReceived
from infrastructure.ai.resilient_adapter import FallbackAIAdapter
from tests.fakes import FakeAI


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def json(self):
        return self.payload


class FakeClient:
    def __init__(self, recorder, payload=None):
        self.recorder = recorder
        self.payload = payload or {"ok": True, "description": "ok"}

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def get(self, url):
        self.recorder.append(("GET", url, None))
        return FakeResponse(self.payload)

    def post(self, url, json=None):
        self.recorder.append(("POST", url, json))
        return FakeResponse(self.payload)


@pytest.fixture
def webhook_env(monkeypatch):
    recorder: list = []
    monkeypatch.setattr(settings, "bot_token", "42:TEST")
    monkeypatch.setattr(settings, "telegram_webhook_secret", "s3cret")
    monkeypatch.setattr(
        set_webhook, "httpx", SimpleNamespace(Client=lambda timeout: FakeClient(recorder))
    )
    return recorder


def test_set_webhook_registers_public_url(monkeypatch, webhook_env):
    monkeypatch.setattr(sys, "argv", ["set_webhook", "https://bot.onrender.com/"])

    set_webhook.main()

    method, url, payload = webhook_env[-1]
    assert url.endswith("/setWebhook")
    assert payload["url"] == "https://bot.onrender.com/webhook"
    assert payload["allowed_updates"] == ["message", "callback_query"]
    assert payload["secret_token"] == "s3cret"


def test_set_webhook_omits_secret_when_not_configured(monkeypatch, webhook_env):
    monkeypatch.setattr(sys, "argv", ["set_webhook", "https://bot.onrender.com"])
    monkeypatch.setattr(settings, "telegram_webhook_secret", "")

    set_webhook.main()

    _, _, payload = webhook_env[-1]
    assert "secret_token" not in payload


def test_set_webhook_delete_and_info(monkeypatch, webhook_env):
    monkeypatch.setattr(sys, "argv", ["set_webhook", "--delete"])
    set_webhook.main()
    assert webhook_env[-1][1].endswith("/deleteWebhook")

    monkeypatch.setattr(sys, "argv", ["set_webhook", "--info"])
    set_webhook.main()
    assert webhook_env[-1][0] == "GET"
    assert webhook_env[-1][1].endswith("/getWebhookInfo")


def test_set_webhook_requires_url(monkeypatch, webhook_env):
    monkeypatch.setattr(sys, "argv", ["set_webhook"])
    with pytest.raises(SystemExit):
        set_webhook.main()


def test_set_webhook_requires_token(monkeypatch):
    monkeypatch.setattr(settings, "bot_token", "")
    with pytest.raises(SystemExit):
        set_webhook.main()


def test_debug_config_never_prints_secrets(monkeypatch, capsys):
    import debug_config

    monkeypatch.setattr(settings, "supabase_key", "super-secret-key-1234")
    monkeypatch.setattr(settings, "groq_api_key", "gsk_secret_value_9876")
    monkeypatch.setattr(settings, "bot_token", "42:AAAA-secret-token")

    debug_config.main()

    output = capsys.readouterr().out
    assert "super-secret-key-1234" not in output
    assert "gsk_secret_value_9876" not in output
    assert "AAAA-secret-token" not in output
    assert "…1234" in output  # видно только последние 4 символа


def test_domain_events_keep_entities():
    message = Message(user_id=1, text="привет")
    received = UserMessageReceived(message=message)
    generated = AIResponseGenerated(message_id="1", response_text="ответ")

    assert received.message.text == "привет"
    assert generated.response_text == "ответ"


@pytest.mark.asyncio
async def test_fallback_closes_all_providers():
    class ClosableAI(FakeAI):
        def __init__(self):
            super().__init__()
            self.closed = False

        async def aclose(self):
            self.closed = True

    primary, secondary = ClosableAI(), ClosableAI()
    await FallbackAIAdapter(primary, secondary).aclose()

    assert primary.closed and secondary.closed


def test_fallback_model_name_shows_chain():
    adapter = FallbackAIAdapter(FakeAI(model="groq:gpt-oss-20b"), FakeAI(model="ollama:llama3"))

    assert adapter.get_model_name() == "groq:gpt-oss-20b → ollama:llama3"
