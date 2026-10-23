from __future__ import annotations

import re
from typing import Dict, Any, List

from app.rag.ingestion import join_wrapped_pdf_lines


def _clean_evidence_text(value: Any) -> List[str]:
    """Select readable source sentences without repairing their wording."""
    if not isinstance(value, str):
        return []

    text = join_wrapped_pdf_lines(
        value.replace("\r\n", "\n").replace("\r", "\n")
    )
    candidates = re.split(r"(?<=[.!?])(?:[ \t]+|\n+)|\n+", text)
    sentences = []
    seen = set()
    for candidate in candidates:
        has_table_columns = candidate.count("|") >= 2
        # PDF line wraps can split sentences. Normalize only whitespace; do
        # not insert spaces or punctuation into the source wording.
        sentence = re.sub(r"\s+", " ", candidate).strip()
        sentence = re.sub(r"^Page\s+\d+\s+", "", sentence, flags=re.IGNORECASE)
        if not sentence or re.fullmatch(r"(?:Page\s+\d+|\d{1,2}\.)", sentence, re.I):
            continue
        if sentence.casefold() in {
            "emergency restocking",
            "escalation and emergency restocking",
            "purchase approval",
            "reorder thresholds",
            "stock variance and reconciliation",
            "inventory governance",
            "purpose and scope",
        }:
            continue
        if has_table_columns or len(sentence) < 20:
            continue

        compact = re.sub(r"\s+", "", sentence)
        letters = sum(character.isalpha() for character in compact)
        digits = sum(character.isdigit() for character in compact)
        joined_table_tokens = re.findall(
            r"[A-Za-z]{4,}\d{3,}[A-Za-z]*",
            sentence,
        )
        normalized = sentence.casefold()
        if (
            (len(compact) >= 28 and digits > letters)
            or len(joined_table_tokens) >= 2
            or (
                joined_table_tokens
                and any(
                    marker in normalized
                    for marker in (
                        "rawmaterials",
                        "warehouse",
                        "recorded quantity",
                        "recorded cost",
                    )
                )
            )
            or sentence.endswith(("...", "…", ":", ";", " and", " or"))
        ):
            continue

        # Long glued tokens and punctuation with no following whitespace are
        # extraction damage. Reject them rather than guessing at word breaks.
        if re.search(
            r"\b(?=[A-Za-z]{20,}\b)[A-Za-z]*(?:and|with|the|for|before|"
            r"after|from|source|policy)[A-Za-z]*\b",
            sentence,
            flags=re.IGNORECASE,
        ) or re.search(r"(?<=[a-z])\.(?=[A-Z])", sentence):
            continue

        lowered = sentence.casefold()
        if any(
            marker in lowered
            for marker in (
                "rewritten operating document",
                "rewritten and aligned",
                "rewritten using",
                "this sop defines",
                "this policy defines",
                "the purpose of this policy",
            )
        ):
            continue

        # Old persisted chunks flattened headings onto the first instruction.
        # Keep only the original instruction substring after the known heading.
        sentence = re.sub(
            r"^(?:\d{1,2}\.\s*)?"
            r"(?:escalation and emergency restocking|emergency restocking)"
            r"\s+(?=(?:escalate|for emergency)\b)",
            "",
            sentence,
            flags=re.IGNORECASE,
        ).strip()
        sentence = re.sub(
            r"^(?:\d{1,2}\.\s*)?"
            r"(?:purchase approval|reorder thresholds?|"
            r"stock variance and reconciliation)\s+"
            r"(?=(?:approval|when|investigate|reconcile|record)\b)",
            "",
            sentence,
            flags=re.IGNORECASE,
        ).strip()
        if not sentence or len(sentence) < 20:
            continue

        normalized = re.sub(r"\s+", " ", sentence).casefold()
        if normalized not in seen:
            seen.add(normalized)
            sentences.append(sentence)
    return sentences


def _query_terms(query: str) -> set[str]:
    stop_words = {
        "about", "after", "also", "before", "based", "could", "does",
        "from", "have", "into", "over", "policy", "should", "source",
        "that", "their", "there", "these", "this", "through", "what",
        "when", "where", "which", "with", "would",
    }
    return {
        term.casefold()
        for term in re.findall(r"[A-Za-z0-9]+", query)
        if len(term) >= 4 and term.casefold() not in stop_words
    }


def _answer_claims(answer: str) -> List[set[str]]:
    claims = []
    for line in answer.splitlines():
        line = re.sub(r"^[#>*\-\s]+", "", line).strip()
        if (
            not line
            or line.casefold().startswith("based on the retrieved")
            or (line.startswith("**") and line.endswith("**"))
        ):
            continue
        terms = _query_terms(line)
        if terms:
            claims.append(terms)
    return claims


def _build_excerpt(
    text: Any,
    query: str = "",
    answer: str = "",
    limit: int = 460,
) -> str:
    """Build a clean excerpt supporting both the question and answer."""
    sentences = _clean_evidence_text(text)
    if not sentences:
        return ""

    terms = _query_terms(query)
    claims = _answer_claims(answer)
    emergency_query = terms.intersection(
        {"emergency", "restock", "restocking"}
    )
    if emergency_query:
        terms.update({"shortage", "shortages", "discrepancy", "discrepancies"})

    scored = []
    for index, sentence in enumerate(sentences):
        lowered = sentence.casefold()
        words = set(re.findall(r"[A-Za-z0-9]+", lowered))
        query_overlap = len(words.intersection(terms))
        matched_claims = [
            claim for claim in claims
            if len(words.intersection(claim))
            >= min(5, max(2, (len(claim) + 2) // 3))
        ]
        claim_overlap = max(
            (len(words.intersection(claim)) for claim in matched_claims),
            default=0,
        )
        score = claim_overlap * 4 + query_overlap
        if claims and not matched_claims:
            score = 0
        if answer and "$" in answer and "$" in sentence:
            answer_numbers = {
                number.replace(",", "")
                for number in re.findall(r"\$([\d,]+)", answer)
            }
            sentence_numbers = {
                number.replace(",", "")
                for number in re.findall(r"\$([\d,]+)", sentence)
            }
            if answer_numbers.intersection(sentence_numbers):
                score += 8
            elif answer_numbers and sentence_numbers:
                score = 0
        if "inventory" in terms:
            inventory_context = any(
                term in lowered
                for term in ("inventory", "stock", "reorder", "restock")
            )
            if not inventory_context:
                score = 0
            elif "inventory" in words:
                score += 2
        if emergency_query and not words.intersection(
            {
                "emergency",
                "restock",
                "restocks",
                "shortage",
                "shortages",
                "discrepancy",
                "discrepancies",
                "escalate",
                "escalated",
            }
        ):
            score = 0
        if (
            claims
            and "approval" in terms
            and terms.intersection({"threshold", "limit", "purchase"})
            and (
                "$" not in sentence
                or "approval" not in words
                or not words.intersection({"inventory", "order", "orders"})
                or not re.search(
                    r"\b(?:approval is required|requires approval|"
                    r"orders? over)\b",
                    lowered,
                )
            )
        ):
            score = 0
        scored.append((score, index, sentence))

    if claims:
        scored = [item for item in scored if item[0] >= 8]
        if not scored:
            return ""
    elif any(score for score, _, _ in scored):
        scored = [item for item in scored if item[0]]
    ranked = sorted(scored, key=lambda item: (-item[0], item[1]))
    if claims:
        selected = []
        for claim in claims:
            match = next(
                (
                    sentence
                    for _, _, sentence in ranked
                    if len(
                        set(re.findall(r"[A-Za-z0-9]+", sentence.casefold()))
                        .intersection(claim)
                    ) >= min(5, max(2, (len(claim) + 2) // 3))
                ),
                None,
            )
            if match and match not in selected:
                selected.append(match)
        ranked_sentences = selected
    else:
        ranked_sentences = [sentence for _, _, sentence in ranked[:3]]
    excerpt = " ".join(ranked_sentences)
    if len(excerpt) <= limit:
        return excerpt

    sentence_end = max(
        excerpt.rfind(". ", 0, limit),
        excerpt.rfind("? ", 0, limit),
        excerpt.rfind("! ", 0, limit),
    )
    if sentence_end >= limit // 2:
        return excerpt[: sentence_end + 1]

    return ""


def _evidence_rank(item: Dict[str, Any], query: str, answer: str) -> tuple:
    excerpt = str(item.get("excerpt") or "").casefold()
    words = set(re.findall(r"[A-Za-z0-9]+", excerpt))
    answer_overlap = len(words.intersection(_query_terms(answer)))
    query_overlap = len(words.intersection(_query_terms(query)))
    return (-answer_overlap, -query_overlap)


def _merge_source_reference(
    evidence_item: Dict[str, Any],
    source: Any,
    page: Any,
    chunk_id: Any,
    score: Any,
) -> None:
    if (
        source == evidence_item.get("document")
        and page == evidence_item.get("page")
        and chunk_id == evidence_item.get("chunk_id")
    ):
        return

    reference = {
        key: value
        for key, value in (
            ("document", source),
            ("page", page),
            ("chunk_id", chunk_id),
            ("score", score),
        )
        if value is not None
    }
    if not reference:
        return

    references = evidence_item.setdefault("also_in", [])
    if reference not in references:
        references.append(reference)


def collect_evidence(
    state: Dict[str, Any],
    answer: str = "",
) -> List[Dict[str, Any]]:
    """Collect structured evidence produced by the agent tools."""

    evidence: List[Dict[str, Any]] = []
    query = state.get("user_query", "")
    seen_rag_excerpts: Dict[str, Dict[str, Any]] = {}

    # ---------------------------------------------------------
    # SQL evidence
    # ---------------------------------------------------------
    sql = state.get("sql_results")

    if sql:
        evidence.append(
            {
                "source": "sql",
                "summary": "SQL query results",
                "columns": sql.get("columns", []),
                "rows": sql.get("rows", []),
                "row_count": sql.get("row_count", 0),
            }
        )

    # ---------------------------------------------------------
    # RAG evidence
    # ---------------------------------------------------------
    docs = state.get("retrieved_documents", []) or []

    for doc in docs:

        if not isinstance(doc, dict):
            continue

        # -----------------------------------------------------
        # RAG result wrapper
        #
        # Example:
        # {
        #     "success": True,
        #     "results": [...]
        # }
        # -----------------------------------------------------
        if "results" in doc:

            if doc.get("success") is False:
                evidence.append(
                    {
                        "source": "rag",
                        "summary": "RAG retrieval failed",
                        "error": doc.get(
                            "error",
                            "Unknown RAG error",
                        ),
                    }
                )
                continue

            rag_results = doc.get("results", [])

            if not isinstance(rag_results, list):
                continue

            # Empty retrieval means NO evidence.
            for result in rag_results:

                if not isinstance(result, dict):
                    continue

                source = result.get("source")
                page = result.get("page")
                text = result.get("text")

                # Do not create fake "Unknown document" evidence.
                if not source and not text:
                    continue

                excerpt = _build_excerpt(text, query, answer)
                normalized_excerpt = re.sub(
                    r"\s+",
                    " ",
                    excerpt,
                ).strip().casefold()
                if not excerpt:
                    continue

                rag_evidence = {
                    "source": "rag",
                    "document": source,
                    "page": page,
                    "excerpt": excerpt,
                }
                for key in ("chunk_id", "score"):
                    if result.get(key) is not None:
                        rag_evidence[key] = result[key]
                metadata = result.get("metadata")
                if isinstance(metadata, dict):
                    rag_evidence["metadata"] = metadata
                existing = seen_rag_excerpts.get(normalized_excerpt)
                if existing is not None:
                    _merge_source_reference(
                        existing,
                        source,
                        page,
                        result.get("chunk_id"),
                        result.get("score"),
                    )
                    continue
                seen_rag_excerpts[normalized_excerpt] = rag_evidence

                rag_evidence = {
                    key: value
                    for key, value in rag_evidence.items()
                    if value is not None and value != ""
                }

                seen_rag_excerpts[normalized_excerpt] = rag_evidence
                evidence.append(rag_evidence)

            continue

        # -----------------------------------------------------
        # Direct RAG document
        # -----------------------------------------------------
        metadata = doc.get("metadata", {})

        if not isinstance(metadata, dict):
            metadata = {}

        source = (
            doc.get("source")
            or metadata.get("source")
        )

        page = (
            doc.get("page")
            or metadata.get("page")
        )

        text = (
            doc.get("text")
            or metadata.get("text")
            or ""
        )

        # Do not create evidence for an empty/invalid document.
        if not source and not text:
            continue

        excerpt = _build_excerpt(text, query, answer)
        normalized_excerpt = re.sub(r"\s+", " ", excerpt).strip().casefold()
        if not excerpt:
            continue

        rag_evidence = {
            "source": "rag",
            "document": source,
            "page": page,
            "excerpt": excerpt,
        }
        for key in ("chunk_id", "score"):
            if doc.get(key) is not None:
                rag_evidence[key] = doc[key]
        if metadata:
            rag_evidence["metadata"] = {
                key: value for key, value in metadata.items() if key != "text"
            }
        existing = seen_rag_excerpts.get(normalized_excerpt)
        if existing is not None:
            _merge_source_reference(
                existing,
                source,
                page,
                doc.get("chunk_id"),
                doc.get("score"),
            )
            continue
        rag_evidence = {
            key: value
            for key, value in rag_evidence.items()
            if value is not None and value != ""
        }

        seen_rag_excerpts[normalized_excerpt] = rag_evidence
        evidence.append(rag_evidence)

    # ---------------------------------------------------------
    # Calculator evidence
    # ---------------------------------------------------------
    calculations = state.get("calculations", {})

    if calculations:
        evidence.append(
            {
                "source": "calculator",
                "results": calculations,
            }
        )

    # ---------------------------------------------------------
    # Data analysis evidence
    # ---------------------------------------------------------
    tool_results = state.get("tool_results", {})
    data_analysis = tool_results.get("data_analysis")

    if data_analysis:
        evidence.append(
            {
                "source": "data_analysis",
                "results": data_analysis,
            }
        )

    rag_items = [item for item in evidence if item.get("source") == "rag"]
    rag_items.sort(key=lambda item: _evidence_rank(item, query, answer))
    other_items = [item for item in evidence if item.get("source") != "rag"]
    evidence = other_items + rag_items

    # ---------------------------------------------------------
    # Store evidence back into state
    # ---------------------------------------------------------
    state["evidence"] = evidence

    return evidence