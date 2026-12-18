"""Смоук-тесты: приложение стартует без секретов и корректно отвечает на служебные запросы."""

from fastapi.testclient import TestClient

from main import app


def test_health_responds_without_credentials(monkeypatch):
    # Без ключей приложение обязано подняться в режиме degraded, а не упасть.
    with TestClient(app) as client:
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json()["status"] in {"healthy", "degraded"}


def test_health_supports_head():
    with TestClient(app) as client:
        assert client.head("/health").status_code == 200


def test_root_returns_service_info():
    with TestClient(app) as client:
        assert client.get("/").json()["service"] == "my-free-bot"


def test_webhook_rejects_foreign_secret(monkeypatch):
    from core.config import settings

    monkeypatch.setattr(settings, "telegram_webhook_secret", "s3cret")
    with TestClient(app) as client:
        response = client.post("/webhook", json={"update_id": 1})
        assert response.status_code == 403


def test_text_splitter_respects_limit():
    from adapters.telegram.utils import split_text

    chunks = split_text("a" * 9000, limit=4000)
    assert all(len(chunk) <= 4000 for chunk in chunks)
    assert "".join(chunks) == "a" * 9000


def test_rate_limiter_blocks_after_threshold():
    from infrastructure.rate_limit import SlidingWindowRateLimiter

    limiter = SlidingWindowRateLimiter(per_minute=2, per_day=10)
    assert limiter.check(1) == "ok"
    assert limiter.check(1) == "ok"
    assert limiter.check(1) == "minute"
