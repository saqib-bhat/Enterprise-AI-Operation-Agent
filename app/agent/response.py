from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from app.llm.factory import get_provider
from app.llm.providers import MockProvider
from app.rag.ingestion import join_wrapped_pdf_lines


# ---------------------------------------------------------
# Text cleanup
# ---------------------------------------------------------
def _clean_text(text: str) -> str:
    """Clean encoding artifacts while preserving useful line breaks."""
    if not text:
        return ""

    replacements = {
        "â€“": "–",
        "â€”": "—",
        "â€™": "'",
        "â€œ": '"',
        "â€\x9d": '"',
        "â€¦": "...",
        "â¯": " ",
        "Ã—": "x",
        "Â": "",
        "\xa0": " ",
        "\ufeff": "",
    }
    for source, replacement in replacements.items():
        text = text.replace(source, replacement)

    text = join_wrapped_pdf_lines(
        text.replace("\r\n", "\n").replace("\r", "\n")
    )
    text = text.replace("\\`", "")

    # Remove repeated generated-document headers and page markers.
    text = re.sub(
        r"Rewritten operating document\s*[—-].*?"
        r"(?:source policy requirements|source policy)\s*",
        "",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(r"\bPage\s+\d+\b", "", text, flags=re.IGNORECASE)

    # Repair common extraction artifacts.
    text = re.sub(r"(?<=[a-z])(?=[A-Z][a-z])", " ", text)
    text = re.sub(r"(?<=[.!?])(?=[A-Z0-9])", " ", text)
    text = re.sub(r"(?<=,)(?=[A-Za-z])", " ", text)

    # Separate numbered headings from preceding text.
    text = re.sub(
        r"[ \t]+(?=\d{1,2}\.\s+[A-Z][A-Za-z /&()\-]{2,55})",
        "\n",
        text,
    )

    lines = []
    for line in text.splitlines():
        line = re.sub(r"[ \t]+", " ", line).strip()
        if line:
            lines.append(line)

    cleaned = "\n".join(lines)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def _unique_texts(documents: list) -> List[str]:
    """Clean document chunks and remove exact duplicate chunks."""
    texts = []
    seen = set()

    for doc in documents or []:
        if not isinstance(doc, dict):
            continue

        if doc.get("success") is False:
            error = doc.get("error", "unknown error")
            return [f"RAG retrieval failed: {error}"]

        raw_text = doc.get("text") or doc.get("content") or doc.get("excerpt")
        if not isinstance(raw_text, str):
            continue

        text = _clean_text(raw_text)
        if not text:
            continue

        normalized = re.sub(r"\s+", " ", text).strip().casefold()
        if normalized not in seen:
            seen.add(normalized)
            texts.append(text)

    return texts


def _sentences_from_text(text: str) -> List[str]:
    """Split cleaned text into readable sentence-sized pieces."""
    text = _clean_text(text)
    if not text:
        return []

    text = re.sub(
        r"(?<!^)\s+(\d{1,2}\.\s+[A-Z][A-Za-z /&()\-]{2,55})",
        r"\n\1",
        text,
    )
    pieces = re.split(r"(?<=[.!?])\s+|\n+", text)

    sentences = []
    for piece in pieces:
        piece = re.sub(r"\s+", " ", piece).strip(" \t\n-•")
        piece = _strip_heading_fragment(piece)
        if piece and len(piece) > 2 and not _is_noisy_policy_sentence(piece):
            sentences.append(piece)
    return sentences


def _strip_heading_fragment(sentence: str) -> str:
    """Remove a known section heading accidentally joined to its first sentence."""
    patterns = (
        r"^Reorder Thresholds?\s+(?=(?:Maintain|When|If|Set|Keep)\b)",
        r"^Purchase Approval\s+(?=(?:Approval|All|Any|Orders?|Purchases?)\b)",
        r"^Stock Variance and Reconciliation\s+(?=(?:Investigate|Reconcile|Record|Document)\b)",
        r"^Escalation and Emergency Restocking\s+(?=(?:Escalate|For|Document|Notify)\b)",
        r"^Emergency Restocking\s+(?=(?:For|Document|Escalate|Notify)\b)",
    )
    cleaned = sentence.strip()
    for pattern in patterns:
        cleaned = re.sub(pattern, "", cleaned, flags=re.IGNORECASE).strip()
    return cleaned


def _is_noisy_policy_sentence(sentence: str) -> bool:
    """Reject flattened warehouse/table rows that are not useful policy prose."""
    text = re.sub(r"\s+", " ", sentence).strip()
    if not text:
        return True

    normalized = text.casefold()
    if any(
        marker in normalized
        for marker in (
            "current warehouse position",
            "warehouse recorded quantity",
            "recorded cost wh-a",
            "rawmaterials",
        )
    ):
        return True

    compact = re.sub(r"\s+", "", text)
    digit_count = sum(character.isdigit() for character in compact)
    letter_count = sum(character.isalpha() for character in compact)

    if len(compact) >= 28 and digit_count > letter_count:
        return True

    joined_table_tokens = re.findall(r"[A-Za-z]{4,}\d{3,}[A-Za-z]*", text)
    return len(joined_table_tokens) >= 2


def _deduplicate_sentences(sentences: List[str]) -> List[str]:
    """Remove repeated sentence fragments without changing their order."""
    result = []
    seen = set()

    for sentence in sentences:
        normalized = re.sub(r"\s+", " ", sentence).strip().casefold()
        if normalized and normalized not in seen:
            seen.add(normalized)
            result.append(sentence.strip())

    return result


# ---------------------------------------------------------
# SQL and calculation summaries
# ---------------------------------------------------------
def _build_sql_summary(sql_results: Dict[str, Any]) -> str:
    """Build a readable SQL summary while preserving raw column names."""
    if not sql_results or not sql_results.get("success"):
        return "SQL query did not succeed."

    columns = sql_results.get("columns") or []
    rows = sql_results.get("rows") or []
    if not columns or not rows:
        return "The query succeeded but returned no rows."

    summaries = []
    for row in rows:
        if isinstance(row, dict):
            pairs = list(row.items())
        elif isinstance(row, (list, tuple)):
            pairs = list(zip(columns, row))
        else:
            continue

        for column, value in pairs:
            if value is None:
                continue

            raw_label = str(column).strip()
            friendly_label = raw_label.replace("_", " ").title()

            if friendly_label != raw_label:
                summaries.append(
                    f"{raw_label}: {value} ({friendly_label}: {value})"
                )
            else:
                summaries.append(f"{raw_label}: {value}")

    return "; ".join(summaries) if summaries else "No data returned."


def _build_calculator_summary(calculations: Dict[str, Any]) -> str:
    """Build a summary from calculator results."""
    if not calculations:
        return ""

    parts = []
    for operation, result in calculations.items():
        if isinstance(result, dict) and result.get("success"):
            value = result.get("value")
            if value is not None:
                label = str(operation).replace("_", " ").strip().title()
                parts.append(f"{label}: {value}")

    return "; ".join(parts)


def _build_analysis_summary(
    data_analysis: Optional[Dict[str, Any]],
) -> str:
    """Build a readable summary from data-analysis results."""
    if not data_analysis or not data_analysis.get("success"):
        return "Data analysis did not succeed."

    rows = data_analysis.get("data") or []
    if not rows:
        return "No analysis data returned."

    lines = []
    for row in rows:
        if isinstance(row, dict):
            parts = [
                f"{str(key).replace('_', ' ').title()}: {value}"
                for key, value in row.items()
            ]
            lines.append("- " + "; ".join(parts))

    return "\n".join(lines) if lines else "No analysis data returned."
# ---------------------------------------------------------
# RAG summaries and policy answers
# ---------------------------------------------------------
def _build_rag_summary(retrieved_documents: list) -> str:
    """Combine cleaned, unique retrieved document chunks."""
    texts = _unique_texts(retrieved_documents)

    if not texts:
        return "No document content available."

    if len(texts) == 1 and texts[0].startswith("RAG retrieval failed:"):
        return texts[0]

    return "\n\n".join(texts)


def _is_generic_policy_sentence(sentence: str) -> bool:
    """Filter document boilerplate that does not answer a policy question."""
    normalized = re.sub(r"\s+", " ", sentence).strip().casefold()

    boilerplate = (
        "purpose this policy defines",
        "this policy defines",
        "this document defines",
        "this sop defines",
        "the purpose of this policy",
        "rewritten operating document",
        "inventory control policy",
        "review the source excerpts",
        "here are the relevant requirements found",
    )

    return any(phrase in normalized for phrase in boilerplate)


def _select_relevant_sentences(
    query: str,
    sentences: List[str],
    keywords: tuple,
    limit: int = 8,
) -> List[str]:
    """Select relevant source sentences without generating new facts."""
    query_words = {
        word
        for word in re.findall(r"[a-z0-9$]+", query.lower())
        if len(word) > 2
    }

    scored = []

    for index, sentence in enumerate(sentences):
        sentence = _strip_heading_fragment(sentence)

        if (
            not sentence
            or _is_generic_policy_sentence(sentence)
            or _is_noisy_policy_sentence(sentence)
        ):
            continue

        normalized = sentence.casefold()
        keyword_matches = sum(
            1 for keyword in keywords if keyword in normalized
        )
        query_matches = sum(
            1 for word in query_words if word in normalized
        )

        if keyword_matches:
            scored.append(
                (keyword_matches * 3 + query_matches, index, sentence)
            )

    scored.sort(key=lambda item: (-item[0], item[1]))

    selected = []
    seen = set()

    for _, _, sentence in scored:
        normalized = re.sub(r"\s+", " ", sentence).strip().casefold()

        if normalized in seen:
            continue

        seen.add(normalized)
        selected.append(sentence)

        if len(selected) >= limit:
            break

    selected.sort(key=lambda sentence: sentences.index(sentence))
    return selected


def _build_policy_answer(
    query: str,
    retrieved_documents: list,
) -> Optional[str]:
    """Build a focused, source-grounded answer for inventory policy questions."""
    q = re.sub(r"\s+", " ", query.lower()).strip()

    inventory_terms = (
        "reorder",
        "inventory policy",
        "stock policy",
        "minimum stock",
        "restock",
        "stock threshold",
        "inventory order",
        "purchase approval",
        "approval threshold",
        "approval limit",
        "stock discrepanc",
        "stock varianc",
        "reconciliation",
        "physical stock",
        "recorded stock",
        "inventory shortage",
        "inventory control",
    )

    if not any(term in q for term in inventory_terms):
        return None

    raw_text = _build_rag_summary(retrieved_documents)
    if (
        not raw_text
        or raw_text.startswith("RAG retrieval failed:")
        or raw_text == "No document content available."
    ):
        return (
            "The available inventory-policy evidence is insufficient "
            "to answer this question."
        )

    sentences = _deduplicate_sentences(_sentences_from_text(raw_text))

    # Remove headings accidentally joined to the beginning of a sentence.
    cleaned_sentences = []
    heading_prefixes = (
        "inventory control policy",
        "vendor management & procurement policy",
        "reorder thresholds",
        "maximum stock control",
        "purchase approval",
        "stock variance and reconciliation",
        "monthly cycle counts",
        "inventory governance",
        "escalation and emergency restocking",
        "records and accountability",
        "purpose and scope",
        "purpose this policy defines",
    )

    for sentence in sentences:
        sentence = sentence.strip(" \t-•")
        lowered = sentence.casefold()

        for heading in heading_prefixes:
            if lowered.startswith(heading + " "):
                sentence = sentence[len(heading):].strip(" :-—")
                lowered = sentence.casefold()
            elif lowered.strip(" :-—") == heading:
                sentence = ""
                lowered = ""

        if len(sentence) < 20:
            continue

        # Reject visibly corrupted table fragments and clipped text.
        if re.search(r"`[^`]{0,100}(?:[A-Z]{2,}|\\$)?", sentence):
            if re.search(r"`[^`]*$", sentence):
                continue

        if re.search(r"\b(?:Components|Recorded Cost)\s+\d+\s+\d+", sentence):
            continue

        if sentence.count("$") > 2:
            continue

        # Avoid incomplete sentences and document boilerplate.
        if sentence.endswith(("...", "…", ":", ";", " and", " or", " with")):
            continue

        if _is_generic_policy_sentence(sentence):
            continue

        # Skip document-purpose and introductory text that leaks into topic answers.
        if re.match(
            r"^(?:purpose|purpose and scope|records and accountability)\b",
            sentence,
            flags=re.IGNORECASE,
        ):
            continue

        cleaned_sentences.append(sentence)

    sentences = _deduplicate_sentences(cleaned_sentences)
    if not sentences:
        return None

    # Determine the specific intent before selecting evidence.
    asks_approval = any(
        term in q
        for term in (
            "approval threshold",
            "approval limit",
            "purchase approval",
            "approval required",
            "approval is required",
            "over what amount",
            "over what value",
            "over $",
            "inventory orders",
            "purchase orders",
        )
    ) and any(term in q for term in ("approval", "amount", "value", "$", "orders"))

    asks_emergency = any(
        term in q
        for term in (
            "emergency restock",
            "emergency restocking",
            "emergency replenishment",
            "restocking required",
            "restock urgently",
            "inventory shortage",
        )
    )

    asks_discrepancy = any(
        term in q
        for term in (
            "discrepancy",
            "discrepancies",
            "variance",
            "reconciliation",
            "physical stock",
            "recorded stock",
        )
    )

    asks_reorder = any(
        term in q
        for term in (
            "reorder threshold",
            "reorder level",
            "minimum stock",
            "stock threshold",
            "when to reorder",
        )
    )

    if asks_approval:
        matches = [
            sentence for sentence in sentences
            if (
                (
                    "approval is required" in sentence.casefold()
                    or "requires approval" in sentence.casefold()
                    or "approval required" in sentence.casefold()
                )
                and (
                    "$" in sentence
                    or re.search(r"\b\d[\d,]*(?:\.\d+)?\b", sentence)
                )
                and "inventory" in sentence.casefold()
            )
        ]

        if matches:
            return (
                "Based on the retrieved policy:\n\n"
                + "\n".join(f"- {sentence}" for sentence in matches[:2])
            )

        return (
            "The retrieved policy excerpts do not provide a sufficiently "
            "clear approval threshold to confirm the required amount."
        )

    keywords: tuple[str, ...]
    if asks_emergency:
        keywords = (
            "emergency restock",
            "emergency restocking",
            "shortage",
            "shortages",
            "required quantity",
            "business impact",
            "selected vendor",
            "approval before",
            "purchase order",
        )
        heading = "Emergency restocking"

    elif asks_discrepancy:
        keywords = (
            "variance",
            "reconciliation",
            "physical stock",
            "recorded stock",
            "counted quantity",
            "corrective action",
            "authorized adjustment",
            "material variances",
        )
        heading = "Stock discrepancies"

    elif asks_reorder:
        keywords = (
            "reorder threshold",
            "minimum stock",
            "available stock",
            "purchasing review",
            "open purchase orders",
            "current quantity",
        )
        heading = "Reorder thresholds"

    else:
        # A broad inventory-policy question may need multiple sections.
        sections = [
            (
                "Reorder thresholds",
                ("reorder threshold", "minimum stock", "available stock"),
            ),
            (
                "Purchase approval",
                ("approval is required", "purchase approval", "$10,000", "10000"),
            ),
            (
                "Stock discrepancies",
                ("variance", "reconciliation", "physical stock", "recorded stock"),
            ),
            (
                "Emergency restocking",
                ("emergency restock", "shortage", "shortages", "escalate"),
            ),
        ]

        output = []
        used = set()

        for section_heading, section_keywords in sections:
            selected = [
                sentence for sentence in sentences
                if any(term in sentence.casefold() for term in section_keywords)
                and not _is_generic_policy_sentence(sentence)
            ]

            unique = []
            for sentence in selected:
                key = sentence.casefold()
                if key not in used:
                    used.add(key)
                    unique.append(sentence)
                if len(unique) == 2:
                    break

            if unique:
                output.append(
                    f"**{section_heading}**\n\n"
                    + "\n".join(f"- {item}" for item in unique)
                )

        if not output:
            return (
                "The available inventory-policy evidence is insufficient "
                "to answer this question."
            )

        return "Based on the retrieved inventory policy:\n\n" + "\n\n".join(output)

    selected = [
        sentence for sentence in sentences
        if any(term in sentence.casefold() for term in keywords)
    ]

    # Preserve source order and avoid repeated content.
    selected = _deduplicate_sentences(selected)[:4]

    if not selected:
        return (
            f"The available evidence is insufficient to answer the "
            f"question about {heading.lower()}."
        )

    return (
        f"Based on the retrieved inventory policy — {heading}:\n\n"
        + "\n".join(f"- {sentence}" for sentence in selected)
    )


def _build_query_focused_rag_answer(
    query: str,
    retrieved_documents: list,
) -> str:
    """Build a short answer from relevant sentences, never whole RAG chunks."""
    raw_text = _build_rag_summary(retrieved_documents)
    if (
        not raw_text
        or raw_text.startswith("RAG retrieval failed:")
        or raw_text == "No document content available."
    ):
        return "The available evidence is insufficient to answer this question."

    stop_words = {
        "about", "after", "before", "could", "does", "from", "have",
        "into", "should", "their", "there", "these", "those", "through",
        "what", "when", "where", "which", "while", "would", "your",
    }
    query_terms = {
        word.casefold()
        for word in re.findall(r"[A-Za-z0-9$]+", query)
        if len(word) > 2 and word.casefold() not in stop_words
    }
    sentences = _deduplicate_sentences(_sentences_from_text(raw_text))
    relevant = []
    for sentence in sentences:
        if (
            len(sentence) < 20
            or _is_generic_policy_sentence(sentence)
            or sentence.endswith(("...", "…", ":", ";"))
        ):
            continue
        words = set(re.findall(r"[A-Za-z0-9$]+", sentence.casefold()))
        score = len(words.intersection(query_terms))
        if score:
            relevant.append((score, sentence))

    relevant.sort(key=lambda item: -item[0])
    selected = [sentence for _, sentence in relevant[:4]]
    if not selected:
        return "The available evidence is insufficient to answer this question."

    return (
        "Based on the retrieved evidence:\n\n"
        + "\n".join(f"- {sentence}" for sentence in selected)
    )


def _build_grounding_prompt(
    query: str,
    selected_tools: list,
    sql_results: Optional[Dict],
    calculations: Optional[Dict],
    data_analysis: Optional[Dict],
    retrieved_documents: Optional[list],
    evidence: Optional[list],
) -> str:
    """Build a grounded prompt using actual tool results."""
    parts = [
        f"Question: {query}",
        "",
        "TOOL RESULTS:",
    ]

    if sql_results and sql_results.get("success"):
        parts.append("SQL Data:")
        parts.append(_build_sql_summary(sql_results))

    if calculations:
        calculation_summary = _build_calculator_summary(calculations)

        if calculation_summary:
            parts.append("Calculations:")
            parts.append(calculation_summary)

    if data_analysis:
        parts.append("Data Analysis:")
        parts.append(_build_analysis_summary(data_analysis))

    if retrieved_documents:
        parts.append("Retrieved Documents:")
        parts.append(_build_rag_summary(retrieved_documents))

    parts.extend(
        [
            "",
            "TOOLS USED: "
            + (", ".join(selected_tools) if selected_tools else "None"),
            "",
            "INSTRUCTIONS:",
            "- Answer the exact user question.",
            "- Use only the supplied tool results as factual evidence.",
            "- Do not invent figures, policy requirements, or missing details.",
            "- If evidence is incomplete, explicitly state that limitation.",
            "- Use readable headings, bullets, and paragraph breaks.",
            "- Preserve relevant thresholds, conditions, and exceptions.",
            "- Avoid repeating document headers or duplicate passages.",
            "- Do not mention internal implementation details.",
            "",
            "Answer:",
        ]
    )

    return "\n".join(parts)
# ---------------------------------------------------------
# Main response generation
# ---------------------------------------------------------
def generate_response(
    state: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """Generate a grounded answer from verified tool results."""
    query = state.get("user_query", "")
    selected_tools = state.get("selected_tools", [])
    sql_results = state.get("sql_results")
    calculations = state.get("calculations")
    data_analysis = (state.get("tool_results") or {}).get("data_analysis")
    retrieved_documents = state.get("retrieved_documents", [])
    evidence = state.get("evidence", [])
    verification_result = state.get("verification_result", {})

    # Do not generate an answer if verification failed.
    if not verification_result.get("ok", False):
        return {
            "Answer": (
                "A verified answer could not be generated from the "
                "available tool results. Please review the evidence."
            ),
            "Key Findings": [],
            "Evidence": evidence,
            "Sources": [
                item.get("source")
                for item in evidence
                if isinstance(item, dict) and item.get("source")
            ],
            "Tools Used": selected_tools,
            "Limitations": (
                "Verification failed; the answer could not be confirmed."
            ),
        }

    prompt = _build_grounding_prompt(
        query=query,
        selected_tools=selected_tools,
        sql_results=sql_results,
        calculations=calculations,
        data_analysis=data_analysis,
        retrieved_documents=retrieved_documents,
        evidence=evidence,
    )

    # MockProvider echoes the prompt; deterministic fallbacks are used instead.
    llm_answer = None

    try:
        provider = get_provider()

        if (
            provider
            and not isinstance(provider, MockProvider)
            and (not retrieved_documents or sql_results)
        ):
            response = provider.generate(prompt)
            response_text = (response or {}).get("text")

            if isinstance(response_text, str) and response_text.strip():
                llm_answer = response_text.strip()

    except Exception:
        llm_answer = None

    key_findings = []

    for item in evidence:
        if not isinstance(item, dict):
            continue

        source = item.get("source")
        summary = item.get("summary") or item.get("results") or item.get("doc")

        if source or summary:
            key_findings.append(
                {
                    "source": source,
                    "summary": (
                        summary
                        if isinstance(summary, (str, dict))
                        else str(summary)
                    ),
                }
            )

    if llm_answer:
        final_answer = llm_answer

    elif sql_results and sql_results.get("success"):
        final_answer = (
            "The following results were returned by the database.\n\n"
            + _build_sql_summary(sql_results)
        )

    elif retrieved_documents:
        policy_answer = _build_policy_answer(
            query=query,
            retrieved_documents=retrieved_documents,
        )

        if policy_answer:
            final_answer = policy_answer

        else:
            final_answer = _build_query_focused_rag_answer(
                query,
                retrieved_documents,
            )

    elif data_analysis and data_analysis.get("success"):
        final_answer = (
            "Data Analysis:\n\n"
            + _build_analysis_summary(data_analysis)
        )

    elif calculations:
        calculation_summary = _build_calculator_summary(calculations)

        final_answer = (
            f"Calculation results:\n\n{calculation_summary}"
            if calculation_summary
            else "Calculations were performed but returned no result."
        )

    else:
        final_answer = (
            "The query was processed, but the available tool results "
            "did not contain enough information to provide a factual answer."
        )

    return {
        "Answer": final_answer,
        "Key Findings": key_findings,
        "Evidence": evidence,
        "Sources": [
            item.get("source")
            for item in evidence
            if isinstance(item, dict) and item.get("source")
        ],
        "Tools Used": selected_tools,
        "Limitations": (
            "Answers are grounded in retrieved tool results. "
            "Missing or incomplete source material may limit completeness."
        ),
    }