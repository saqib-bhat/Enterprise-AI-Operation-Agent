"""Check that an answer rests on the evidence and matches the question that was asked."""
from __future__ import annotations

import re
from typing import Any, Dict, List

from app.agent.query_spec import METRICS, QuerySpec, compile_sql, describe
from app.agent.question import MONTH_WORDS, Reader, load_vocabulary
from app.agent.summary import as_text, derived_figures, problems
from app.config import settings

_EXCLUSION = re.compile(r"\b(?:exclud\w*|except|without|other than|apart from|not including|but not|minus)\b")
# Statistics the query cannot compute. A reading without them would answer a different question.
_STATISTIC = re.compile(
    r"\b(?:median|mode|standard deviation|std|variance|percentiles?|quartiles?|correlat\w*)\b"
    r"|\b(?:average|mean|avg|typical)\s+(?:daily|weekly|monthly|quarterly|yearly|annual)\b"
    r"|\b(?:daily|weekly|monthly|quarterly|yearly|annual)\s+average\b"
    r"|\b(?:average|mean|avg)\b.*\bper\s+(?:day|week|month|quarter|year)\b")
_SHARE = re.compile(r"\b(?:percent(?:age)?|share|proportion|fraction|account(?:s|ed)? for)\b|%")
_METRIC_WORDS = (
    (re.compile(r"\b(?:revenues?|turnover)\b"), {"revenue", "average_order_value"}),
    (re.compile(r"\b(?:ratings?|rated)\b"), {"average_rating", "vendor_count"}),
    (re.compile(r"\b(?:average|avg|mean)\b"), {name for name in METRICS if name.startswith("average")}),
    (re.compile(r"\bcosts?\b"), {"inventory_cost", "average_unit_cost"}),
)


def check_spec(question: str, spec: QuerySpec, follow_up: bool = False) -> List[str]:
    """Compare a query with the question again, without using how the query was read.

    This catches a dropped filter, a wrong year or a different figure, whether
    the rules or a language model read the question. A follow-up may keep an exclusion of the question before it.
    """
    problems = []
    text = question.lower()
    labels = " ".join(period.label for period in spec.periods).lower()

    for year in sorted(set(re.findall(r"(?<![\d$,.])20\d\d(?![\d,])", text))):
        covered = any(period.start.year <= int(year) <= period.end.year for period in spec.periods)
        if not covered and year not in labels:
            problems.append(f"The query does not cover {year}.")
    for word, number in MONTH_WORDS.items():
        # "may" and "march" are also verbs, so they are left to the question reader.
        if len(word) < 4 or word in {"march", "sept"} or not re.search(rf"\b{word}\b", text):
            continue
        covered = any(
            period.start.year * 12 + period.start.month <= year * 12 + number <= period.end.year * 12 + period.end.month
            for period in spec.periods for year in range(period.start.year, period.end.year + 1))
        if not covered and word not in labels:
            problems.append(f"The query does not cover {word.capitalize()}.")

    reader = Reader(question, load_vocabulary())
    excluded = reader.take_exclusions()
    for dimension, values in excluded.items():
        if set(values) != set(spec.exclude.get(dimension, [])):  # type: ignore[call-overload]
            problems.append(f"The query does not leave out {' and '.join(values)}.")
    if not follow_up and set(spec.exclude) - set(excluded):
        problems.append("The query leaves out more than the question does.")
    for dimension, values in reader.take_names().items():
        for value in values:
            if value not in spec.filters.get(dimension, []):  # type: ignore[call-overload]
                problems.append(f"The query leaves out {value}.")
    for words, metrics in _METRIC_WORDS:
        if words.search(text) and not metrics & set(spec.metrics):
            problems.append(f'The query does not measure "{words.search(text).group()}".')  # type: ignore[union-attr]
    statistic = _STATISTIC.search(text)
    if statistic:
        problems.append(f'The query cannot compute "{statistic.group()}".')
    if _SHARE.search(text) and not spec.share_of and not spec.pairs and not spec.threshold:
        problems.append("The question asks for a share or a change, and the query gives neither.")
    condition = _EXCLUSION.search(reader.text)
    if condition:
        problems.append(f'The condition "{condition.group()}" is not supported.')
    return problems


def _numbers(text: str) -> set[float]:
    return {abs(float(number.replace(",", ""))) for number in re.findall(r"\d[\d,]*(?:\.\d+)?", text)}


def check_figures(state: Dict[str, Any]) -> List[str]:
    """Check that the query that ran, its rows and the written figures all agree."""
    spec = QuerySpec.model_validate(state["query_spec"])
    problems = []
    trend = (state.get("tool_results") or {}).get("data_analysis") or {}
    if trend:
        rows = trend.get("data") or []
        columns = list(rows[0]) if rows else [*spec.group_by, *spec.metrics]
    else:
        result = state.get("sql_results") or {}
        columns = result.get("columns") or []
        rows = [dict(zip(columns, row)) for row in result.get("rows") or []]
        if (state.get("sql_query"), list(state.get("sql_params") or [])) != compile_sql(spec):
            problems.append("The query that ran is not the query that was checked")
        if result.get("truncated"):
            problems.append("The result was cut off, so totals could be incomplete")
    if not set(spec.metrics) | set(spec.group_by) <= set(columns):
        problems.append("The result does not contain the requested figure")
    if len(spec.periods) > 1 and not {row.get("period") for row in rows} <= {period.label for period in spec.periods}:
        problems.append("The result covers a different period")
    for dimension in set(spec.group_by) & set(spec.filters):
        if not {row.get(dimension) for row in rows} <= set(spec.filters[dimension]):
            problems.append("The result includes rows outside the requested filter")
    for dimension in set(spec.group_by) & set(spec.exclude):
        if {row.get(dimension) for row in rows} & set(spec.exclude[dimension]):
            problems.append("The result includes rows that the question leaves out")

    allowed = _numbers(" ".join([describe(spec), str(len(rows)), *(state.get("notes") or [])]))
    for row in rows:
        for value in row.values():
            allowed |= _numbers(str(value))
            if isinstance(value, (int, float)):
                allowed.add(round(abs(value), 2))
    for calculation in (state.get("calculations") or {}).values():
        if isinstance(calculation.get("value"), (int, float)):
            allowed.add(round(abs(calculation["value"]), 2))
    allowed.update(derived_figures(spec, rows))
    if not _numbers(str(state.get("data_answer") or "")) <= allowed:
        problems.append("The answer contains a figure that is not in the result")
    return problems


def _check_documents(state: Dict[str, Any]) -> List[str]:
    """Every line must be a sentence from the evidence, word for word, or stand for one and pass its checks."""
    items = [item for item in state.get("evidence") or [] if item.get("source") == "rag"]
    quoted = {sentence for item in items for sentence in item.get("sentences", [])}
    if not quoted and state.get("data_answer"):
        # A question about figures and policy may have only figures to report. The answer says so.
        return []
    answer, plain = str(state.get("document_answer") or ""), state.get("plain_lines")
    if plain:
        question = str(state.get("user_query") or "")
        for sentence, line in plain:
            if sentence not in quoted:
                return ["The answer contains text that is not in the documents"]
            if line != sentence and (failed := problems(line, sentence, question)):
                return failed
        if not answer.startswith(as_text(plain)):
            return ["The answer is not the text that was checked"]
        answer = answer.removeprefix(as_text(plain))
    lines = [line.removeprefix("- ") for line in answer.splitlines()
             if line and not re.match(r"\*\*The policy also says\*\*$|Source: ", line)]
    if not lines and not plain:
        return ["The answer quotes no document"]
    return [] if set(lines) <= quoted else ["The answer contains text that is not in the documents"]


def verify(state: Dict[str, Any]) -> Dict[str, Any]:
    """Check that every selected tool worked and produced evidence."""
    attempts = (state.get("verification_result") or {}).get("attempts", 0)
    if attempts >= settings.max_verification_attempts:
        return {"ok": False, "reasons": ["max_attempts_exceeded"], "attempts": attempts + 1}

    results = state.get("tool_results") or {}
    selected = state.get("selected_tools") or []
    reasons = [] if selected else ["No tool was selected for this request"]
    for tool in selected:
        result = results.get(tool) or {}
        if tool == "calculator":
            succeeded = bool(result) and all(
                isinstance(item, dict) and item.get("success") for item in result.values())
        else:
            succeeded = bool(result.get("success"))
        if not succeeded:
            reasons.append(f"Tool '{tool}' did not succeed")
    quoted = any(item.get("source") == "rag" for item in state.get("evidence") or [])
    if selected == ["rag"] and not quoted:
        reasons.append("No document section answers this question")
    return {"ok": not reasons, "reasons": reasons, "attempts": attempts + 1}


def verify_answer(state: Dict[str, Any]) -> Dict[str, Any]:
    """Check the written answer against the question and the evidence."""
    result = dict(state.get("verification_result") or {})
    if not result.get("ok"):
        return result
    reasons = list(result.get("reasons", []))
    if state.get("query_spec"):
        reasons += check_spec(str(state.get("user_query") or ""), QuerySpec.model_validate(state["query_spec"]),
                              bool(state.get("follow_up")))
        reasons += check_figures(state)
    if "rag" in (state.get("selected_tools") or []):
        reasons += _check_documents(state)
    return {**result, "ok": not reasons, "reasons": reasons}
