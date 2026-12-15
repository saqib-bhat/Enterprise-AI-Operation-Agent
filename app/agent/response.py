"""Write the answer from the collected evidence.

Figures are formatted by code and document answers repeat source sentences, so
no model ever writes a number or a rule that the user sees.
"""
from __future__ import annotations

from typing import Any, Dict, List

from app.agent.query_spec import METRICS, QuerySpec, describe

INSUFFICIENT = "The available evidence is insufficient to support an answer to this question."
NO_DOCUMENT = "The policy documents do not answer this question."
NO_DOCUMENT_PART = "The policy documents do not answer the rest of the question."
_MAX_LINES = 40


def format_value(name: str, value: Any) -> str:
    """Format one figure. The full value stays in the evidence."""
    if value is None:
        return "no data"
    if name.endswith("percent") or name == "percent_change":
        return f"{value:,.2f}%"
    info = METRICS.get(name)
    if info and info.money:
        return f"-${abs(value):,.2f}" if value < 0 else f"${value:,.2f}"
    return f"{value:,.2f}" if isinstance(value, float) else f"{value:,}"


def _figures(spec: QuerySpec, row: Dict[str, Any]) -> str:
    """Write the figures of one row, such as "$1,200.00 (12.50%)"."""
    if len(spec.metrics) > 1:
        return "; ".join(f"{METRICS[name].label} {format_value(name, row[name])}" for name in spec.metrics)
    text = format_value(spec.metrics[0], row[spec.metrics[0]])
    if row.get("share_percent") is not None:
        text += f" ({format_value('share_percent', row['share_percent'])} of the total)"
    if row.get("percent_change") is not None:
        text += f" ({row['percent_change']:+,.2f}%)"
    return text


def _rows(columns: List[str], rows: List[Any]) -> List[Dict[str, Any]]:
    return [dict(zip(columns, row)) for row in rows]


def _comparison_lines(spec: QuerySpec, calculations: Dict[str, Any], operations: List[Dict[str, Any]]) -> List[str]:
    lines = []
    for operation in operations:
        result = calculations.get(str(operation.get("label"))) or {}
        if not result.get("success"):
            continue
        old, new = operation["args"]
        change = result["value"]
        verb = "rose" if change > 0 else "fell" if change < 0 else "did not change"
        metric = operation.get("metric") or spec.metrics[0]
        size = f" {abs(change):,.2f}%" if change else ""
        lines.append(
            f"{operation['label']}: {METRICS[metric].label.lower()} {verb}{size}, "
            f"from {format_value(metric, old)} to {format_value(metric, new)}.")
    return lines


def build_data_answer(state: Dict[str, Any]) -> str:
    """Write the figures of a data question, and say exactly what was measured."""
    spec = QuerySpec.model_validate(state["query_spec"])
    analysis = (state.get("tool_results") or {}).get("data_analysis") or {}
    result = state.get("sql_results") or {}
    rows = analysis["data"] if analysis.get("success") else _rows(result.get("columns", []), result.get("rows", []))
    rows = [row for row in rows if any(row.get(name) is not None for name in spec.metrics)]

    label = METRICS[spec.metrics[0]].label if len(spec.metrics) == 1 else "Results"
    keys = ["period", *spec.group_by]
    if not rows:
        text = "No records match this question."
    elif len(rows) == 1 and not spec.group_by and len(spec.metrics) == 1:
        text = f"{label}: **{_figures(spec, rows[0])}**"
    else:
        lines = []
        for row in rows[:_MAX_LINES]:
            name = ", ".join(str(row[key]) for key in keys if row.get(key) is not None)
            lines.append(f"- {name}: {_figures(spec, row)}" if name else f"- {_figures(spec, row)}")
        if len(rows) > _MAX_LINES:
            lines.append(f"- The table holds {len(rows) - _MAX_LINES} more rows.")
        text = f"{label}:\n\n" + "\n".join(lines)

    changes = _comparison_lines(spec, state.get("calculations") or {}, state.get("calc_ops") or [])
    if changes:
        text = "\n".join(f"- {line}" for line in changes) + "\n\n" + text
    notes = list(state.get("notes") or [])
    if "why" in str(state.get("user_query", "")).lower().split():
        notes.append("The records show what changed, not why it changed.")
    return "\n\n".join([text, *notes, f"Measured: {describe(spec)}."])


def build_document_answer(evidence: List[Dict[str, Any]]) -> str:
    """Quote the chosen sentences under the section they come from."""
    parts = []
    for item in evidence:
        if item.get("source") != "rag":
            continue
        title = str(item.get("document") or "").removesuffix(".pdf").replace("_", " ").capitalize()
        place = ", ".join(filter(None, [title, item.get("section"), f"page {item['page']}" if item.get("page") else ""]))
        parts.append(f"**{place}**\n\n" + "\n".join(f"- {sentence}" for sentence in item["sentences"]))
    return "\n\n".join(parts)


def _calculation_answer(state: Dict[str, Any]) -> str:
    lines = []
    for operation in state.get("calc_ops") or []:
        result = (state.get("calculations") or {}).get(operation.get("label") or operation["op"]) or {}
        if not result.get("success"):
            continue
        first, second = operation["args"][:2]
        if operation["op"] == "percentage_of":
            lines.append(f"{first:g}% of {second:,} is **{result['value']:,.2f}**.")
        else:
            lines.append(f"The change from {first:,} to {second:,} is **{result['value']:,.2f}%**.")
    return "\n".join(lines)


def generate_response(state: Dict[str, Any]) -> Dict[str, Any]:
    """Build the answer from evidence that has already passed verification."""
    evidence = [item for item in state.get("evidence") or [] if isinstance(item, dict)]
    tools = state.get("selected_tools") or []
    limitations = "Answers use only recorded data and the indexed documents."
    quoted = any(item.get("source") == "rag" for item in evidence)
    if state.get("refusal") and not quoted:
        answer = state["refusal"]
    elif not (state.get("verification_result") or {}).get("ok"):
        answer = NO_DOCUMENT if tools == ["rag"] else INSUFFICIENT
        limitations = "Verification failed, so no answer is given."
    else:
        if state.get("query_spec"):
            state["data_answer"] = build_data_answer(state)
        if "rag" in tools:
            state["document_answer"] = build_document_answer(evidence) or NO_DOCUMENT_PART
        parts = [state.get("data_answer"), state.get("document_answer")]
        answer = "\n\n".join(part for part in parts if part) or _calculation_answer(state) or INSUFFICIENT

    sources = [item.get("document") or item.get("source") for item in evidence]
    sources += [reference["document"] for item in evidence for reference in item.get("also_in", [])]
    return {
        "Answer": answer,
        "Key Findings": [{"source": item.get("source"), "summary": item.get("summary") or item.get("excerpt")}
                         for item in evidence],
        "Evidence": evidence,
        "Sources": list(dict.fromkeys(filter(None, sources))),
        "Tools Used": tools,
        "Limitations": limitations,
    }
