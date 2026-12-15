"""Tests for the authenticated, non-executing approval workflow."""

import pytest
from fastapi.testclient import TestClient

from app.api.main import app
from app.config import settings


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "approval_api_token", "test-reviewer-token")
    monkeypatch.setattr(settings, "approval_submit_token", "test-submitter-token")
    monkeypatch.setattr(
        settings, "approval_database_url", f"sqlite:///{tmp_path / 'approvals.db'}"
    )
    return TestClient(app)


def auth(token="test-reviewer-token"):
    return {"Authorization": f"Bearer {token}"}


def submit_auth():
    return auth("test-submitter-token")


def proposal(client):
    response = client.post(
        "/approvals",
        headers=submit_auth(),
        json={
            "action_type": "inventory_replenishment",
            "title": "Restock product P-100",
            "payload": {"product_id": "P-100", "quantity": 25},
            "requested_by": "operations-agent",
        },
    )
    assert response.status_code == 201
    return response.json()


def test_approval_api_requires_reviewer_token(client):
    assert client.get("/approvals").status_code == 401
    assert client.get("/approvals", headers=auth("wrong-token")).status_code == 401
    assert client.get("/approvals", headers=submit_auth()).status_code == 401
    assert client.post("/approvals", headers=auth(), json={
        "action_type": "purchase_order", "title": "Order", "payload": {}, "requested_by": "agent"
    }).status_code == 401


def test_approval_api_is_disabled_without_configured_token(client, monkeypatch):
    monkeypatch.setattr(settings, "approval_api_token", None)
    response = client.get("/approvals", headers=auth())
    assert response.status_code == 503
    assert "reviewer" in response.json()["detail"]
    monkeypatch.setattr(settings, "approval_submit_token", None)
    submission = client.post("/approvals", headers=submit_auth(), json={
        "action_type": "purchase_order", "title": "Order", "payload": {}, "requested_by": "agent"
    })
    assert submission.status_code == 503
    assert "APPROVAL_SUBMIT_TOKEN" in submission.json()["detail"]


def test_request_is_persisted_and_can_be_approved_once(client):
    pending = proposal(client)
    assert pending["status"] == "pending"
    assert pending["payload"] == {"product_id": "P-100", "quantity": 25}
    assert pending["decided_at"] is None

    assert client.get("/approvals", headers=auth()).json()["items"] == [pending]
    assert client.get(f"/approvals/{pending['id']}", headers=auth()).json() == pending

    decided = client.post(
        f"/approvals/{pending['id']}/decision",
        headers=auth(),
        json={"decision": "approved", "reviewer": "manager-1", "reason": "Stockout risk confirmed"},
    )
    assert decided.status_code == 200
    assert decided.json()["status"] == "approved"
    assert decided.json()["decided_by"] == "manager-1"
    assert decided.json()["decision_reason"] == "Stockout risk confirmed"
    assert decided.json()["decided_at"]
    assert "execution" not in decided.json()

    retry = client.post(
        f"/approvals/{pending['id']}/decision",
        headers=auth(),
        json={"decision": "rejected", "reviewer": "manager-2", "reason": "Changed mind"},
    )
    assert retry.status_code == 409
    assert client.get("/approvals?status=pending", headers=auth()).json()["items"] == []


def test_rejected_request_keeps_audit_and_unknown_id_is_404(client):
    pending = proposal(client)
    response = client.post(
        f"/approvals/{pending['id']}/decision",
        headers=auth(),
        json={"decision": "rejected", "reviewer": "manager-1", "reason": "Vendor quote missing"},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "rejected"
    assert response.json()["decision_reason"] == "Vendor quote missing"
    assert client.get("/approvals/not-a-request", headers=auth()).status_code == 404


def test_invalid_proposal_and_decision_are_rejected(client):
    invalid_payload = client.post(
        "/approvals", headers=submit_auth(), json={
            "action_type": "shell_command", "title": "Run command", "payload": {}, "requested_by": "agent"
        }
    )
    assert invalid_payload.status_code == 422

    pending = proposal(client)
    blank_reason = client.post(
        f"/approvals/{pending['id']}/decision", headers=auth(), json={
            "decision": "approved", "reviewer": "manager", "reason": "   "
        }
    )
    assert blank_reason.status_code == 422
    assert client.get(f"/approvals/{pending['id']}", headers=auth()).json()["status"] == "pending"