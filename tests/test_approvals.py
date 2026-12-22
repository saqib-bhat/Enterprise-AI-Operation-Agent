"""Tests for the authenticated, non-executing approval workflow."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app.api.main import app
from app.approvals import store
from app.config import settings
from app.database.connection import get_session
from app.database.models import ApprovalRequest


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(settings, "approval_api_token", "test-reviewer-token")
    monkeypatch.setattr(settings, "approval_submit_token", "test-submitter-token")
    with get_session() as session, session.begin():
        session.execute(delete(ApprovalRequest))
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


def test_only_one_of_two_simultaneous_decisions_is_recorded(client):
    pending = proposal(client)

    def decide(reviewer):
        return store.decide_request(pending["id"], decision="approved", reviewer=reviewer, reason="Checked")

    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(decide, [f"manager-{number}" for number in range(8)]))

    recorded = [result for result in results if not result.get("conflict")]
    assert len(recorded) == 1
    assert store.get_request(pending["id"])["decided_by"] == recorded[0]["decided_by"]


def test_text_that_postgres_cannot_store_is_a_client_error(client):
    body = {"action_type": "purchase_order", "title": "bad\x00title", "payload": {}, "requested_by": "agent"}
    assert client.post("/approvals", headers=submit_auth(), json=body).status_code == 422
    assert client.get("/approvals/%00", headers=auth()).status_code == 422
    stored = client.post("/approvals", headers=submit_auth(), json={**body, "title": "ok", "payload": {"note": "a\x00b"}})
    assert stored.json()["payload"] == {"note": "a\x00b"}
