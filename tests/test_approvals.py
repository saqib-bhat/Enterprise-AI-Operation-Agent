"""Tests for the approval workflow, which records decisions and does nothing else."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError

from app.approvals import store
from app.database.connection import get_session
from app.database.models import ApprovalRequest

ORDER = {"action_type": "inventory_replenishment", "title": "Restock product P-100",
         "payload": {"product_id": "P-100", "quantity": 25}}
APPROVE = {"decision": "approved", "reason": "Stockout risk confirmed"}


@pytest.fixture(autouse=True)
def no_requests():
    with get_session() as session, session.begin():
        session.execute(delete(ApprovalRequest))


@pytest.fixture
def requester(sign_in):
    return sign_in("requester")


@pytest.fixture
def approver(sign_in):
    return sign_in("approver")


def propose(client, **changes):
    response = client.post("/approvals", json={**ORDER, **changes})
    assert response.status_code == 201
    return response.json()


def test_request_is_persisted_and_can_be_approved_once(requester, approver):
    pending = propose(requester)
    assert pending["status"] == "pending"
    assert pending["payload"] == ORDER["payload"]
    assert pending["requested_by"] == "test-requester"
    assert pending["decided_at"] is None
    assert approver.get("/approvals").json()["items"] == [pending]
    assert approver.get(f"/approvals/{pending['id']}").json() == pending

    decided = approver.post(f"/approvals/{pending['id']}/decision", json=APPROVE)
    assert decided.status_code == 200
    assert decided.json()["status"] == "approved"
    assert decided.json()["decided_by"] == "test-approver"
    assert decided.json()["decision_reason"] == "Stockout risk confirmed"
    assert decided.json()["decided_at"]

    again = approver.post(f"/approvals/{pending['id']}/decision", json={"decision": "rejected", "reason": "No"})
    assert again.status_code == 409
    assert approver.get("/approvals?status=pending").json()["items"] == []


def test_names_come_from_the_session_and_not_from_the_request(requester, approver):
    pending = propose(requester, requested_by="someone-else")
    assert pending["requested_by"] == "test-requester"
    decided = approver.post(f"/approvals/{pending['id']}/decision", json={**APPROVE, "reviewer": "the-boss"})
    assert decided.json()["decided_by"] == "test-approver"


def test_nobody_can_decide_their_own_request(sign_in):
    admin, other = sign_in("admin"), sign_in("admin", "test-admin-2")
    pending = propose(admin)
    for decision in ("approved", "rejected"):
        own = admin.post(f"/approvals/{pending['id']}/decision", json={"decision": decision, "reason": "Mine"})
        assert own.status_code == 403
    assert store.get_request(pending["id"])["status"] == "pending"
    assert other.post(f"/approvals/{pending['id']}/decision", json=APPROVE).status_code == 200


def test_the_database_itself_refuses_a_self_approval(requester):
    pending = propose(requester)
    with pytest.raises(IntegrityError, match="not_own"), get_session() as session, session.begin():
        item = session.get(ApprovalRequest, pending["id"])
        item.status, item.decided_by = "approved", item.requested_by


def test_a_requester_sees_only_their_own_requests(sign_in, requester):
    mine, other = propose(requester), propose(sign_in("requester", "test-requester-2"))
    assert requester.get("/approvals").json()["items"] == [mine]
    assert requester.get(f"/approvals/{mine['id']}").status_code == 200
    assert requester.get(f"/approvals/{other['id']}").status_code == 404


def test_rejected_request_keeps_audit_and_unknown_id_is_404(requester, approver):
    pending = propose(requester)
    response = approver.post(
        f"/approvals/{pending['id']}/decision", json={"decision": "rejected", "reason": "Vendor quote missing"})
    assert response.status_code == 200
    assert response.json()["status"] == "rejected"
    assert response.json()["decision_reason"] == "Vendor quote missing"
    assert approver.get("/approvals/not-a-request").status_code == 404
    assert approver.post("/approvals/not-a-request/decision", json=APPROVE).status_code == 404


def test_invalid_proposal_and_decision_are_rejected(requester, approver):
    assert requester.post("/approvals", json={**ORDER, "action_type": "shell_command"}).status_code == 422
    pending = propose(requester)
    blank = approver.post(f"/approvals/{pending['id']}/decision", json={"decision": "approved", "reason": "   "})
    assert blank.status_code == 422
    assert store.get_request(pending["id"])["status"] == "pending"


def test_only_one_of_two_simultaneous_decisions_is_recorded(requester):
    pending = propose(requester)

    def decide(reviewer):
        return store.decide_request(pending["id"], decision="approved", reviewer=reviewer, reason="Checked")

    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(decide, [f"manager-{number}" for number in range(8)]))

    recorded = [result for result in results if not result.get("conflict")]
    assert len(recorded) == 1
    assert store.get_request(pending["id"])["decided_by"] == recorded[0]["decided_by"]


def test_text_that_postgres_cannot_store_is_a_client_error(requester):
    assert requester.post("/approvals", json={**ORDER, "title": "bad\x00title"}).status_code == 422
    assert requester.get("/approvals/%00").status_code == 422
    assert propose(requester, payload={"note": "a\x00b"})["payload"] == {"note": "a\x00b"}
