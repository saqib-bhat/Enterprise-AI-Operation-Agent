"""How questions are read, and how the query is built from the reading."""
import json
import sqlite3
from datetime import date

import pytest
from pydantic import ValidationError

from app.agent import planner, question
from app.agent.graph import run_graph
from app.agent.query_spec import QuerySpec, compile_sql
from app.agent.question import read_question


def _periods(text):
    spec = read_question(text).spec
    assert spec is not None
    return [(period.start.isoformat(), period.end.isoformat()) for period in spec.periods]


@pytest.mark.parametrize(("text", "periods"), [
    ("revenue in July 2025", [("2025-07-01", "2025-07-31")]),
    # No year named: both years are shown, never one of them in silence.
    ("What was July revenue?", [("2025-07-01", "2025-07-31"), ("2026-07-01", "2026-07-31")]),
    ("revenue in Q3 2025", [("2025-07-01", "2025-09-30")]),
    ("revenue for the last quarter of 2025", [("2025-10-01", "2025-12-31")]),
    ("revenue for the first three months of 2025", [("2025-01-01", "2025-03-31")]),
    ("revenue from January to March 2025", [("2025-01-01", "2025-03-31")]),
    ("revenue before April 2025", [("2025-01-01", "2025-03-31")]),
    ("revenue in 2025 and Q1 2026", [("2025-01-01", "2025-12-31"), ("2026-01-01", "2026-03-31")]),
    ("compare July 2025 revenue with 2026", [("2025-07-01", "2025-07-31"), ("2026-07-01", "2026-07-31")]),
])
def test_dates(text, periods):
    assert _periods(text) == periods


def test_relative_dates_use_the_current_day(monkeypatch):
    monkeypatch.setattr(question, "today", lambda: date(2026, 2, 10))
    assert _periods("revenue last month") == [("2026-01-01", "2026-01-31")]
    assert _periods("revenue last quarter") == [("2025-10-01", "2025-12-31")]


@pytest.mark.parametrize(("text", "words"), [
    ("revenue excluding Europe", "excluding"),
    ("revenue for Europe but not for Electronics", "not"),
    ("revenue for Widget X", "widget"),
    ("revenue in 2023", "records cover"),
    ("What will revenue be next month?", "does not forecast"),
    ("What was our profit in July 2025?", "no record of profit"),
    ("revenue by vendor", "not recorded by vendor"),
    ("How many orders were refunded in 2026?", "refunded"),
])
def test_unsupported_conditions_are_refused_not_dropped(text, words):
    reading = read_question(text)
    assert reading.spec is None
    assert words in (reading.message or "").lower()


def test_one_year_is_never_passed_off_as_the_answer_for_an_unnamed_year():
    answer = run_graph("What was July revenue?")["final_answer"]
    assert "July 2025: $238,493.09" in answer
    assert "July 2026: $232,390.95" in answer


def test_values_are_bound_as_parameters_and_never_written_into_the_sql():
    attack = "Europe' OR 1=1 --"
    sql, params = compile_sql(QuerySpec.model_validate({"metrics": ["revenue"], "filters": {"region": [attack]}}))
    assert attack in params and attack not in sql
    assert sqlite3.connect("data/operations.db").execute(sql, params).fetchall() == [(None,)]


@pytest.mark.parametrize("fields", [
    {"metrics": ["revenue; DROP TABLE sales"]},
    {"metrics": ["revenue"], "group_by": ["password"]},
    {"metrics": ["revenue"], "group_by": ["warehouse"]},
    {"metrics": ["revenue", "vendor_count"]},
])
def test_query_accepts_only_known_figures_and_groups(fields):
    with pytest.raises((ValidationError, ValueError)):
        compile_sql(QuerySpec.model_validate(fields))


class _Model:
    """A language model that returns a fixed reading."""

    def __init__(self, **fields):
        self.fields = {
            "unsupported": False, "metrics": ["revenue"], "filters": [], "group_by": [], "periods": [],
            "compare_periods": False, "order": "none", "limit": 0, **fields}

    def generate(self, prompt, **options):
        return {"text": json.dumps(self.fields)}


YEAR_2025 = {"start": "2025-01-01", "end": "2025-12-31", "label": "2025"}
UNCLEAR = "Kindly enlighten me regarding Europe revenue in 2025"


def test_model_can_read_a_question_the_rules_cannot(monkeypatch):
    assert read_question(UNCLEAR).unclear
    monkeypatch.setattr(planner, "get_provider", lambda: _Model(
        periods=[YEAR_2025], filters=[{"field": "region", "value": "Europe"}]))
    reading = planner.interpret(UNCLEAR)
    assert reading.tools == ["sql"]
    assert reading.spec and reading.spec.filters == {"region": ["Europe"]}
    assert "language model" in reading.notes[0]


def test_model_ranking_of_the_single_best_shows_one_row(monkeypatch):
    monkeypatch.setattr(planner, "get_provider", lambda: _Model(
        periods=[YEAR_2025], group_by=["category"], order="desc"))
    reading = planner.interpret("Which category made the most money in 2025?")
    assert reading.spec and reading.spec.limit == 1


@pytest.mark.parametrize("fields", [
    {"periods": [YEAR_2025]},  # drops Europe
    {"filters": [{"field": "region", "value": "Europe"}]},  # drops the year
    {"periods": [YEAR_2025], "filters": [{"field": "region", "value": "Atlantis"}]},  # invents a region
    {"metrics": ["orders"], "periods": [YEAR_2025], "filters": [{"field": "region", "value": "Europe"}]},
    {"unsupported": True},
])
def test_model_reading_that_does_not_fit_the_question_is_refused(monkeypatch, fields):
    monkeypatch.setattr(planner, "get_provider", lambda: _Model(**fields))
    reading = planner.interpret(UNCLEAR)
    assert reading.spec is None
    assert reading.message


@pytest.mark.parametrize("text", [
    # Readings a live model gave on 17 December 2026. Each answers a different question.
    "What was the standard deviation of revenue in 2025?",
    "What was average monthly revenue in 2025?",
    "What percentage of revenue did Asia Pacific account for in 2025?",
])
def test_model_reading_that_answers_another_question_is_refused(monkeypatch, text):
    monkeypatch.setattr(planner, "get_provider", lambda: _Model(
        periods=[YEAR_2025], filters=[{"field": "region", "value": "Asia Pacific"}] if "Asia" in text else []))
    reading = planner.interpret(text)
    assert reading.spec is None
    assert reading.message

