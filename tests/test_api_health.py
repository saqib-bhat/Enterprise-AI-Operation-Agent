"""Tests for the FastAPI health endpoint."""

from app.config import settings


def test_health_check(visitor):
    """Test that the health endpoint returns 200 and correct JSON."""
    response = visitor().get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_runtime_config_does_not_expose_secret(sign_in, monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "mock")
    monkeypatch.setattr(settings, "groq_api_key", None)
    import app.llm.factory as factory
    factory._provider_instance = None

    response = sign_in("admin").get("/config")

    assert response.status_code == 200
    data = response.json()
    assert data["provider"] == "mock"
    assert data["provider_class"] == "MockProvider"
    assert data["groq_api_key_configured"] is False
    assert "groq_api_key" not in data
