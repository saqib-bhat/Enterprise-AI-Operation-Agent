from __future__ import annotations

import re
from typing import Dict, Any

from app.config import settings


def verify(state: Dict[str, Any]) -> Dict[str, Any]:
    """Perform lightweight verification of claims against tool evidence."""

    previous_verification = state.get("verification_result", {})
    attempts = previous_verification.get("attempts", 0)

    if attempts >= settings.max_verification_attempts:
        return {
            "ok": False,
            "reasons": ["max_attempts_exceeded"],
            "attempts": attempts + 1,
        }

    evidence = state.get("evidence", []) or []
    tool_results = state.get("tool_results", {}) or {}
    selected_tools = state.get("selected_tools", []) or []

    ok = bool(selected_tools)
    reasons = []

    if not selected_tools:
        reasons.append("No tool was selected for this request")

    # ---------------------------------------------------------
    # Tool execution checks
    # ---------------------------------------------------------
    for tool in selected_tools:

        tool_result = tool_results.get(tool, {})

        # Calculator stores results per operation.
        if tool == "calculator":

            if not isinstance(tool_result, dict) or not tool_result:
                ok = False
                reasons.append(
                    "Tool 'calculator' did not succeed"
                )
                continue

            for operation_result in tool_result.values():

                if (
                    not isinstance(operation_result, dict)
                    or not operation_result.get("success", False)
                ):
                    ok = False
                    reasons.append(
                        "Tool 'calculator' did not succeed"
                    )
                    break

        # All other tools use a top-level success field.
        elif isinstance(tool_result, dict):

            if not tool_result.get("success", False):
                ok = False
                reasons.append(
                    f"Tool '{tool}' did not succeed"
                )

    # ---------------------------------------------------------
    # Calculator evidence
    # ---------------------------------------------------------
    if state.get("calculations"):

        has_calculator_evidence = any(
            isinstance(item, dict)
            and item.get("source") == "calculator"
            for item in evidence
        )

        if not has_calculator_evidence:
            ok = False
            reasons.append(
                "Calculation results missing from evidence"
            )

    # ---------------------------------------------------------
    # RAG verification
    # ---------------------------------------------------------
    if "rag" in selected_tools:

        rag_result = tool_results.get("rag", {})

        # RAG itself must execute successfully.
        if not isinstance(rag_result, dict):
            ok = False
            reasons.append(
                "RAG returned an invalid result"
            )

        elif not rag_result.get("success", False):
            ok = False
            reasons.append(
                "RAG retrieval failed"
            )

        else:

            rag_results = rag_result.get("results", [])

            # A successful RAG call with zero documents is
            # valid execution but insufficient evidence.
            if not isinstance(rag_results, list):
                ok = False
                reasons.append(
                    "RAG returned invalid results"
                )

            elif len(rag_results) == 0:
                ok = False
                reasons.append(
                    "RAG retrieval succeeded but returned "
                    "no relevant documents"
                )

            else:

                # Verify that the retrieved documents were
                # actually converted into evidence.
                rag_evidence = [
                    item
                    for item in evidence
                    if (
                        isinstance(item, dict)
                        and item.get("source") == "rag"
                    )
                ]

                if not rag_evidence:
                    ok = False
                    reasons.append(
                        "RAG results are missing from evidence"
                    )

    # ---------------------------------------------------------
    # SQL verification
    # ---------------------------------------------------------
    if "sql" in selected_tools:

        sql_results = state.get("sql_results")

        if not sql_results:
            ok = False
            reasons.append(
                "SQL selected but no results"
            )

        elif (
            isinstance(sql_results, dict)
            and not sql_results.get("success", False)
        ):
            ok = False
            reasons.append(
                "SQL execution failed"
            )

    # ---------------------------------------------------------
    # Final verification result
    # ---------------------------------------------------------
    result = {
        "ok": ok,
        "reasons": reasons,
        "attempts": attempts + 1,
    }

    state["verification_result"] = result

    return result


def verify_answer(state: Dict[str, Any]) -> Dict[str, Any]:
    """Check the generated RAG answer for relevance, support, and quality."""
    result = dict(state.get("verification_result", {}) or {})
    selected_tools = state.get("selected_tools", []) or []
    if (
        not result.get("ok", False)
        or "rag" not in selected_tools
    ):
        return result

    answer = str(state.get("final_answer") or "").strip()
    query = str(state.get("user_query") or "").casefold()
    reasons = list(result.get("reasons", []))
    answer_lower = answer.casefold()

    def reject(reason: str) -> None:
        if reason not in reasons:
            reasons.append(reason)

    insufficient = (
        "evidence is insufficient" in answer_lower
        or "insufficient to support an answer" in answer_lower
    )
    if not answer:
        reject("Generated answer is empty")
    if "\\n" in answer:
        reject("Answer contains literal newline escape sequences")
    if len(answer) > 2400 or "rewritten operating document" in answer_lower:
        reject("Answer appears to contain a raw document dump")
    if answer.count("...") > 2 or re.search(r"\b[A-Za-z]{4,}\d{3,}", answer):
        reject("Answer contains incomplete or malformed source text")

    body_lines = [
        re.sub(r"^[#>*\-\s]+", "", line).strip()
        for line in answer.splitlines()
    ]
    body_lines = [
        line for line in body_lines
        if line
        and not line.casefold().startswith("based on the retrieved")
        and not (line.startswith("**") and line.endswith("**"))
    ]
    normalized_lines = [
        re.sub(r"\s+", " ", line).casefold().strip(" .")
        for line in body_lines
    ]
    if len(normalized_lines) != len(set(normalized_lines)):
        reject("Answer contains duplicate sections or claims")

    if (
        "emergency" in query
        and any(
            phrase in answer_lower
            for phrase in (
                "material variances should be escalated",
                "authorized adjustment process",
                "stock variance and reconciliation",
            )
        )
    ):
        reject("Answer includes an unrelated stock-variance policy section")

    if not insufficient:
        query_terms = {
            term
            for term in re.findall(r"[a-z0-9$]+", query)
            if len(term) >= 4
            and term not in {
                "what", "when", "where", "which", "should", "does",
                "from", "with", "that", "this", "required",
            }
        }
        answer_terms = set(re.findall(r"[a-z0-9$]+", answer_lower))
        if query_terms and not query_terms.intersection(answer_terms):
            reject("Answer does not address the user question")

        source_parts = []
        rag_evidence_parts = []
        for item in state.get("evidence", []) or []:
            if not isinstance(item, dict):
                continue
            if item.get("source") == "rag":
                excerpt = str(item.get("excerpt") or "")
                if excerpt.strip():
                    rag_evidence_parts.append(excerpt)
                    source_parts.append(excerpt)
            elif item.get("source") == "sql":
                source_parts.append(str(item.get("columns", [])))
                source_parts.append(str(item.get("rows", [])))
        source_text = " ".join(source_parts).casefold()
        source_tokens = set(re.findall(r"[a-z0-9]+", source_text))
        source_numbers = {
            number.replace(",", "")
            for number in re.findall(r"\$?\b\d[\d,]*(?:\.\d+)?\b", source_text)
        }

        if not source_text.strip():
            reject("Displayed evidence contains no readable supporting text")
        elif insufficient:
            if not rag_evidence_parts:
                reject("No relevant RAG evidence supports an answer")
        else:
            stop_words = {
                "about", "after", "also", "before", "from", "have", "into",
                "only", "over", "should", "that", "their", "there", "these",
                "this", "through", "under", "with",
            }
            claim_lines = [
                line for line in body_lines
                if line and not line.casefold().startswith("the available evidence")
                and not line.casefold().startswith(
                    "the following results were returned by the database"
                )
            ]
            for line in claim_lines:
                claim_tokens = {
                    token
                    for token in re.findall(r"[a-z0-9]+", line.casefold())
                    if len(token) >= 4 and token not in stop_words
                }
                if not claim_tokens:
                    continue
                overlap = len(claim_tokens.intersection(source_tokens))
                required_overlap = min(
                    3,
                    max(2, (len(claim_tokens) + 3) // 4),
                )
                if overlap < required_overlap:
                    reject(
                        "Answer contains claims not supported by displayed evidence"
                    )
                    break

            answer_numbers = {
                number.replace(",", "")
                for number in re.findall(
                    r"\$?\b\d[\d,]*(?:\.\d+)?\b",
                    answer_lower,
                )
            }
            if not answer_numbers.issubset(source_numbers):
                reject("Answer includes numeric claims absent from displayed evidence")

    result["ok"] = not reasons
    result["reasons"] = reasons
    state["verification_result"] = result
    return result