"""Tests for the request log, the dashboard figures, readiness and the demo reset."""

from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import text

from app import monitoring, readiness
from app.config import settings
from app.database.connection import get_engine
from app.llm import factory
from app.llm.providers import GroqProvider
from app.orders import reset

BROKEN = "postgresql+psycopg://a:b@127.0.0.1:1/none"
SECRET = "zanzibar"


def rows(query="SELECT * FROM request_log ORDER BY id"):
    with get_engine().connect() as connection:
        return [dict(row) for row in connection.execute(text(query)).mappings()]


@pytest.fixture(autouse=True)
def empty_log(monkeypatch):
    monkeypatch.setattr(factory, "_provider_instance", None)
    monkeypatch.setattr(settings, "llm_provider", "mock")
    monitoring._waiting.clear()
    with get_engine().begin() as connection:
        connection.execute(text("TRUNCATE request_log"))


def ask(client, question):
    reply = client.post("/chat", json={"query": question})
    monitoring.flush()
    return reply


def test_an_answered_question_records_its_steps_and_role(sign_in):
    reply = ask(sign_in("viewer"), "What was July revenue?")
    (row,) = rows()
    assert (row["method"], row["route"], row["status"], row["outcome"]) == ("POST", "/chat", 200, "ok")
    assert row["role"] == "viewer" and row["request_id"] == reply.headers["x-request-id"]
    assert {"understand", "sql", "verify", "write_answer"} <= set(row["steps"])
    assert 0 < row["steps"]["sql"] <= row["duration_ms"]
    assert row["error_type"] is None and row["cost_usd"] == 0
    assert set(reply.json()["latency"]) == set(row["steps"])


@pytest.mark.parametrize("question, reason", [
    ("What will revenue be next year?", "forecast"),
    (f"What was {SECRET} revenue?", "unclear_wording"),
])
def test_a_refusal_records_its_kind_and_not_the_question(sign_in, monkeypatch, question, reason):
    monkeypatch.setattr("app.rag.retrieval.retrieve", lambda query: {"success": True, "results": []})
    ask(sign_in("viewer"), question)
    (row,) = rows()
    assert (row["outcome"], row["reason"]) == ("refused", reason)
    assert SECRET not in str(row)


def test_a_failure_shows_type_step_and_line_but_no_text(sign_in, monkeypatch):
    def crash(state):
        raise RuntimeError(f"could not handle {SECRET}")

    monkeypatch.setattr("app.agent.evidence.collect_evidence", crash)
    reply = ask(sign_in("viewer"), "What was July revenue?")
    assert reply.status_code == 500 and reply.json() == {"detail": "Internal server error"}
    (row,) = rows()
    assert row["outcome"] == "error" and row["error_type"] == "RuntimeError" and row["error_step"] == "evidence"
    assert row["error_at"].startswith("app/agent/graph.py:")
    assert SECRET not in str(row)

    # The ID in the failed reply leads an admin to this row.
    found = sign_in("admin").get("/admin/requests", params={"request_id": reply.headers["x-request-id"]}).json()
    assert [item["error_step"] for item in found["items"]] == ["evidence"]


def test_a_failed_tool_counts_as_an_error_although_the_reply_is_200(sign_in, monkeypatch):
    monkeypatch.setattr("app.agent.graph.compile_sql", lambda spec: ("SELECT * FROM users", []))
    reply = ask(sign_in("viewer"), "What was July revenue?")
    (row,) = rows()
    assert reply.status_code == row["status"] == 200
    assert (row["outcome"], row["reason"], row["error_step"]) == ("error", "sql_failed", "sql")
    # The PostgreSQL code for "permission denied".
    assert row["error_type"] == "ProgrammingError 42501"


def test_an_unreachable_database_is_named_as_the_cause(sign_in, monkeypatch):
    monkeypatch.setattr(settings, "readonly_database_url", BROKEN)
    assert ask(sign_in("viewer"), "What was July revenue?").status_code == 500
    (row,) = rows()
    assert row["outcome"] == "error" and row["error_type"].endswith("after OperationalError")


def test_model_tokens_and_cost_are_recorded(sign_in, monkeypatch):
    monkeypatch.setattr(factory, "_provider_instance", GroqProvider(api_key="test-key-not-real", max_retries=0))
    monkeypatch.setattr("app.rag.retrieval.retrieve", lambda query: {"success": True, "results": []})
    answer = MagicMock(status_code=200)
    answer.json.return_value = {"choices": [{"message": {"content": '{"unsupported": ["x"], "metrics": []}'}}],
                                "usage": {"prompt_tokens": 1_000, "completion_tokens": 500}}
    with patch("requests.post", return_value=answer):
        ask(sign_in("viewer"), f"What was {SECRET} revenue?")
    (row,) = rows()
    assert (row["model_calls"], row["input_tokens"], row["output_tokens"]) == (1, 1_000, 500)
    assert float(row["cost_usd"]) == pytest.approx(
        (1_000 * settings.model_input_price + 500 * settings.model_output_price) / 1e6)
    assert "model" in row["steps"]


def test_a_model_failure_is_visible_while_the_user_gets_a_refusal(sign_in, monkeypatch):
    monkeypatch.setattr(factory, "_provider_instance", GroqProvider(api_key="test-key-not-real", max_retries=0))
    monkeypatch.setattr(settings, "model_calls_per_day", 0)
    monkeypatch.setattr("app.rag.retrieval.retrieve", lambda query: {"success": True, "results": []})
    ask(sign_in("viewer"), f"What was {SECRET} revenue?")
    (row,) = rows()
    assert (row["outcome"], row["error_type"], row["error_step"]) == ("refused", "ProviderError daily_limit", "model")


def test_only_known_routes_are_recorded_and_by_pattern(sign_in):
    client = sign_in("admin")
    for path in ("/orders/12345", "/health", "/admin/metrics", "/styles.css", f"/{SECRET}"):
        client.get(path)
    client.post("/chat", json={"query": ""})
    monitoring.flush()
    assert [(row["route"], row["outcome"]) for row in rows()] == [("/orders/{order_id}", "rejected"), ("/chat", "rejected")]


def test_rows_wait_while_the_database_is_away(sign_in, monkeypatch):
    sign_in("viewer").get("/me")
    with monkeypatch.context() as patched:
        patched.setattr(settings, "database_url", BROKEN)
        with pytest.raises(Exception):
            monitoring.flush()
    monitoring.flush()
    assert [row["route"] for row in rows()] == ["/me"]


def test_dashboard_figures(sign_in):
    with get_engine().begin() as connection:
        for duration, outcome, reason, cost in ((100, "ok", None, 0.001), (200, "ok", None, 0), (300, "refused", "forecast", 0),
                                                (4000, "error", None, 0)):
            connection.execute(text("""
                INSERT INTO request_log (request_id, at, method, route, status, outcome, reason, error_type, error_step,
                    duration_ms, steps, model_calls, input_tokens, output_tokens, cost_usd)
                VALUES ('x', now(), 'POST', '/chat', 200, :outcome, :reason, :error, 'sql', :duration,
                    '{"sql": 50}', 1, 10, 5, :cost)"""),
                {"duration": duration, "outcome": outcome, "reason": reason, "cost": cost,
                 "error": "Boom" if outcome == "error" else None})
    data = sign_in("admin").get("/admin/metrics").json()
    total = data["questions"]
    assert (total["requests"], total["ok"], total["refused"], total["errors"]) == (4, 2, 1, 1)
    assert total["median_ms"] == 250 and total["p95_ms"] == pytest.approx(3445)
    assert total["cost_usd"] == pytest.approx(0.001) and total["model_calls"] == 4
    assert sum(point["requests"] for point in data["timeline"]) == 4
    assert data["refusals"] == [{"reason": "forecast", "requests": 1}]
    assert [(item["error_type"], item["error_step"], item["requests"]) for item in data["errors"]] == [("Boom", "sql", 1)]
    assert data["steps"][0]["step"] == "sql"


# ---------- readiness ----------

def test_ready_names_the_part_that_is_down(visitor, monkeypatch):
    client = visitor()
    monkeypatch.setattr("app.readiness.retrieve", lambda query: {"success": True, "results": [1]})
    reply = client.get("/ready")
    assert reply.status_code == 200 and reply.json() == {"status": "ready", "checks": {"database": True, "search": True}}

    monkeypatch.setattr(readiness, "_newest_version", lambda: "9999")
    assert client.get("/ready").json()["checks"] == {"database": False, "search": True}
    monkeypatch.undo()
    monkeypatch.setattr("app.readiness.retrieve", lambda query: {"success": False, "error": "x"})
    monkeypatch.setattr(settings, "database_url", BROKEN)
    reply = client.get("/ready")
    assert reply.status_code == 503 and reply.json()["checks"] == {"database": False, "search": False}


# ---------- demo reset ----------

def test_demo_reset_clears_orders_restores_stock_and_keeps_the_audit_log_closed(sign_in, monkeypatch):
    client = sign_in("requester", "demo-requester")
    assert client.post("/orders/drafts", json={"warehouse": "WH-A"}).json()["orders"]
    first = rows("SELECT product_id, warehouse, on_hand FROM stock ORDER BY 1, 2")
    with get_engine().begin() as connection:
        connection.execute(text("UPDATE stock SET on_hand = on_hand + 7"))

    monkeypatch.setattr(settings, "demo_reset", False)
    reset.reset_demo_if_due()
    assert rows("SELECT count(*) AS n FROM purchase_orders") != [{"n": 0}]

    monkeypatch.setattr(settings, "demo_reset", True)
    reset.reset_demo_if_due()
    assert rows("SELECT count(*) AS n FROM purchase_orders") == rows("SELECT count(*) AS n FROM order_events") == [{"n": 0}]
    assert rows("SELECT product_id, warehouse, on_hand FROM stock ORDER BY 1, 2") == first
    assert rows("SELECT tgenabled FROM pg_trigger WHERE tgname = 'order_events_append_only'") == [{"tgenabled": "O"}]

    # Once a day only.
    assert client.post("/orders/drafts", json={"warehouse": "WH-A"}).json()["orders"]
    reset.reset_demo_if_due()
    assert rows("SELECT count(*) AS n FROM purchase_orders") != [{"n": 0}]


def test_demo_reset_keeps_the_orders_of_real_users(sign_in):
    demo, person = sign_in("requester", "demo-requester"), sign_in("requester", "sai")
    demo_approver, approver = sign_in("approver", "demo-approver"), sign_in("approver", "aqib")

    def reject(client, order):
        body = {"version": order["version"], "decision": "rejected", "reason": "Not now"}
        assert client.post(f"/orders/{order['id']}/decision", json=body).status_code == 200

    reset.reset_demo()
    own = person.post("/orders/drafts", json={"warehouse": "WH-A"}).json()["orders"]
    others = demo.post("/orders/drafts", json={"warehouse": "WH-B"}).json()["orders"]
    assert own and len(others) > 2
    reject(approver, others[0])
    reject(demo_approver, others[1])

    reset.reset_demo()
    kept = {order["id"] for order in own} | {others[0]["id"]}
    assert {row["id"] for row in rows("SELECT id FROM purchase_orders")} == kept
    assert {row["order_id"] for row in rows("SELECT order_id FROM order_events")} == kept
