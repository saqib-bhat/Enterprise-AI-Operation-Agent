"""Write the answer from the collected evidence.

Code writes every figure. A language model may put policy sentences into plain
words, but its text is shown only after the checks in summary.py. Without them
the answer repeats the source sentences.
"""
from __future__ import annotations

from typing import Any, Dict, List

from app.agent.query_spec import METRICS, QuerySpec, describe
from app.agent.summary import as_text, format_value, headline, in_plain_words, metric_name, scope

INSUFFICIENT = "The available evidence is insufficient to support an answer to this question."
NO_DOCUMENT = "The policy documents do not answer this question."
NO_DOCUMENT_PART = "The policy documents do not answer the rest of the question."


def _rows(columns: List[str], rows: List[Any]) -> List[Dict[str, Any]]:
    return [dict(zip(columns, row)) for row in rows]


def result_rows(state: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The rows of a data question, without the ones that hold no figure."""
    analysis = (state.get("tool_results") or {}).get("data_analysis") or {}
    result = state.get("sql_results") or {}
    rows = analysis["data"] if analysis.get("success") else _rows(result.get("columns", []), result.get("rows", []))
    metrics = state["query_spec"]["metrics"]
    return [row for row in rows if any(row.get(name) is not None for name in metrics)]


def _comparisons(spec: QuerySpec, calculations: Dict[str, Any], operations: List[Dict[str, Any]]) -> List[str]:
    """Say how each figure changed from one period to the next."""
    sentences = []
    for operation in operations:
        result = calculations.get(str(operation.get("label"))) or {}
        if not result.get("success"):
            continue
        old, new = operation["args"]
        change = result["value"]
        metric = operation.get("metric") or spec.metrics[0]
        verb = "rose" if change > 0 else "fell" if change < 0 else "did not change"
        size = f" **{abs(change):,.2f}%**" if change else ""
        name = metric_name(metric) + (f" for {operation['group']}" if operation.get("group") else "")
        sentences.append(
            f"{name[0].upper()}{name[1:]}{scope(spec)} {verb}{size}, from {format_value(metric, old)} in "
            f"{operation['before']} to {format_value(metric, new)} in {operation['after']}.")
    return sentences


def build_data_answer(state: Dict[str, Any]) -> str:
    """Say the main point in words. The page shows the rows below it, and the last line says what was measured."""
    spec = QuerySpec.model_validate(state["query_spec"])
    rows = result_rows(state)
    changes = _comparisons(spec, state.get("calculations") or {}, state.get("calc_ops") or [])
    if not rows:
        text = "No records match this question."
    elif changes:
        text = changes[0] if len(changes) == 1 else "\n".join(f"- {line}" for line in changes)
    elif len(rows) == 1 and len(spec.metrics) > 1:
        text = "\n".join(f"- {METRICS[name].label}: **{format_value(name, rows[0][name])}**" for name in spec.metrics)
    else:
        text = headline(spec, rows)
    notes = list(state.get("notes") or [])
    if "why" in str(state.get("user_query", "")).lower().split():
        notes.append("The records show what changed, not why it changed.")
    return "\n\n".join([text, *notes, f"Measured: {describe(spec)}."])


def build_document_answer(state: Dict[str, Any], evidence: List[Dict[str, Any]]) -> str:
    """Answer in plain words if a language model wrote usable lines, otherwise with the best sentence first.

    The answer is empty if the model says that the sentences do not answer the question. Without a model, only a
    clear match counts as an answer.
    """
    items = [item for item in evidence if item.get("source") == "rag"]
    if not items:
        return ""
    best = items[0]["best"]
    others = [sentence for item in items for sentence in item["sentences"] if sentence != best]
    answered, plain = in_plain_words(str(state.get("user_query") or ""), [best, *others])
    if not answered and (answered is False or not items[0]["sure"]):
        return ""
    state["plain_lines"] = plain
    if plain:
        # Name only the sections that the lines come from.
        used = {sentence for sentence, _ in plain}
        items = [item for item in items if used & set(item["sentences"])]
        state["evidence"] = [item for item in evidence if item.get("source") != "rag" or item in items]
    parts = [as_text(plain) if plain else best]
    if others and not plain:
        parts += ["**The policy also says**", "\n".join(f"- {sentence}" for sentence in others)]
    places = []
    for item in items:
        title = str(item.get("document") or "").removesuffix(".pdf").replace("_", " ").capitalize()
        places.append(", ".join(filter(
            None, [title, item.get("section"), f"page {item['page']}" if item.get("page") else ""])))
    note = " Written in plain words by a language model. The exact wording is under Sources." if plain else ""
    return "\n\n".join([*parts, f"Source: {'; '.join(places)}.{note}"])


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
            state["document_answer"] = build_document_answer(state, evidence)
            evidence = state["evidence"]
            if not state["document_answer"]:
                # What was found does not answer the question, so it is no source for the reply either.
                evidence = state["evidence"] = [item for item in evidence if item.get("source") != "rag"]
                if tools == ["rag"]:
                    state["verification_result"] = {**state["verification_result"], "ok": False,
                                                    "reasons": [NO_DOCUMENT]}
                else:
                    state["document_answer"] = NO_DOCUMENT_PART
        parts = [state.get("data_answer"), state.get("document_answer")]
        answer = "\n\n".join(part for part in parts if part) or _calculation_answer(state) \
            or (state.get("refusal") or NO_DOCUMENT if tools == ["rag"] else INSUFFICIENT)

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
