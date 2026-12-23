"""Score the agent on the labelled questions.

Run `python -m app.evaluation.evaluator` to print the scores. The command fails
when a score is below its limit, which is how CI stops a change that makes
answers worse.
"""
from __future__ import annotations

import argparse
import math
import sys
from typing import Any, Dict, List, Mapping

from app.agent.graph import run_graph
from app.evaluation.dataset import EvaluationCase, get_evaluation_dataset

# For each part: the lowest accepted share of answerable questions answered correctly, and of
# unanswerable questions refused. The held-out limits sit just below the score of the first run
# on questions that were never used for tuning. Raise them when the score rises. The goal is 0.95.
# The same 2 held-out questions are wrongly answered as before, but of 19 instead of 20: the question about
# an exclusion now has an answer, so it left this group.
LIMITS = {"development": (0.95, 0.95), "held_out": (0.85, 0.89)}


def _figures(state: Mapping[str, Any]) -> List[float]:
    """Return every figure in the evidence. Years in group labels are text, so they are left out."""
    found: List[float] = []
    for item in state.get("evidence") or []:
        for row in item.get("rows") or []:
            found += [float(value) for value in row if isinstance(value, (int, float))]
        for calculation in (item.get("results") or {}).values() if item.get("source") == "calculator" else []:
            if isinstance(calculation.get("value"), (int, float)):
                found.append(float(calculation["value"]))
    return found


def _shown(state: Mapping[str, Any]) -> str:
    """Return all text of the reply: the answer, the names in its rows and the quoted source sentences."""
    parts = [str(state.get("final_answer") or "")]
    for item in state.get("evidence") or []:
        parts += [str(value) for row in item.get("rows") or [] for value in row if isinstance(value, str)]
        parts += item.get("sentences") or []
    return "\n".join(parts)


def _same(left: List[float], right: List[float]) -> bool:
    """Both lists hold the same figures, to the nearest cent."""
    def covers(first: List[float], second: List[float]) -> bool:
        return all(any(math.isclose(a, b, abs_tol=0.0101) for b in second) for a in first)
    return bool(left) and covers(left, right) and covers(right, left)


def evaluate_case(case: EvaluationCase) -> Dict[str, Any]:
    """Ask one question and compare the answer with what was expected."""
    try:
        state = run_graph(case.question)
    except Exception as error:
        return {"id": case.id, "question": case.question, "kind": case.kind, "passed": False,
                "verified": False, "wrong_but_verified": False, "tools": [], "answer": f"Agent failed: {error}"}
    verified = bool((state.get("verification_result") or {}).get("ok"))
    answer = str(state.get("final_answer") or "")
    shown = _shown(state)
    if case.kind == "refuse":
        passed = not verified
    elif case.kind == "document":
        cited = {item.get("document") for item in state.get("evidence") or []}
        passed = verified and case.source in cited and case.phrase.casefold() in shown.casefold()
    else:
        passed = verified and _same(_figures(state), case.figures) and all(label in shown for label in case.labels)
    return {
        "id": case.id, "question": case.question, "kind": case.kind, "passed": passed, "verified": verified,
        "wrong_but_verified": verified and not passed, "tools": state.get("selected_tools") or [], "answer": answer,
    }


def evaluate_dataset(cases: List[EvaluationCase]) -> Dict[str, Any]:
    results = [evaluate_case(case) for case in cases]

    def rate(kinds: set[str]) -> float:
        chosen = [result["passed"] for result in results if result["kind"] in kinds]
        return sum(chosen) / len(chosen) if chosen else 1.0

    return {
        "total": len(results),
        "correct_rate": rate({"data", "document"}),
        "refused_rate": rate({"refuse"}),
        "wrong_figures_verified": sum(
            result["wrong_but_verified"] and "rag" not in result["tools"] for result in results),
        "results": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=["development", "held_out"], help="Score only one part")
    parser.add_argument("--quiet", action="store_true", help="Do not list the questions that failed")
    arguments = parser.parse_args()
    failed = False
    for split in [arguments.split] if arguments.split else ["development", "held_out"]:
        summary = evaluate_dataset(get_evaluation_dataset(split))
        print(f"{split}: {summary['total']} questions, {summary['correct_rate']:.1%} of answerable correct, "
              f"{summary['refused_rate']:.1%} of unanswerable refused, "
              f"{summary['wrong_figures_verified']} wrong figures shown as verified")
        # Held-out failures are listed only on request, because reading them invites tuning on them.
        if not arguments.quiet and (split != "held_out" or arguments.split):
            for result in summary["results"]:
                if not result["passed"]:
                    print(f"  {result['id']} {result['question']}\n      {' '.join(result['answer'].split())[:300]}")
        correct, refused = LIMITS[split]
        failed = failed or (summary["correct_rate"] < correct or summary["refused_rate"] < refused
                            or summary["wrong_figures_verified"] > 0)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
