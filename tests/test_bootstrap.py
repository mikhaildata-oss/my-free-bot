"""Тесты composition root: как выбираются провайдеры и хранилище при старте."""

import pytest

import bootstrap
import infrastructure.db.supabase_repo as repo_module
from core.config import AIProvider
from infrastructure.ai.resilient_adapter import FallbackAIAdapter


@pytest.mark.asyncio
async def test_groq_is_primary_and_ollama_is_not_used_by_default(monkeypatch):
    monkeypatch.setattr(bootstrap.settings, "ai_provider", AIProvider.GROQ)
    monkeypatch.setattr(bootstrap.settings, "groq_api_key", "gsk-test")
    monkeypatch.setattr(bootstrap.settings, "ollama_host", "")

    adapter = bootstrap.init_ai_adapter()

    assert isinstance(adapter, FallbackAIAdapter)
    assert adapter.get_model_name().startswith("groq:")
    assert adapter.fallback is None
    await adapter.aclose()


@pytest.mark.asyncio
async def test_ollama_can_be_reserve_when_explicitly_configured(monkeypatch):
    monkeypatch.setattr(bootstrap.settings, "ai_provider", AIProvider.GROQ)
    monkeypatch.setattr(bootstrap.settings, "groq_api_key", "gsk-test")
    monkeypatch.setattr(bootstrap.settings, "ollama_host", "http://localhost:11434")
    monkeypatch.setattr(bootstrap.settings, "enable_ai_fallback", True)

    adapter = bootstrap.init_ai_adapter()

    assert "→ ollama:" in adapter.get_model_name()
    await adapter.aclose()


@pytest.mark.asyncio
async def test_ollama_provider_uses_groq_as_reserve(monkeypatch):
    monkeypatch.setattr(bootstrap.settings, "ai_provider", AIProvider.OLLAMA)
    monkeypatch.setattr(bootstrap.settings, "groq_api_key", "gsk-test")
    monkeypatch.setattr(bootstrap.settings, "enable_ai_fallback", True)

    adapter = bootstrap.init_ai_adapter()

    assert adapter.get_model_name().startswith("ollama:")
    assert "→ groq:" in adapter.get_model_name()
    await adapter.aclose()


def test_no_credentials_means_no_ai(monkeypatch):
    monkeypatch.setattr(bootstrap.settings, "ai_provider", AIProvider.GROQ)
    monkeypatch.setattr(bootstrap.settings, "groq_api_key", "")
    monkeypatch.setattr(bootstrap.settings, "ollama_host", "")

    assert bootstrap.init_ai_adapter() is None


@pytest.mark.asyncio
async def test_fallback_disabled_keeps_single_provider(monkeypatch):
    monkeypatch.setattr(bootstrap.settings, "ai_provider", AIProvider.GROQ)
    monkeypatch.setattr(bootstrap.settings, "groq_api_key", "gsk-test")
    monkeypatch.setattr(bootstrap.settings, "ollama_host", "http://localhost:11434")
    monkeypatch.setattr(bootstrap.settings, "enable_ai_fallback", False)

    adapter = bootstrap.init_ai_adapter()

    assert adapter.fallback is None
    await adapter.aclose()


def test_repo_is_none_without_supabase_credentials(monkeypatch):
    monkeypatch.setattr(bootstrap.settings, "supabase_url", "")
    monkeypatch.setattr(bootstrap.settings, "supabase_key", "")

    assert bootstrap.init_message_repo() is None


def test_repo_is_built_with_credentials(monkeypatch):
    monkeypatch.setattr(bootstrap.settings, "supabase_url", "https://example.supabase.co")
    monkeypatch.setattr(bootstrap.settings, "supabase_key", "key")
    monkeypatch.setattr(repo_module, "create_client", lambda url, key: object())

    repo = bootstrap.init_message_repo()

    assert repo is not None
    assert repo.client is not None
