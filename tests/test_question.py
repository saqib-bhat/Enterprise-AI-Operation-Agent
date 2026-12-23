"""How questions are read, and how the query is built from the reading."""
import json
from datetime import date

import pytest
from pydantic import ValidationError

from app.agent import planner, question
from app.agent.graph import run_graph
from app.agent.query_spec import QuerySpec, compile_sql
from app.agent.question import read_question
from app.tools.sql_tool import execute_select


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
    ("revenue excluding Atlantis", "excluding"),
    ("revenue for Europe except on weekends", "except"),
    ("revenue for Europe excluding Europe", "leaves it out"),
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
    assert "**$238,493.09** in July 2025 and **$232,390.95** in July 2026" in answer


def test_values_are_bound_as_parameters_and_never_written_into_the_sql():
    attack = "Europe' OR 1=1 --"
    sql, params = compile_sql(QuerySpec.model_validate({"metrics": ["revenue"], "filters": {"region": [attack]}}))
    assert attack in params and attack not in sql
    assert execute_select(sql, params)["rows"] == [(None,)]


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



@pytest.mark.parametrize(("text", "filters", "exclude"), [
    ("Revenue excluding Europe", {}, {"region": ["Europe"]}),
    ("Revenue for Europe but not for Electronics", {"region": ["Europe"]}, {"category": ["Electronics"]}),
    ("Revenue without Europe, EMEA or Asia Pacific in 2025", {}, {"region": ["Europe", "EMEA", "Asia Pacific"]}),
])
def test_names_after_except_are_left_out(text, filters, exclude):
    spec = read_question(text).spec
    assert spec and (spec.filters, spec.exclude) == (filters, exclude)


def test_a_model_that_ignores_an_exclusion_is_not_believed(monkeypatch):
    question = "Kindly enlighten me regarding revenue without Europe"
    assert read_question(question).unclear
    europe = [{"field": "region", "value": "Europe"}]
    for wrong in ({}, {"filters": europe}, {"exclude": [{"field": "region", "value": "EMEA"}]}):
        monkeypatch.setattr(planner, "get_provider", lambda wrong=wrong: _Model(**wrong))
        assert planner.interpret(question).spec is None
    monkeypatch.setattr(planner, "get_provider", lambda: _Model(exclude=europe))
    reading = planner.interpret(question)
    assert reading.spec and reading.spec.exclude == {"region": ["Europe"]}


def test_rows_without_a_value_are_kept_by_an_exclusion():
    sql, params = compile_sql(QuerySpec.model_validate({"metrics": ["revenue"], "exclude": {"region": ["Europe"]}}))
    assert "COALESCE(region, '') NOT IN (%s)" in sql and params == ["Europe"]


def _talk(*questions):
    """Ask questions in one conversation and return the last state."""
    context = state = None
    for text in questions:
        state = run_graph(text, context)
        assert state["verification_result"]["ok"] is True, text
        context = state["query_spec"]
    return state


@pytest.mark.parametrize(("before", "after", "same_as"), [
    ("Revenue for Europe in June 2025", "and for Asia Pacific?", "Revenue for Asia Pacific in June 2025"),
    ("Revenue for Europe in June 2025", "And in July?", "Revenue for Europe in July 2025"),
    ("Revenue for Europe in June 2025", "what about units sold?", "Units sold for Europe in June 2025"),
    ("Revenue for Europe in June 2025", "by category", "Revenue by category for Europe in June 2025"),
    ("Revenue by region", "only Electronics", "Revenue by region for Electronics"),
    ("Revenue by region", "except Europe", "Revenue by region except Europe"),
    ("Revenue excluding Europe", "and for Europe?", "Revenue for Europe"),
    ("Which region had the highest revenue in 2026?", "and the lowest?", "Which region had the lowest revenue in 2026?"),
    ("Which region had the highest revenue in 2026?", "and for Europe?", "Revenue for Europe in 2026"),
    ("Inventory cost for WH-A", "and units?", "Inventory quantity for WH-A"),
    ("How did revenue change from July 2025 to July 2026?", "and for EMEA?",
     "How did EMEA revenue change from July 2025 to July 2026?"),
])
def test_follow_up_changes_only_what_it_names(before, after, same_as):
    follow_up, alone = _talk(before, after), run_graph(same_as)
    assert follow_up["sql_results"]["rows"] == alone["sql_results"]["rows"]
    assert follow_up["follow_up"] is True and "follow-up" in follow_up["final_answer"]


@pytest.mark.parametrize("text", [
    "What was inventory cost in 2025?", "And what was inventory cost in 2025?", "How many vendors are there?",
])
def test_a_complete_question_is_not_read_as_a_follow_up(text):
    state = _talk("Revenue for Europe in June 2025", text)
    assert state["follow_up"] is False and "Europe" not in state["final_answer"]


@pytest.mark.parametrize("text", ["and for Atlantis?", "and compared to 2024?", "and in 2019?", "and next year?"])
def test_a_follow_up_that_is_not_understood_gives_no_figure(text):
    context = run_graph("Revenue for Europe in June 2025")["query_spec"]
    state = run_graph(text, context)
    assert state["verification_result"]["ok"] is False and "$" not in state["final_answer"]
