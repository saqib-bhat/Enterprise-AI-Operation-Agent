from __future__ import annotations

import json

import pytest

from app.agent import evidence, response, summary, verifier
from app.agent.graph import run_graph
from app.agent.query_spec import QuerySpec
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
    assert state["final_answer"].startswith(APPROVAL)
    # The sentence after the best match is kept, because it often holds an exception.
    assert f"- {RECORD}" in state["final_answer"]
    assert "Visitors" not in state["final_answer"]
    assert "Inventory policy, Purchase Approval, page 2" in state["final_answer"]
    assert state["final_response"]["Sources"] == ["inventory_policy.pdf"]


class _Writer:
    """A language model that returns fixed lines, each with the number of its sentence."""

    def __init__(self, *lines, answered=True):
        self.reply = json.dumps({
            "answered": answered, "lines": [{"sentence": number, "text": text} for number, text in lines]})

    def generate(self, prompt, **options):
        return {"text": self.reply}


def _in_plain_words(monkeypatch, *lines, **options):
    monkeypatch.setattr(summary, "get_provider", lambda: _Writer(*lines, **options))
    return _ask(monkeypatch, "What is the purchase approval rule?", _section([(APPROVAL, 0.9), (RECORD, 0.8)]))


def test_policy_answer_in_plain_words_names_its_source(monkeypatch):
    state = _in_plain_words(monkeypatch, (1, "You need approval for any inventory order over $10,000."),
                            (2, "Name the product and quantity in the approval record."), (2, "Twice."), (9, "Unknown."))

    assert state["verification_result"]["ok"] is True
    assert state["final_answer"].startswith("You need approval for any inventory order over $10,000.\n\n- Name the")
    assert "Written in plain words by a language model" in state["final_answer"]
    assert "Twice" not in state["final_answer"] and "Unknown" not in state["final_answer"]
    # The exact wording stays available.
    assert APPROVAL in state["evidence"][0]["excerpt"]


def test_only_the_sections_that_were_used_are_named(monkeypatch):
    monkeypatch.setattr(summary, "get_provider", lambda: _Writer((1, "You need approval for any order over $10,000.")))
    state = _ask(monkeypatch, "What is the purchase approval rule?", _section([(APPROVAL, 0.9)]),
                 _section([("Visitors must be escorted.", 0.8)], "warehouse_safety.pdf", 1, "Visitors", "b"))
    assert state["verification_result"]["ok"] is True
    assert state["final_response"]["Sources"] == ["inventory_policy.pdf"]
    assert "Visitors" not in state["final_answer"] and len(state["evidence"]) == 1


@pytest.mark.parametrize("text", [
    "You need approval for inventory orders over $1,000.",
    "You need approval for inventory orders under $10,000.",
    "You do not need approval for inventory orders over $10,000.",
    "Approval is recommended for inventory orders over $10,000.",
    "Ask your line manager to sign the yellow form before Friday lunch.",
    "",
])
def test_a_line_that_changes_the_rule_is_replaced_by_the_sentence(monkeypatch, text):
    state = _in_plain_words(monkeypatch, (1, text), (2, "Name the product and quantity in the approval record."))
    assert state["verification_result"]["ok"] is True
    assert state["final_answer"].startswith(f"{APPROVAL}\n\n- Name the")


def test_unusable_lines_leave_the_quotes(monkeypatch):
    state = _in_plain_words(monkeypatch, (1, "Never."))
    assert "The policy also says" in state["final_answer"] and "language model" not in state["final_answer"]


@pytest.mark.parametrize("score, answered, shown", [
    (0.9, True, True), (0.9, False, False), (0.9, None, True),
    (0.5, True, True), (0.5, False, False), (0.5, None, False), (0.3, True, False)])
def test_the_model_decides_whether_a_found_sentence_answers(monkeypatch, score, answered, shown):
    line = (1, "You need approval for any inventory order over $10,000.")
    if answered is not None:
        monkeypatch.setattr(summary, "get_provider", lambda: _Writer(line, answered=answered))
    state = _ask(monkeypatch, "What is the purchase approval rule?", _section([(APPROVAL, score)]))
    assert state["verification_result"]["ok"] is shown
    assert bool(state["evidence"]) is shown and bool(state["final_response"]["Sources"]) is shown
    assert (state["final_answer"] == response.NO_DOCUMENT) is not shown


@pytest.mark.parametrize(("sentence", "good", "bad"), [
    ("Finished Goods built to order cannot be returned unless they are defective.",
     "You cannot return Finished Goods built to order unless they are defective.",
     "Finished Goods built to order can be returned."),
    ("Report a suspected data breach to the security team within one hour.",
     "Tell the security team about a suspected data breach within one hour.",
     "Report a suspected data breach to the security team within two hours."),
    ("Maintain the minimum stock level established for each product.",
     "Keep at least the minimum stock level set for each product.", "Keep each product at its minimum stock level."),
    # A rule about stock must not turn into a condition for a return.
    ("Customers may return undamaged goods within 30 days of delivery.",
     "You can return undamaged goods within 30 days of delivery.",
     "You can return undamaged goods within 30 days of delivery, but only if they are resalable."),
])
def test_a_line_keeps_the_meaning_of_its_sentence(sentence, good, bad):
    assert summary.problems(good, sentence, "") == []
    assert summary.problems(bad, sentence, "")


ROWS = [{"month": f"2025-{number:02d}", "orders": count} for number, count in enumerate((10, 10, 10, 20, 20, 21), 1)]


def test_trend_says_the_direction_first():
    spec = QuerySpec.model_validate({"metrics": ["orders"], "group_by": ["month"]})
    text = summary.headline(spec, ROWS)
    assert text.startswith("**The number of orders has gone up.** It averaged 20 a month over the latest 3 months, "
                           "103.33% more than in the 3 months before (10).")
    assert "Highest: **June 2025** with 21" in text


@pytest.mark.parametrize(("fields", "rows", "expected"), [
    ({"group_by": ["region"]}, [("A", 3), ("B", 3), ("C", 1)],
     "**A and B** had the most orders each, 3, and C the fewest, 1. All 3 regions together come to 7."),
    ({"group_by": ["region"]}, [("A", 3), ("B", 3)], "Both have the same number of orders: **3**."),
    ({"group_by": ["region"], "order": "asc", "limit": 1}, [("C", 1)], "**C** had the fewest orders: **1**."),
])
def test_ranking_handles_ties_and_the_lowest_first(fields, rows, expected):
    spec = QuerySpec.model_validate({"metrics": ["orders"], **fields})
    assert summary.headline(spec, [{"region": name, "orders": count} for name, count in rows]) == expected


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
    monkeypatch.setattr(response, "build_document_answer", lambda state, items: "- Approval is never needed.")
    state = _ask(monkeypatch, "What is the purchase approval rule?", _section([(APPROVAL, 0.9)]))

    assert state["verification_result"]["ok"] is False
    assert state["final_answer"] == response.INSUFFICIENT


def test_figures_are_kept_when_no_policy_applies(monkeypatch):
    state = _ask(monkeypatch, "Why did inventory cost increase in July and does this violate policy?")

    assert state["selected_tools"] == ["sql", "rag"]
    assert state["verification_result"]["ok"] is True
    assert "**$489,884.42** in July 2026" in state["final_answer"]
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


def test_line_breaks_survive_the_api_and_the_page_is_served(sign_in, monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "mock")
    client = sign_in("viewer")
    answer = client.post("/chat", json={"query": "What was July revenue?"}).json()["answer"]
    assert "\n\n" in answer and "\\n" not in answer

    page = client.get("/")
    assert page.status_code == 200 and "app.js" in page.text
    script = client.get("/app.js")
    assert script.status_code == 200 and script.headers["cache-control"] == "no-cache"
