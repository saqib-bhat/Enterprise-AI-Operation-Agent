"""Collect the facts an answer may use. The answer is then written only from these."""
from __future__ import annotations

from typing import Any, Dict, List

from app.agent.query_spec import QuerySpec, describe

# The score the best sentence needs before the documents count as an answer. It lies between the
# unanswerable development questions (0.56 or less) and nearly all answerable ones (0.64 or more).
MIN_MATCH = 0.6
# From this score on, a sentence may answer the question. It is used only if a language model says that it does.
# At 0.4 the model accepted many sentences that were only about the same subject.
MAYBE = 0.5
# Sentences this close to the best one are quoted with it.
_MARGIN = 0.2
_MAX_SENTENCES = 5
# Sentences about the document itself. They are true but never the point, so they do not lead an answer.
_ABOUT_ITSELF = ("The supplied ", "This policy ", "This SOP ")


def _document_evidence(result: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Pick the source sentences that answer the question, grouped by section."""
    sections = [item for item in result.get("results") or [] if item.get("sentences")]
    ranked = [(sentence["score"], item, sentence["text"]) for item in sections for sentence in item["sentences"]]
    if not ranked or max(entry[0] for entry in ranked) < MAYBE:
        return []

    ranked.sort(key=lambda entry: -entry[0])
    chosen = [entry for entry in ranked if entry[0] >= ranked[0][0] - _MARGIN][:_MAX_SENTENCES]
    # The sentence after the best one often holds its exception, such as "Larger transfers also need ...".
    _, section, best = chosen[0]
    texts = [sentence["text"] for sentence in section["sentences"]]
    following = texts[texts.index(best) + 1:][:1]
    chosen += [(0.0, section, text) for text in following if text not in {entry[2] for entry in chosen}]

    chosen.sort(key=lambda entry: entry[2].startswith(_ABOUT_ITSELF))

    evidence: List[Dict[str, Any]] = []
    quoted: Dict[str, Dict[str, Any]] = {}
    for _, item, text in chosen:
        if text in quoted:
            reference = {"document": item["source"], "page": item["page"]}
            if reference not in quoted[text].setdefault("also_in", []):
                quoted[text]["also_in"].append(reference)
            continue
        entry = next((known for known in evidence if known["chunk_id"] == item["chunk_id"]), None)
        if entry is None:
            entry = {
                "source": "rag", "document": item["source"], "page": item["page"], "section": item.get("section"),
                "chunk_id": item["chunk_id"], "score": item["score"], "sentences": [],
                "best": text, "sure": ranked[0][0] >= MIN_MATCH,
            }
            evidence.append(entry)
        entry["sentences"].append(text)
        quoted[text] = entry
    for entry in evidence:
        # Put the sentences back in the order of the document.
        order = next(item for item in sections if item["chunk_id"] == entry["chunk_id"])["text"]
        original = " ".join(order.split())
        entry["sentences"].sort(key=lambda text: original.find(text))
        entry["excerpt"] = " ".join(entry["sentences"])
    return evidence


def collect_evidence(state: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Collect structured evidence produced by the agent tools."""
    evidence: List[Dict[str, Any]] = []
    spec = state.get("query_spec")
    measured = describe(QuerySpec.model_validate(spec)) if spec else None
    results = state.get("tool_results") or {}

    sql = state.get("sql_results")
    if sql and sql.get("success"):
        evidence.append({
            "source": "sql",
            "summary": measured or "SQL query results",
            "columns": sql.get("columns", []),
            "rows": sql.get("rows", []),
            "row_count": sql.get("row_count", 0),
        })
    analysis = results.get("data_analysis")
    if analysis and analysis.get("success"):
        data = analysis.get("data") or []
        evidence.append({
            "source": "data_analysis",
            "summary": measured,
            "columns": list(data[0]) if data else [],
            "rows": [list(row.values()) for row in data],
            "row_count": len(data),
        })
    if state.get("calculations"):
        evidence.append({"source": "calculator", "results": state["calculations"]})
    documents = results.get("rag")
    if isinstance(documents, dict) and documents.get("success"):
        evidence.extend(_document_evidence(documents))

    state["evidence"] = evidence
    return evidence
