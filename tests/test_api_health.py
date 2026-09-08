"""Tests for the FastAPI health endpoint."""

from fastapi.testclient import TestClient

from app.api.main import app
from app.config import settings

client = TestClient(app)


def test_health_check():
    """Test that the health endpoint returns 200 and correct JSON."""
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_runtime_config_does_not_expose_secret(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "mock")
    monkeypatch.setattr(settings, "groq_api_key", None)
    import app.llm.factory as factory
    factory._provider_instance = None

    response = client.get("/config")

    assert response.status_code == 200
    data = response.json()
    assert data["provider"] == "mock"
    assert data["provider_class"] == "MockProvider"
    assert data["groq_api_key_configured"] is False
    assert "groq_api_key" not in data