"""Choose the tools for a question.

Rules read the question first. They are fast, free and give the same result
every time. A language model is asked only when the wording is unclear, and it
may only fill in the fields of a QuerySpec: it never writes SQL or a figure.
"""
from __future__ import annotations

import json
import re
import logging
from typing import Any, List, get_args

from app.agent.query_spec import TIME_DIMENSIONS, Dimension, MetricName, QuerySpec, describe
from app.agent.question import (
    _COUNT, _HIGH, _LOW, Reading, Vocabulary, load_vocabulary, read_follow_up, read_question, refuse,
)
from app.agent.verifier import check_spec
from app.llm.factory import get_provider
from app.llm.providers import MockProvider
from app.monitoring import current, step

logger = logging.getLogger(__name__)

_DIMENSIONS = list(get_args(Dimension))
_FILTERS = [name for name in _DIMENSIONS if name not in TIME_DIMENSIONS]


def _array(items: dict[str, Any]) -> dict[str, Any]:
    return {"type": "array", "items": items}


def _object(properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


_TEXT = {"type": "string"}
_MODEL_SCHEMA = _object({
    "metrics": _array({"type": "string", "enum": list(get_args(MetricName))}),
    "filters": _array(_object({"field": {"type": "string", "enum": _FILTERS}, "value": _TEXT})),
    "exclude": _array(_object({"field": {"type": "string", "enum": _FILTERS}, "value": _TEXT})),
    "group_by": _array({"type": "string", "enum": _DIMENSIONS}),
    "periods": _array(_object({"start": _TEXT, "end": _TEXT, "label": _TEXT})),
    "compare_periods": {"type": "boolean"},
    "order": {"type": "string", "enum": ["none", "asc", "desc"]},
    "limit": {"type": "integer"},
    "unsupported": _array(_TEXT),
})


def _model_prompt(question: str, vocabulary: Vocabulary) -> str:
    names = {field: list(values) for field, values in vocabulary.values.items() if field != "vendor"}
    covered = {table: [day.isoformat() for day in days] for table, days in vocabulary.coverage.items()}
    return (
        "Describe the figure this question asks for by filling in the JSON fields. Do not answer it.\n"
        f"Allowed filter values: {json.dumps(names)}\n"
        f"Dates on record: {json.dumps(covered)}. Vendor records have no dates.\n"
        "Rules: use only the allowed values. Write dates as YYYY-MM-DD and label each period, such as July 2025. "
        "Leave periods empty when the question names no date. Use limit 0 for no limit. "
        "Put names that the question leaves out, such as everything except Europe, in exclude and not in filters. "
        "List every condition in the question that these fields cannot express in unsupported, "
        "for example a median or a field that is not listed.\n"
        f"Question: {json.dumps(question)}"
    )


def _read_with_model(question: str, refused: Reading) -> Reading:
    """Let the model try an unclear question. Any doubt keeps the refusal."""
    provider = get_provider()
    if isinstance(provider, MockProvider):
        return refused
    vocabulary = load_vocabulary()
    try:
        with step("model"):
            reply = provider.generate(
                _model_prompt(question, vocabulary),
                max_completion_tokens=2000,
                temperature=0,
                response_format={
                    "type": "json_schema",
                    "json_schema": {"name": "query", "strict": True, "schema": _MODEL_SCHEMA},
                },
            )
        fields = json.loads(reply.get("text") or "{}")
        if fields["unsupported"] or not fields["metrics"]:
            return refused
        names: dict[str, dict[str, list[str]]] = {"filters": {}, "exclude": {}}
        for kind, chosen in names.items():
            for item in fields.get(kind, []):
                known = {name.lower(): name for name in vocabulary.values.get(item["field"], {})}
                chosen.setdefault(item["field"], []).append(known[item["value"].lower()])
        limit = fields["limit"] or None
        if fields["order"] != "none" and not limit and re.search(rf"\b(?:{_HIGH}|{_LOW})\b", question.lower()) \
                and not re.search(rf"\b(?:{_COUNT})\b", question.lower()):
            # "Which category made the most" asks for one row; the model may leave the limit open.
            limit = 1
        periods = sorted(fields["periods"], key=lambda period: period["start"])
        spec = QuerySpec.model_validate({
            "metrics": fields["metrics"], **names, "group_by": fields["group_by"], "periods": periods,
            "pairs": [(i, i + 1) for i in range(len(periods) - 1)] if fields["compare_periods"] else [],
            "order": None if fields["order"] == "none" else fields["order"], "limit": limit,
        })
    except Exception as error:
        # A model failure must never be worse than having no model. Keep the refusal.
        current().record_error(error, "model")
        logger.warning("model_reading_failed category=%s", type(error).__name__)
        return refused
    problems = check_spec(question, spec)
    if problems:
        logger.info("model_reading_rejected problems=%d", len(problems))
        return refused
    return Reading(
        tools=["sql", "calculator"] if spec.pairs else ["sql"], spec=spec,
        notes=[f"A language model interpreted this question as: {describe(spec)}. Check that this is what you meant."])


def interpret(question: str, context: dict[str, Any] | None = None) -> Reading:
    """Read the question and, if the figure is clear, describe the query for it."""
    reading = read_question(question)
    if context:
        reading = read_follow_up(question, QuerySpec.model_validate(context), reading)
    if reading.unclear:
        reading = _read_with_model(question, reading)
    if reading.unclear:
        # The wording may belong to a policy question. The message is used if no document answers it.
        reading.tools = ["rag"]
    if reading.spec:
        problems = check_spec(question, reading.spec, reading.follow_up)
        if problems:
            return refuse(" ".join(problems), reason="reading_not_confirmed")
    return reading


def determine_plan(reading: Reading) -> List[str]:
    """Return the tools to run for a question that has been read."""
    return list(reading.tools)
