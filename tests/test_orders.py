"""Purchase orders from low stock to the purchasing service. Every scenario ends in one order or none, never two."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest
import requests
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.api.main import app
from app.config import settings
from app.database import repository
from app.database.connection import get_engine, get_session
from app.orders import chat, rules, store, worker

APPROVE = {"decision": "approved", "reason": "Needed"}
REJECT = {"decision": "rejected", "reason": "Not needed"}


def run(statement: str, **values) -> list[tuple]:
    with get_engine().begin() as connection:
        result = connection.execute(text(statement), values)
        return [tuple(row) for row in result] if result.returns_rows else []


@pytest.fixture(autouse=True)
def fresh_orders():
    """Start each test without orders and with the stock of the sample files."""
    run("ALTER TABLE order_events DISABLE TRIGGER USER")
    run("TRUNCATE purchase_orders, sandbox_orders CASCADE")
    run("ALTER TABLE order_events ENABLE TRIGGER USER")
    raw = Path("data/raw")
    with get_session() as session:
        repository.load_vendors_from_csv(raw / "vendors.csv", session)
        repository.load_stock_from_csv(raw / "stock.csv", session)
        repository.load_vendor_quotes_from_csv(raw / "vendor_quotes.csv", session)


@pytest.fixture(autouse=True)
def service(monkeypatch):
    """Send the worker's web requests to the sandbox in this process. `answers` can break the next ones."""
    client = TestClient(app)
    answers: list = []

    def post(url, json, headers, timeout):
        action = answers.pop(0) if answers else None
        if action == "unreachable":
            raise requests.ConnectionError
        if isinstance(action, int):
            reply = requests.Response()
            reply.status_code = action
            return reply
        reply = client.post(url.removeprefix("http://127.0.0.1:8000"), json=json, headers=headers)
        if action == "lost answer":
            raise requests.Timeout
        return reply

    monkeypatch.setattr(worker.requests, "post", post)
    return answers


@pytest.fixture
def requester(sign_in):
    return sign_in("requester")


@pytest.fixture
def approver(sign_in):
    return sign_in("approver")


def draft(client, warehouse="WH-B") -> list[dict]:
    reply = client.post("/orders/drafts", json={"warehouse": warehouse})
    assert reply.status_code == 201
    return reply.json()["orders"]


def pick(orders, product: str) -> dict:
    return next(order for order in orders if any(line["product_name"] == product for line in order["lines"]))


def decide(client, order, decision=APPROVE, **changes):
    return client.post(f"/orders/{order['id']}/decision", json={"version": order["version"], **decision, **changes})


def delete(client, order, **changes):
    return client.delete(f"/orders/{order['id']}", params={"version": order["version"], **changes})


def approved(requester, approver, product="Wiring Bundle") -> dict:
    order = pick(draft(requester), product)
    reply = decide(approver, order)
    assert reply.status_code == 200, reply.text
    return reply.json()


def send_all() -> None:
    """Work through the queue without waiting for the pauses between attempts."""
    for _ in range(20):
        run("UPDATE purchase_orders SET next_attempt_at = now() WHERE status = 'approved'")
        if not worker.send_next():
            return


def sandbox_orders() -> list[tuple]:
    return run("SELECT request_key FROM sandbox_orders")


def events(order_id: int) -> list[str]:
    return [event for (event,) in run("SELECT event FROM order_events WHERE order_id = :id ORDER BY id", id=order_id)]


# ---------- drafting ----------

def test_a_draft_brings_every_low_product_to_its_maximum(requester):
    low = {(p.product_id, p.warehouse): p for p in store.low_stock("anyone", "WH-B")}
    assert len(low) >= 5
    orders = draft(requester)
    lines = [line for order in orders for line in order["lines"]]
    assert {line["product_id"] for line in lines} == {product for product, _ in low}
    for order in orders:
        assert order["status"] == "pending" and order["warehouse"] == "WH-B"
        assert order["requested_by"] == "test-requester"
        assert order["total"] == pytest.approx(sum(line["cost"] for line in order["lines"]))
        for line in order["lines"]:
            assert line["on_hand"] <= line["reorder_point"]
            assert line["quantity"] == line["max_stock"] - line["on_hand"]
            assert line["expected_stock"] == line["max_stock"]


def test_a_draft_shows_demand_and_policy_sentences(requester):
    order = pick(draft(requester), "Industrial Motor")
    line = next(line for line in order["lines"] if line["product_name"] == "Industrial Motor")
    sold = run("SELECT SUM(quantity) FROM sales WHERE product_id = 'P007' "
               "AND date > CURRENT_DATE - 90 AND date <= CURRENT_DATE")
    assert line["units_sold_90_days"] == (sold[0][0] or 0)
    assert all(rule["quote"] and rule["page"] for rule in order["rules"])
    quotes = {rule["rule"]: rule["quote"] for rule in order["rules"]}
    # The limits in the code must be the ones in the documents.
    assert "$5,000" in quotes["Three vendor quotes above $5,000"]
    assert "3.5" in quotes["No orders to vendors rated below 3.5"]
    assert "expected stock position" in quotes["Approval record above $10,000"]


def test_drafting_twice_orders_nothing_twice(requester):
    assert draft(requester)
    assert draft(requester) == []


def test_two_people_drafting_at_the_same_moment_get_one_set_of_orders():
    with ThreadPoolExecutor(6) as pool:
        results = list(pool.map(lambda n: store.draft_low_stock(f"person-{n}"), range(6)))
    assert sum(bool(result["orders"]) for result in results) == 1
    lines = run("SELECT product_id, warehouse FROM order_lines JOIN purchase_orders ON id = order_id")
    assert len(lines) == len(set(lines)) == len([p for p in _all_low_before()])


def _all_low_before():
    return run("SELECT 1 FROM stock JOIN products USING (product_id) WHERE on_hand <= reorder_point")


def test_a_rejected_order_makes_room_for_a_new_draft(requester, approver):
    order = pick(draft(requester), "Wiring Bundle")
    assert decide(approver, order, REJECT).json()["status"] == "rejected"
    again = draft(requester)
    assert [line["product_id"] for order in again for line in order["lines"]] == \
        [line["product_id"] for line in order["lines"]]


def test_an_unknown_warehouse_is_refused(requester):
    assert requester.post("/orders/drafts", json={"warehouse": "WH-Z"}).status_code == 404


def test_a_product_without_a_usable_vendor_is_reported_and_not_ordered(requester):
    run("UPDATE vendors SET rating = 3.4 WHERE vendor_id IN (SELECT vendor_id FROM vendor_quotes WHERE product_id = 'P014')")
    reply = requester.post("/orders/drafts", json={"warehouse": "WH-A"}).json()
    assert "Wiring Bundle" in {item["product_name"] for item in reply["skipped"]}
    assert "Wiring Bundle" not in {line["product_name"] for order in reply["orders"] for line in order["lines"]}


# ---------- choosing a vendor ----------

def _quote(vendor, price, rating):
    return {"vendor_id": vendor, "unit_price": price, "rating": rating}


def test_the_vendor_is_not_chosen_on_price_alone():
    quotes = rules.assess_quotes([
        _quote("V1", "9.00", 3.4), _quote("V2", "10.00", 3.9), _quote("V3", "10.50", 4.8), _quote("V4", "10.51", 5.0)])
    # V1 is rated too low, V4 is more than 5% above the lowest usable price, V3 beats V2 on rating.
    assert rules.choose_vendor(quotes)["vendor_id"] == "V3"
    assert rules.choose_vendor(rules.assess_quotes([_quote("V1", "9.00", 3.4), _quote("V2", "9.00", None)])) is None


@pytest.mark.parametrize("total, quotes, met", [
    ("5000.00", 1, True), ("5000.01", 2, False), ("5000.01", 3, True), ("20000", 2, False)])
def test_the_three_quote_rule_starts_above_5000(total, quotes, met):
    checked = {rule["rule"]: rule for rule in rules.check(Decimal(total), [quotes, 4])}
    assert checked["Three vendor quotes above $5,000"]["met"] is met
    assert checked["Approval record above $10,000"]["applies"] is (Decimal(total) > 10000)


# ---------- changing and deciding ----------

def test_an_order_without_enough_quotes_cannot_be_approved_until_it_is_smaller(requester, approver):
    order = pick(draft(requester), "Assembly Frame")
    assert order["total"] > 5000
    refused = decide(approver, order)
    assert refused.status_code == 409 and "Three vendor quotes" in refused.json()["detail"]
    smaller = {line["product_id"]: 10 if line["product_id"] == "P022" else 0 for line in order["lines"]}
    changed = requester.patch(f"/orders/{order['id']}", json={"version": 1, "quantities": smaller}).json()
    assert changed["total"] < 5000
    assert decide(approver, changed).status_code == 200


def test_an_edit_makes_the_version_the_approver_saw_invalid(requester, approver):
    seen = pick(draft(requester), "Wiring Bundle")
    changed = requester.patch(f"/orders/{seen['id']}", json={"version": 1, "quantities": {"P014": 50}})
    assert changed.json()["version"] == 2
    stale = decide(approver, seen)
    assert stale.status_code == 409 and "changed after you opened it" in stale.json()["detail"]
    assert decide(approver, changed.json()).status_code == 200


def test_an_order_cannot_be_edited_after_approval(requester, approver):
    order = approved(requester, approver)
    reply = requester.patch(f"/orders/{order['id']}", json={"version": order["version"], "quantities": {"P014": 1}})
    assert reply.status_code == 409
    send_all()
    assert run("SELECT body -> 'lines' -> 0 ->> 'quantity' FROM sandbox_orders") == [
        (str(order["lines"][0]["quantity"]),)]


def test_edits_stay_within_the_limits(requester, sign_in):
    order = pick(draft(requester), "Wiring Bundle")
    quantity = next(line["quantity"] for line in order["lines"] if line["product_id"] == "P014")

    def edit(client, quantities, version=1):
        return client.patch(f"/orders/{order['id']}", json={"version": version, "quantities": quantities}).status_code

    assert edit(requester, {"P014": quantity + 1}) == 422
    assert edit(requester, {"P001": 5}) == 422
    assert edit(requester, {"P014": -1}) == 422
    assert edit(requester, {line["product_id"]: 0 for line in order["lines"]}) == 422
    assert edit(requester, {"P014": 5}, version=9) == 409
    assert edit(sign_in("admin"), {"P014": 5}) == 403
    assert store.get_order(order["id"], "anyone")["version"] == 1


def test_approving_twice_gives_one_order(requester, approver, sign_in):
    order = approved(requester, approver)
    assert decide(approver, order).status_code == 409
    assert decide(sign_in("admin"), order, REJECT).status_code == 409
    send_all()
    assert len(sandbox_orders()) == 1


def test_of_many_decisions_at_the_same_moment_one_counts(requester):
    order = pick(draft(requester), "Wiring Bundle")

    def attempt(number):
        try:
            return store.decide_order(order["id"], f"person-{number}", 1, "approved", "ok")["decided_by"]
        except store.OrderError as error:
            return error.status

    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(attempt, range(8)))
    assert results.count(409) == 7
    assert events(order["id"]) == ["drafted", "approved"]


def test_nobody_can_decide_their_own_order(sign_in):
    admin = sign_in("admin")
    order = pick(draft(admin), "Wiring Bundle")
    for decision in (APPROVE, REJECT):
        assert decide(admin, order, decision).status_code == 403
    assert decide(sign_in("admin", "test-admin-2"), order).status_code == 200
    with pytest.raises(IntegrityError, match="not_own"):
        run("UPDATE purchase_orders SET decided_by = requested_by WHERE id = :id", id=order["id"])


def test_names_come_from_the_session_and_a_reason_is_needed(requester, approver):
    order = pick(draft(requester), "Wiring Bundle")
    assert decide(approver, order, reason="  ").status_code == 422
    assert decide(approver, order, reason="a\x00b").status_code == 422
    assert decide(approver, order, user="the-boss", decided_by="the-boss").json()["decided_by"] == "test-approver"


def test_a_requester_sees_only_their_own_orders(sign_in, requester, approver):
    mine = draft(requester)
    other = sign_in("requester", "test-requester-2")
    assert other.get("/orders").json()["items"] == []
    assert other.get(f"/orders/{mine[0]['id']}").status_code == 404
    assert len(requester.get("/orders").json()["items"]) == len(approver.get("/orders").json()["items"]) == len(mine)
    assert approver.get("/orders?status=created").json()["items"] == []
    assert approver.get("/orders/999999").status_code == 404


# ---------- deleting ----------

@pytest.mark.parametrize("role", ["requester", "approver", "admin"])
def test_a_deleted_draft_is_gone_but_stays_in_the_log(sign_in, requester, role):
    order, *others = draft(requester)
    client = requester if role == "requester" else sign_in(role)
    assert delete(client, order).status_code == 204
    assert client.get(f"/orders/{order['id']}").status_code == 404
    assert {item["id"] for item in client.get("/orders").json()["items"]} == {item["id"] for item in others}
    assert client.get("/orders?status=decided").json()["items"] == []
    assert delete(client, order).status_code == 404
    assert decide(sign_in("approver"), order).status_code == 404
    log = run("SELECT actor, event FROM order_events WHERE order_id = :id ORDER BY id", id=order["id"])
    assert log == [("test-requester", "drafted"), (f"test-{role}", "deleted")]
    # Its stock no longer counts as on order, so the same lines can be drafted again.
    again, = draft(requester)
    assert again["lines"] == order["lines"]


def test_only_an_open_draft_that_was_not_changed_can_be_deleted(sign_in, requester, approver):
    order = pick(draft(requester), "Wiring Bundle")
    assert delete(sign_in("requester", "test-requester-2"), order).status_code == 404
    assert delete(approver, order, version=order["version"] + 1).status_code == 409
    assert decide(approver, order).status_code == 200
    assert delete(requester, order).status_code == 409
    assert requester.get(f"/orders/{order['id']}").json()["status"] == "approved"


def test_the_schedule_does_not_bring_back_a_deleted_draft(approver):
    order, *_ = store.draft_low_stock(store.SCHEDULE)["orders"]
    assert delete(approver, order).status_code == 204
    assert store.draft_low_stock(store.SCHEDULE)["orders"] == []


# ---------- sending ----------

def test_the_history_shows_who_decided_what_with_the_latest_first(sign_in, requester, approver):
    first, second, *waiting = draft(requester)
    assert waiting
    assert decide(approver, second, {"decision": "rejected", "reason": "Too early"}).status_code == 200
    assert decide(sign_in("approver", "aqib"), pick(draft(requester, "WH-A") + waiting + [first], "Wiring Bundle")).status_code == 200
    items = requester.get("/orders?status=decided").json()["items"]
    assert [(item["decided_by"], item["decision_reason"]) for item in items] == [
        ("aqib", APPROVE["reason"]), ("test-approver", "Too early")]
    assert all(item["decided_at"] for item in items)


def test_demo_visitors_and_real_users_never_meet(sign_in, requester, approver):
    real = {"requester": requester, "approver": approver, "admin": sign_in("admin")}
    demo = {role: sign_in(role, f"demo-test-{role}") for role in ("requester", "approver")}
    # Both sides find the same stock low, because an order of one side does not count for the other.
    own, theirs = draft(requester), draft(demo["requester"])
    assert [line["quantity"] for order in own for line in order["lines"]] == [
        line["quantity"] for order in theirs for line in order["lines"]]

    for clients, mine, other in ((real, own, theirs), (demo, theirs, own)):
        for role, client in clients.items():
            listed = {order["id"] for order in client.get("/orders").json()["items"]}
            assert listed == {order["id"] for order in mine}
            assert client.get(f"/orders/{other[0]['id']}").status_code == 404
        assert decide(clients["approver"], other[0]).status_code == 404
        change = {"version": 1, "quantities": {other[0]["lines"][0]["product_id"]: 1}}
        assert clients["requester"].patch(f"/orders/{other[0]['id']}", json=change).status_code == 404
        assert clients["approver"].post(f"/orders/{other[0]['id']}/retry").status_code == 404
        assert all(delete(client, other[0]).status_code == 404 for client in clients.values())

    # The stock check before sending counts one side only, or the second order would be cancelled.
    first, second = pick(own, "Wiring Bundle"), pick(theirs, "Wiring Bundle")
    assert decide(approver, first).status_code == decide(demo["approver"], second).status_code == 200
    send_all()
    assert store.get_order(first["id"], "anyone")["status"] == "created"
    assert store.get_order(second["id"], "demo-test-approver")["status"] == "created"


def test_an_approved_order_is_created_once_with_a_full_history(requester, approver):
    order = approved(requester, approver)
    send_all()
    send_all()
    done = approver.get(f"/orders/{order['id']}").json()
    assert done["status"] == "created" and done["order_number"].startswith("SBX-")
    assert [event["event"] for event in done["events"]] == ["drafted", "approved", "sent", "created"]
    assert [event["actor"] for event in done["events"]][:2] == ["test-requester", "test-approver"]
    assert len(sandbox_orders()) == 1


def test_pending_and_rejected_orders_are_never_sent(requester, approver):
    decide(approver, pick(draft(requester), "Wiring Bundle"), REJECT)
    send_all()
    assert sandbox_orders() == []


def test_a_lost_answer_and_a_retry_give_one_order(requester, approver, service):
    service.append("lost answer")
    order = approved(requester, approver)
    assert worker.send_next()
    waiting = store.get_order(order["id"], "anyone")
    assert waiting["status"] == "approved" and "did not answer in time" in waiting["note"]
    assert worker.send_next() is False  # it waits before the next attempt
    send_all()
    done = store.get_order(order["id"], "anyone")
    assert done["status"] == "created" and done["note"] is None
    assert events(order["id"]) == ["drafted", "approved", "sent", "attempt_failed", "sent", "created"]
    assert len(sandbox_orders()) == 1


def test_a_lost_answer_is_settled_even_if_the_stock_changed_meanwhile(requester, approver, service):
    service.append("lost answer")
    order = approved(requester, approver)
    worker.send_next()
    run("UPDATE stock SET on_hand = 190 WHERE product_id = 'P014'")
    send_all()
    # The vendor has the order already, so calling it cancelled would be wrong.
    assert store.get_order(order["id"], "anyone")["status"] == "created"


def test_a_crash_after_sending_gives_one_order(requester, approver, monkeypatch):
    order = approved(requester, approver)
    with monkeypatch.context() as patch:
        patch.setattr(worker, "_finish", lambda *result: (_ for _ in ()).throw(KeyboardInterrupt))
        with pytest.raises(KeyboardInterrupt):
            worker.send_next()
    assert worker.send_next() is False  # the claim holds for a minute
    send_all()
    assert store.get_order(order["id"], "anyone")["status"] == "created"
    assert len(sandbox_orders()) == 1


def test_two_workers_send_an_order_once(requester, approver):
    order = approved(requester, approver)
    with ThreadPoolExecutor(6) as pool:
        assert list(pool.map(lambda _: worker.send_next(), range(6))).count(True) == 1
    assert events(order["id"]).count("sent") == 1
    assert len(sandbox_orders()) == 1


def test_an_order_fails_after_five_attempts_and_can_be_sent_again(requester, approver, service):
    service.extend(["unreachable", 500, 503, 429, "lost answer"])
    order = approved(requester, approver)
    send_all()
    assert store.get_order(order["id"], "anyone")["status"] == "failed"
    # It may have reached the vendor, so the stock still counts as on order.
    assert draft(requester) == []
    assert requester.post(f"/orders/{order['id']}/retry").status_code == 403
    assert approver.post(f"/orders/{order['id']}/retry").json()["status"] == "approved"
    assert approver.post(f"/orders/{order['id']}/retry").status_code == 409
    send_all()
    assert store.get_order(order["id"], "anyone")["status"] == "created"
    assert len(sandbox_orders()) == 1


def test_a_refused_order_is_not_repeated(requester, approver, service):
    service.append(422)
    order = approved(requester, approver)
    send_all()
    failed = store.get_order(order["id"], "anyone")
    assert failed["status"] == "failed" and "422" in failed["note"]
    assert events(order["id"]).count("sent") == 1


@pytest.mark.parametrize("change, reason", [
    ("UPDATE stock SET on_hand = 190 WHERE product_id = 'P014' AND warehouse = 'WH-B'", "no longer low"),
    ("UPDATE stock SET on_hand = on_hand + 1 WHERE product_id = 'P014' AND warehouse = 'WH-B'", "exceed its maximum"),
    ("UPDATE vendors SET rating = 3.4 WHERE vendor_id = (SELECT vendor_id FROM purchase_orders WHERE status = 'approved')",
     "rated below 3.5"),
])
def test_an_order_that_no_longer_fits_is_cancelled(requester, approver, change, reason):
    order = approved(requester, approver)
    run(change)
    send_all()
    cancelled = store.get_order(order["id"], "anyone")
    assert cancelled["status"] == "cancelled" and reason in cancelled["note"]
    assert sandbox_orders() == []


# ---------- audit log, sandbox and schedule ----------

@pytest.mark.parametrize("statement", [
    "UPDATE order_events SET actor = 'someone'", "DELETE FROM order_events", "TRUNCATE order_events"])
def test_the_audit_log_can_only_be_added_to(requester, statement):
    draft(requester)
    with pytest.raises(DBAPIError, match="only be added to"):
        run(statement)


def test_the_sandbox_checks_the_key_the_total_and_reused_keys():
    client = TestClient(app)
    body = {"vendor_id": "V1", "warehouse": "WH-A", "total": "20.00",
            "lines": [{"product_id": "P1", "quantity": 2, "unit_price": "10.00"}]}
    headers = {"Authorization": f"Bearer {settings.purchasing_api_key}", "Idempotency-Key": "key-00001"}

    def post(changes=None, **replaced):
        return client.post("/sandbox/orders", json={**body, **(changes or {})}, headers={**headers, **replaced})

    assert post(Authorization="Bearer wrong").status_code == 401
    assert post({"total": "21.00"}).status_code == 422
    first, second = post(), post()
    assert (first.status_code, second.status_code) == (201, 200)
    assert first.json() == second.json()
    assert post({"warehouse": "WH-B"}).status_code == 409
    assert len(sandbox_orders()) == 1


def test_the_schedule_drafts_once_per_period_and_respects_a_rejection(visitor, approver, monkeypatch):
    visitor()
    worker.check_stock_if_due()
    assert store.list_orders("anyone") == []  # off by default
    monkeypatch.setattr(settings, "low_stock_check_hours", 24)
    worker.check_stock_if_due()
    orders = store.list_orders("anyone")
    assert orders and {order["requested_by"] for order in orders} == {store.SCHEDULE}
    assert decide(approver, orders[0], REJECT).status_code == 200
    assert store.draft_low_stock(store.SCHEDULE)["orders"] == []
    assert store.draft_low_stock("person")["orders"]


# ---------- chat ----------

def ask(client, question):
    reply = client.post("/chat", json={"query": question})
    assert reply.status_code == 200
    return reply.json()


def test_chat_drafts_orders_for_a_requester(requester):
    reply = ask(requester, "Reorder anything low in WH-B")
    orders = store.list_orders("test-requester", own_only=True)
    assert sorted(reply["order_ids"]) == sorted(order["id"] for order in orders) != []
    for order in orders:
        assert f"**Order {order['id']}**" in reply["answer"] and f"${order['total']:,.2f}" in reply["answer"]
    assert "Nothing is ordered until someone else approves it" in reply["answer"]
    assert reply["evidence"][0]["rows"] and reply["evidence"][1]["excerpt"]
    assert "Nothing needs an order" in ask(requester, "Reorder anything low in WH-B")["answer"]


def test_chat_shows_low_stock_to_everyone_but_drafts_only_for_requesters(sign_in):
    viewer = sign_in("viewer")
    low = len(store.low_stock("anyone", "WH-B"))
    assert f"{low} products at or below" in ask(viewer, "What is low in WH-B?")["answer"]
    reply = ask(viewer, "Reorder anything low in WH-B")
    assert "Your role cannot request orders" in reply["answer"] and reply["order_ids"] == []
    assert store.list_orders("anyone") == []
    unknown = ask(viewer, "What is low in WH-Z?")
    assert "no warehouse WH-Z" in unknown["answer"] and unknown["verification"]["ok"] is False


@pytest.mark.parametrize("message, expected", [
    ("Reorder anything low in WH-B", (True, "WH-B")),
    ("Please restock all products that are running low in warehouse c.", (True, "WH-C")),
    ("reorder everything low in all warehouses", (True, None)),
    ("which products are running low?", (False, None)),
    ("Reorder anything low in WH-B except steel coil", None),
    ("Reorder anything low in WH-B and WH-C", None),
    ("Don't reorder anything low", None),
    ("Reorder steel coil", None),
    ("What is the inventory reorder policy?", None),
])
def test_only_a_fully_understood_message_starts_a_reorder(message, expected):
    found = chat.read(message)
    assert (found and (found.reorder, found.place)) == expected


def test_no_labelled_question_is_taken_for_a_stock_request():
    from app.evaluation.dataset import get_evaluation_dataset
    assert [case.question for case in get_evaluation_dataset() if chat.read(case.question)] == []


def test_times_are_stored_with_their_time_zone(requester):
    assert datetime.fromisoformat(draft(requester)[0]["created_at"]).tzinfo is not None
