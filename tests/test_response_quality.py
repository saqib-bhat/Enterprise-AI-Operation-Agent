from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.agent import evidence, response, verifier
from app.agent.graph import run_graph
from app.rag.chunking import chunk_text
from app.rag.ingestion import _normalize_pdf_text
from app.api.main import app
from app.api.routes import chat as chat_route
from app.config import settings


EMERGENCY_POLICY = (
    "Rewritten operating document — based on supplied sales, vendor, "
    "inventory data and source policy.\n"
    "Escalation and Emergency Restocking\n"
    "Escalate inventory shortages and receiving discrepancies to the "
    "operations lead for review.\n"
    "For emergency restocks, document the shortage, affected product, "
    "required quantity, business impact, selected vendor and approval "
    "before placing the purchase order.\n"
    "Material variances should be escalated and corrected only through "
    "an authorized adjustment process."
)

INVENTORY_POLICY = (
    "Inventory Control Policy\n"
    "Reorder Thresholds\n"
    "When available stock falls below the reorder threshold, review "
    "current quantity and open purchase orders.\n"
    "Purchase Approval\n"
    "Approval is required for inventory orders over $10,000, consistent "
    "with the source Inventory Policy.\n"
    "Stock Variance and Reconciliation\n"
    "Material variances should be escalated and corrected only through "
    "an authorized adjustment process.\n"
    "Vendor Management & Procurement Policy\n"
    "For purchases over $5,000, obtain three vendor quotes before approval."
)


def _inventory_doc(text: str) -> dict:
    return {
        "text": text,
        "source": "inventory_policy.pdf",
        "page": 4,
        "chunk_id": "inventory-policy-4",
    }


def test_emergency_restock_answer_excludes_stock_variance_section():
    answer = response._build_policy_answer(
        "What should happen when emergency restocking is required?",
        [_inventory_doc(EMERGENCY_POLICY)],
    )

    assert answer is not None
    assert "document the shortage" in answer.lower()
    assert "receiving discrepancies" in answer.lower()
    assert "\uFFFD" not in answer.splitlines()[0]
    assert "Material variances should be escalated" not in answer
    assert "\\n" not in answer
    assert "\n\n" in answer


def test_inventory_approval_threshold_remains_source_grounded():
    answer = response._build_policy_answer(
        "What is the inventory purchase approval threshold?",
        [_inventory_doc(INVENTORY_POLICY)],
    )

    assert answer is not None
    assert "$10,000" in answer
    assert "$5,000" not in answer


def test_missing_inventory_threshold_is_reported_as_insufficient():
    answer = response._build_policy_answer(
        "What is the inventory purchase approval threshold?",
        [_inventory_doc("Inventory orders require approval before ordering.")],
    )

    assert answer is not None
    assert "do not provide a sufficiently clear approval threshold" in answer
    assert "$10,000" not in answer


def test_broad_inventory_answer_is_concise_and_not_a_raw_document_dump():
    answer = response._build_policy_answer(
        "Summarize the inventory policy.",
        [_inventory_doc(INVENTORY_POLICY + "\n" + INVENTORY_POLICY)],
    )

    assert answer is not None
    assert "Rewritten operating document" not in answer
    assert "Vendor Management" not in answer
    assert "$5,000" not in answer
    assert "Inventory Control Policy" not in answer
    assert answer.count("Approval is required") == 1
    assert len(answer) < len(INVENTORY_POLICY)
    assert "\\n" not in answer


def test_evidence_filters_fragments_deduplicates_and_preserves_metadata():
    text = (
        "Rewritten operating document — based on supplied sales, vendor, "
        "inventory data and source policy.\n"
        "Emergency Restocking\n"
        "For emergency restocks, document the shortage, affected product, "
        "required quantity, business impact, selected vendor and approval "
        "before placing the purchase order.\n"
        "RawMaterials39248,751 warehouse recorded quantity.\n"
        "Purchase Approval\n"
    )
    state = {
        "user_query": "What should happen when emergency restocking is required?",
        "retrieved_documents": [
            _inventory_doc(text),
            {
                **_inventory_doc(text),
                "source": "duplicate_policy.pdf",
                "page": 9,
            },
        ],
    }

    found = evidence.collect_evidence(state)
    rag_items = [item for item in found if item.get("source") == "rag"]

    assert len(rag_items) == 1
    assert rag_items[0]["document"] == "inventory_policy.pdf"
    assert rag_items[0]["page"] == 4
    assert rag_items[0]["chunk_id"] == "inventory-policy-4"
    assert rag_items[0]["also_in"] == [
        {
            "document": "duplicate_policy.pdf",
            "page": 9,
            "chunk_id": "inventory-policy-4",
        }
    ]
    excerpt = rag_items[0]["excerpt"]
    assert "For emergency restocks" in excerpt
    assert not excerpt.startswith("Emergency Restocking")
    assert "RawMaterials39248,751" not in excerpt
    assert "Material variances" not in excerpt
    assert excerpt.endswith(".")


def test_evidence_prioritizes_inventory_approval_over_vendor_quote_policy():
    excerpt = evidence._build_excerpt(
        "Approval is required for inventory orders over $10,000. "
        "For purchases over $5,000, obtain three vendor quotes before approval.",
        "What is the inventory purchase approval threshold?",
    )

    assert "$10,000" in excerpt
    assert "$5,000" not in excerpt


def test_ingestion_and_chunking_preserve_source_boundaries():
    extracted = (
        "Approval is required for inventory orders over $10,000,\n"
        "consistent with the source Inventory Policy.\n\n"
        "The approval record should identify the product and quantity."
    )

    normalized = _normalize_pdf_text(extracted)
    chunks = chunk_text(normalized, chunk_size=100, overlap=0)

    assert normalized == extracted.strip()
    assert chunks == [normalized]
    assert "10,000,\nconsistent" in chunks[0]
    assert ".\n\nThe approval record" in chunks[0]
    multi_chunk_source = "alpha  beta\n\ngamma delta epsilon"
    assert chunk_text(multi_chunk_source, chunk_size=3, overlap=1) == [
        "alpha  beta\n\ngamma",
        "gamma delta epsilon",
    ]


def test_wrapped_emergency_policy_produces_readable_supporting_evidence():
    wrapped_source = (
        "7. Escalation and Emergency Restocking\n"
        "Escalate inventory shortages, receiving discrepancies, repeated "
        "vendor issues, or unexplained stock variances to the\n"
        " responsible operations/procurement owner.\n"
        "For emergency restocks, document the shortage, affected product, "
        "required quantity, business impact, selected vendor\n"
        " and approval before placing the purchase order.\n"
        "Emergency purchasing does not remove the approval and purchasing "
        "controls in the Vendor Policy and Inventory\n"
        " Policy."
    )
    answer = response._build_policy_answer(
        "What should happen when emergency restocking is required?",
        [_inventory_doc(wrapped_source)],
    )
    assert answer is not None
    assert (
        "- Escalate inventory shortages, receiving discrepancies, repeated "
        "vendor issues, or unexplained stock variances to the responsible "
        "operations/procurement owner."
    ) in answer
    assert (
        "- For emergency restocks, document the shortage, affected product, "
        "required quantity, business impact, selected vendor and approval "
        "before placing the purchase order."
    ) in answer

    items = evidence.collect_evidence(
        {
            "user_query": "What should happen when emergency restocking is required?",
            "retrieved_documents": [_inventory_doc(wrapped_source)],
        },
        answer=answer,
    )
    rag_items = [item for item in items if item.get("source") == "rag"]

    assert len(rag_items) == 1
    excerpt = rag_items[0]["excerpt"]
    assert (
        "Escalate inventory shortages, receiving discrepancies, repeated "
        "vendor issues, or unexplained stock variances to the responsible "
        "operations/procurement owner."
    ) in excerpt
    assert (
        "For emergency restocks, document the shortage, affected product, "
        "required quantity, business impact, selected vendor and approval "
        "before placing the purchase order."
    ) in excerpt
    assert ". For emergency restocks" in excerpt
    assert "to the For emergency" not in excerpt
    assert "selected vendor Emergency purchasing" not in excerpt


def test_evidence_rejects_malformed_source_without_repairing_it():
    malformed = (
        "Approval is required for inventory orders over "
        "$10,000,consistentwiththesourceInventoryPolicy."
    )

    assert evidence._clean_evidence_text(malformed) == []
    result = evidence.collect_evidence(
        {
            "user_query": "What is the inventory purchase approval threshold?",
            "retrieved_documents": [_inventory_doc(malformed)],
        },
        answer=(
            "Approval is required for inventory orders over $10,000, "
            "consistent with the source Inventory Policy."
        ),
    )
    assert not [item for item in result if item.get("source") == "rag"]


def test_verifier_rejects_irrelevant_and_ungrounded_rag_answers():
    base_state = {
        "selected_tools": ["rag"],
        "verification_result": {"ok": True, "reasons": [], "attempts": 1},
        "user_query": "What should happen when emergency restocking is required?",
        "retrieved_documents": [_inventory_doc(EMERGENCY_POLICY)],
    }
    irrelevant_state = {
        **base_state,
        "final_answer": (
            "Material variances should be escalated and corrected only "
            "through an authorized adjustment process."
        ),
    }

    result = verifier.verify_answer(irrelevant_state)
    assert result["ok"] is False
    assert any("unrelated stock-variance" in reason for reason in result["reasons"])

    ungrounded_state = {
        **base_state,
        "user_query": "What is the inventory purchase approval threshold?",
        "final_answer": "Inventory orders over $99,999 require approval.",
        "retrieved_documents": [_inventory_doc(INVENTORY_POLICY)],
        "evidence": evidence.collect_evidence(
            {
                "user_query": "What is the inventory purchase approval threshold?",
                "retrieved_documents": [_inventory_doc(INVENTORY_POLICY)],
            },
            answer=(
                "Approval is required for inventory orders over $10,000, "
                "consistent with the source Inventory Policy."
            ),
        ),
    }
    result = verifier.verify_answer(ungrounded_state)
    assert result["ok"] is False
    assert any("numeric claims absent" in reason for reason in result["reasons"])


def test_response_generation_uses_real_markdown_newlines_for_rag():
    state = {
        "user_query": "What is the inventory purchase approval threshold?",
        "selected_tools": ["rag"],
        "retrieved_documents": [_inventory_doc(INVENTORY_POLICY)],
        "evidence": [],
        "verification_result": {"ok": True, "reasons": [], "attempts": 1},
    }

    answer = response.generate_response(state)["Answer"]

    assert "$10,000" in answer
    assert "\n\n" in answer
    assert "\\n" not in answer


def test_newlines_survive_api_serialization_and_streamlit_markdown(monkeypatch):
    state = {
        "user_query": "What is the inventory purchase approval threshold?",
        "selected_tools": ["rag"],
        "retrieved_documents": [_inventory_doc(INVENTORY_POLICY)],
        "evidence": [],
        "verification_result": {"ok": True, "reasons": [], "attempts": 1},
    }
    answer = response.generate_response(state)["Answer"]
    monkeypatch.setattr(
        chat_route,
        "run_graph",
        lambda _query: {
            "user_query": state["user_query"],
            "final_response": {"Answer": answer},
            "selected_tools": ["rag"],
            "evidence": [],
            "verification_result": {"ok": True, "reasons": [], "attempts": 1},
            "errors": [],
            "latency": {},
        },
    )

    api_response = TestClient(app).post(
        "/chat",
        json={"query": state["user_query"]},
    )
    decoded_answer = api_response.json()["answer"]
    assert api_response.status_code == 200
    assert "\n\n" in decoded_answer
    assert "\\n" not in decoded_answer

    frontend_path = Path("frontend/streamlit_app.py")
    frontend_ast = ast.parse(frontend_path.read_text(encoding="utf-8"))
    render_function = next(
        node
        for node in frontend_ast.body
        if isinstance(node, ast.FunctionDef) and node.name == "render_answer"
    )
    rendered = []
    namespace = {
        "get_sql_evidence": lambda _evidence: None,
        "st": SimpleNamespace(
            markdown=rendered.append,
            info=lambda _message: None,
        ),
    }
    exec(
        compile(
            ast.Module(body=[render_function], type_ignores=[]),
            str(frontend_path),
            "exec",
        ),
        namespace,
    )
    namespace["render_answer"](decoded_answer, [], ["rag"])
    assert rendered == [decoded_answer]
    assert "\n\n" in rendered[0]


def test_streamlit_evidence_cleaner_hides_heading_only_excerpt():
    frontend_path = Path("frontend/streamlit_app.py")
    frontend_ast = ast.parse(frontend_path.read_text(encoding="utf-8"))
    cleaner = next(
        node
        for node in frontend_ast.body
        if isinstance(node, ast.FunctionDef)
        and node.name == "clean_evidence_text"
    )
    namespace = {"re": __import__("re")}
    exec(
        compile(
            ast.Module(body=[cleaner], type_ignores=[]),
            str(frontend_path),
            "exec",
        ),
        namespace,
    )

    assert namespace["clean_evidence_text"]("Emergency restocking") == ""
    malformed = (
        "Approval is required for inventory orders over "
        "$10,000,consistentwiththesourceInventoryPolicy."
    )
    assert namespace["clean_evidence_text"](malformed) == ""


def test_rag_only_graph_runs_post_generation_answer_verification(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "mock")
    import app.llm.factory as factory
    import app.rag.retrieval as retrieval

    factory._provider_instance = None
    monkeypatch.setattr(
        retrieval,
        "retrieve",
        lambda _query: {
            "success": True,
            "results": [
                {
                    **_inventory_doc(
                        "Inventory policy requires investigation when "
                        "inventory levels exceed reorder thresholds."
                    ),
                    "chunk_id": "reorder-policy",
                }
            ],
        },
    )

    state = run_graph("What is the inventory reorder policy?")

    assert "rag" in state["selected_tools"]
    assert state["final_answer"]
    assert state["verification_result"]["ok"] is True


def test_graph_answers_emergency_and_threshold_questions_from_rag(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "mock")
    import app.llm.factory as factory
    import app.rag.retrieval as retrieval

    factory._provider_instance = None

    def fake_retrieve(query: str) -> dict:
        text = (
            EMERGENCY_POLICY
            if "emergency" in query.casefold()
            else INVENTORY_POLICY
        )
        return {
            "success": True,
            "results": [_inventory_doc(text)],
        }

    monkeypatch.setattr(retrieval, "retrieve", fake_retrieve)

    emergency_state = run_graph(
        "What should happen when emergency restocking is required?"
    )
    threshold_state = run_graph(
        "What is the inventory purchase approval threshold?"
    )

    assert emergency_state["selected_tools"] == ["rag"]
    assert "document the shortage" in emergency_state["final_answer"].lower()
    assert "Escalation and Emergency Restocking" not in (
        emergency_state["final_answer"]
    )
    assert "Material variances should be escalated" not in (
        emergency_state["final_answer"]
    )
    assert emergency_state["verification_result"]["ok"] is True
    emergency_evidence = [
        item["excerpt"]
        for item in emergency_state["evidence"]
        if item.get("source") == "rag"
    ]
    assert emergency_evidence
    assert any("Escalate inventory shortages" in item for item in emergency_evidence)
    assert any("required quantity" in item for item in emergency_evidence)
    assert all("Material variances" not in item for item in emergency_evidence)
    assert all(item.strip().casefold() != "emergency restocking" for item in emergency_evidence)
    assert len(emergency_evidence) == 1

    assert threshold_state["selected_tools"] == ["rag"]
    assert "$10,000" in threshold_state["final_answer"]
    assert threshold_state["verification_result"]["ok"] is True
    approval_evidence = [
        item["excerpt"]
        for item in threshold_state["evidence"]
        if item.get("source") == "rag"
    ]
    assert approval_evidence
    assert any("$10,000" in item for item in approval_evidence)
    assert all("reorder threshold" not in item.casefold() for item in approval_evidence)

    emergency_api = TestClient(app).post(
        "/chat",
        json={
            "query": "What should happen when emergency restocking is required?"
        },
    )
    threshold_api = TestClient(app).post(
        "/chat",
        json={"query": "What is the inventory purchase approval threshold?"},
    )
    assert emergency_api.status_code == 200
    assert threshold_api.status_code == 200
    assert len(emergency_api.json()["evidence"]) == 1
    assert "required quantity" in emergency_api.json()["evidence"][0]["excerpt"]
    assert "$10,000" in threshold_api.json()["evidence"][0]["excerpt"]


def test_graph_replaces_answer_when_only_irrelevant_rag_evidence_exists(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "mock")
    import app.llm.factory as factory
    import app.rag.retrieval as retrieval

    factory._provider_instance = None
    monkeypatch.setattr(
        retrieval,
        "retrieve",
        lambda _query: {
            "success": True,
            "results": [
                _inventory_doc(
                    "When available stock falls below the reorder threshold, "
                    "review current quantity and open purchase orders."
                )
            ],
        },
    )

    state = run_graph("What is the inventory purchase approval threshold?")

    assert "insufficient" in state["final_answer"].casefold()
    assert not [
        item for item in state["evidence"]
        if item.get("source") == "rag"
    ]
    assert state["verification_result"]["ok"] is False
    assert "insufficient" in state["final_response"]["Answer"].casefold()
