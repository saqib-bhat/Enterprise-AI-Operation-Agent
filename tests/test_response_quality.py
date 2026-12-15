from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.agent import evidence, response, verifier
from app.agent.graph import run_graph
from app.api.main import app
from app.config import settings
from app.rag import retrieval
from app.rag.chunking import chunk_text
from app.rag.ingestion import _normalize_pdf_text
from app.rag.passages import split_sections, split_sentences

APPROVAL = "Approval is required for inventory orders over $10,000."
RECORD = "The approval record should identify the product and quantity."


def _section(sentences, source="inventory_policy.pdf", page=2, section="Purchase Approval", chunk_id="a"):
    """Build a retrieval result. Sentences are (text, score) pairs."""
    return {
        "chunk_id": chunk_id, "source": source, "page": page, "section": section,
        "text": " ".join(text for text, _ in sentences), "score": max(score for _, score in sentences),
        "sentences": [{"text": text, "score": score} for text, score in sentences],
    }


def _ask(monkeypatch, question, *sections):
    monkeypatch.setattr(settings, "llm_provider", "mock")
    monkeypatch.setattr(retrieval, "retrieve", lambda query: {"success": True, "results": list(sections)})
    return run_graph(question)


def test_ingestion_and_chunking_preserve_source_boundaries():
    extracted = f"{APPROVAL[:-1]},\nconsistent with the policy.\n\n{RECORD}"
    normalized = _normalize_pdf_text(extracted)

    assert normalized == extracted.strip()
    assert chunk_text(normalized, chunk_size=100, overlap=0) == [normalized]
    assert chunk_text("alpha  beta\n\ngamma delta epsilon", chunk_size=3, overlap=1) == [
        "alpha  beta\n\ngamma", "gamma delta epsilon"]


def test_sections_keep_wrapped_sentences_whole():
    page = (
        "7. Escalation and Emergency Restocking\n"
        "Escalate inventory shortages or unexplained stock variances to the\n"
        " responsible procurement owner.\n"
        "For emergency restocks, document the shortage and approval\n"
        " before placing the purchase order.")
    sections = split_sections([{"source": "sop.pdf", "page": 2, "text": page}])

    assert [section["section"] for section in sections] == ["Escalation and Emergency Restocking"]
    assert split_sentences(sections[0]["text"]) == [
        "Escalate inventory shortages or unexplained stock variances to the responsible procurement owner.",
        "For emergency restocks, document the shortage and approval before placing the purchase order."]


def test_document_answer_quotes_the_source_word_for_word(monkeypatch):
    state = _ask(monkeypatch, "What is the purchase approval rule?",
                 _section([(APPROVAL, 0.9), (RECORD, 0.3)]),
                 _section([("Visitors must be escorted.", 0.3)], "warehouse_safety.pdf", 1, "Visitors", "b"))

    assert state["verification_result"]["ok"] is True
    assert f"- {APPROVAL}" in state["final_answer"]
    # The sentence after the best match is kept, because it often holds an exception.
    assert f"- {RECORD}" in state["final_answer"]
    assert "Visitors" not in state["final_answer"]
    assert "Inventory policy, Purchase Approval, page 2" in state["final_answer"]
    assert state["final_response"]["Sources"] == ["inventory_policy.pdf"]


def test_repeated_sentence_is_quoted_once_with_both_sources():
    items = evidence.collect_evidence({"tool_results": {"rag": {"success": True, "results": [
        _section([(APPROVAL, 0.9)]), _section([(APPROVAL, 0.9)], "operations_sop.pdf", 4, "Approval", "b")]}}})

    assert len(items) == 1
    assert items[0]["also_in"] == [{"document": "operations_sop.pdf", "page": 4}]


def test_weak_matches_are_not_an_answer(monkeypatch):
    state = _ask(monkeypatch, "What is the parental leave policy?", _section([(APPROVAL, evidence.MIN_MATCH - 0.01)]))

    assert state["verification_result"]["ok"] is False
    assert state["evidence"] == []
    assert state["final_answer"] == response.NO_DOCUMENT


def test_text_that_is_not_in_the_source_is_never_shown(monkeypatch):
    monkeypatch.setattr(response, "build_document_answer", lambda items: "- Approval is never needed.")
    state = _ask(monkeypatch, "What is the purchase approval rule?", _section([(APPROVAL, 0.9)]))

    assert state["verification_result"]["ok"] is False
    assert state["final_answer"] == response.INSUFFICIENT


def test_figures_are_kept_when_no_policy_applies(monkeypatch):
    state = _ask(monkeypatch, "Why did inventory cost increase in July and does this violate policy?")

    assert state["selected_tools"] == ["sql", "rag"]
    assert state["verification_result"]["ok"] is True
    assert "July 2026: $489,884.42" in state["final_answer"]
    assert "not why it changed" in state["final_answer"]
    assert response.NO_DOCUMENT_PART in state["final_answer"]


@pytest.mark.parametrize(("change", "reason"), [
    ({"data_answer": "Revenue: **$999,999.99**"}, "a figure that is not in the result"),
    ({"user_query": "What was revenue in July 2026?"}, "does not cover 2026"),
    ({"user_query": "What was Europe revenue in July 2025?"}, "leaves out Europe"),
    ({"user_query": "What was inventory cost in July 2025?"}, 'does not measure "cost"'),
    ({"sql_params": ["2026-07-01", "2026-07-31"]}, "not the query that was checked"),
])
def test_verifier_rejects_figures_that_do_not_fit_the_question(monkeypatch, change, reason):
    state = _ask(monkeypatch, "What was revenue in July 2025?")
    assert state["verification_result"]["ok"] is True

    checked = verifier.verify_answer({**state, **change})
    assert checked["ok"] is False
    assert any(reason in item for item in checked["reasons"])


def test_line_breaks_survive_the_api_and_dollar_signs_are_escaped_in_the_page(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "mock")
    answer = TestClient(app).post("/chat", json={"query": "What was July revenue?"}).json()["answer"]
    assert "\n\n" in answer and "\\n" not in answer

    path = Path("frontend/streamlit_app.py")
    wanted = {"as_markdown", "render_answer"}
    functions = [node for node in ast.parse(path.read_text(encoding="utf-8")).body
                 if isinstance(node, ast.FunctionDef) and node.name in wanted]
    shown: list[str] = []
    namespace = {"st": SimpleNamespace(markdown=shown.append)}
    exec(compile(ast.Module(body=functions, type_ignores=[]), str(path), "exec"), namespace)
    namespace["render_answer"](answer, [])
    assert shown == [answer.replace("$", "\\$")]
