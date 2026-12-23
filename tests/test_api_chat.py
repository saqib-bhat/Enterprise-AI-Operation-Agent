"""Tests for the FastAPI chat endpoint."""

import pytest

from app.config import settings


@pytest.fixture
def client(sign_in):
    return sign_in("viewer")


def setup_mock_provider(monkeypatch):
    """Configure the LLM provider to use mock mode."""
    monkeypatch.setattr(settings, "llm_provider", "mock")
    # Reset factory cache
    import app.llm.factory as _f
    _f._provider_instance = None


def test_health_check(client):
    """Test that the health endpoint remains working."""
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_chat_success(client, monkeypatch):
    """Test successful chat request."""
    setup_mock_provider(monkeypatch)
    
    response = client.post("/chat", json={"query": "What was July revenue?"})
    
    assert response.status_code == 200
    data = response.json()
    
    # Verify response structure
    assert "query" in data
    assert "answer" in data
    assert "tools_used" in data
    assert "evidence" in data
    assert "verification" in data
    assert "errors" in data
    assert "latency" in data
    
    # Verify query is echoed back
    assert data["query"] == "What was July revenue?"
    
    # Verify answer is not empty
    assert isinstance(data["answer"], str)
    assert len(data["answer"]) > 0
    
    # Verify tools_used is a list
    assert isinstance(data["tools_used"], list)
    
    # Verify evidence is a list
    assert isinstance(data["evidence"], list)
    
    # Verify verification is a dict
    assert isinstance(data["verification"], dict)
    
    # Verify errors is a list
    assert isinstance(data["errors"], list)
    
    # Verify latency is a dict
    assert isinstance(data["latency"], dict)


def test_chat_missing_query(client, monkeypatch):
    """Test that missing query is rejected."""
    setup_mock_provider(monkeypatch)
    
    response = client.post("/chat", json={})
    
    assert response.status_code == 422  # Validation error


def test_chat_empty_query(client, monkeypatch):
    """Test that empty query is rejected."""
    setup_mock_provider(monkeypatch)
    
    response = client.post("/chat", json={"query": ""})
    
    assert response.status_code == 422  # Validation error


def test_chat_whitespace_query(client, monkeypatch):
    """Test that whitespace-only query is rejected."""
    setup_mock_provider(monkeypatch)
    
    # Test with spaces only
    response = client.post("/chat", json={"query": "   "})
    assert response.status_code == 422  # Validation error
    
    # Test with tabs and spaces
    response = client.post("/chat", json={"query": "\t  \n  "})
    assert response.status_code == 422  # Validation error


def test_chat_agent_error_handling(client, monkeypatch):
    """Test that agent errors are handled gracefully without exposing internals."""
    setup_mock_provider(monkeypatch)
    
    # This query should trigger SQL and potentially other tools
    response = client.post("/chat", json={"query": "What was July revenue?"})
    
    assert response.status_code == 200
    data = response.json()
    
    # Even if there are errors, the response should still be valid
    assert "errors" in data
    assert isinstance(data["errors"], list)
    
    # Verify no sensitive information is exposed
    response_text = response.text.lower()
    assert "traceback" not in response_text
    assert "exception" not in response_text
    assert "stack" not in response_text


def test_an_unreachable_database_is_an_error_and_not_a_wrong_answer(client, monkeypatch):
    monkeypatch.setattr(settings, "readonly_database_url", "postgresql+psycopg://a:b@127.0.0.1:1/none")
    response = client.post("/chat", json={"query": "Top 3 regions by revenue in 2025"})
    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error"}


def test_follow_up_uses_the_context_that_the_browser_sends_back(sign_in):
    client = sign_in("viewer")
    first = client.post("/chat", json={"query": "Revenue for Europe in July 2025"}).json()
    second = client.post("/chat", json={"query": "and for EMEA?", "context": first["context"]}).json()
    assert "$35,664.62" in second["answer"] and second["context"]["filters"] == {"region": ["EMEA"]}
    assert client.post("/chat", json={"query": "and for EMEA?"}).json()["context"] is None


@pytest.mark.parametrize("context", [
    {"metrics": ["password_hash"]}, {"metrics": ["revenue"], "filters": {"region; DROP TABLE sales": ["x"]}},
    {"metrics": ["revenue"], "filters": {"region": ["x"] * 101}}, {"metrics": ["revenue"], "sql": "SELECT 1"},
])
def test_a_made_up_context_is_rejected(sign_in, context):
    assert sign_in("viewer").post("/chat", json={"query": "and for EMEA?", "context": context}).status_code == 422
