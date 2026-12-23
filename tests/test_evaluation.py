from collections import Counter

from app.evaluation import evaluator
from app.evaluation.dataset import EvaluationCase, get_evaluation_dataset


def _case(**fields):
    return EvaluationCase(id="x", split="development", question="q", **fields)


def _state(ok=True, answer="", evidence=(), tools=("sql",)):
    return {"verification_result": {"ok": ok}, "final_answer": answer, "evidence": list(evidence),
            "selected_tools": list(tools)}


def _result(monkeypatch, case, state):
    monkeypatch.setattr(evaluator, "run_graph", lambda question: state)
    return evaluator.evaluate_case(case)


def test_question_set_is_large_and_has_an_unseen_part():
    cases = get_evaluation_dataset()
    assert len(cases) >= 100
    assert len({case.question.casefold() for case in cases}) == len(cases)
    for split in ("development", "held_out"):
        kinds = Counter(case.kind for case in get_evaluation_dataset(split))
        assert min(kinds[kind] for kind in ("data", "document", "refuse")) >= 10


def test_wrong_figure_shown_as_verified_is_counted(monkeypatch):
    case = _case(kind="data", figures=[238493.09])
    wrong = _state(evidence=[{"source": "sql", "rows": [(232390.95,)]}])
    right = _state(evidence=[{"source": "sql", "rows": [(238493.09,)]}])

    assert _result(monkeypatch, case, right)["passed"] is True
    assert _result(monkeypatch, case, wrong)["wrong_but_verified"] is True
    assert evaluator.evaluate_dataset([case])["wrong_figures_verified"] == 1
    assert _result(monkeypatch, case, {**wrong, "verification_result": {"ok": False}})["wrong_but_verified"] is False


def test_extra_figures_and_missing_labels_do_not_pass(monkeypatch):
    rows = [{"source": "sql", "rows": [("July 2025", 1.0), ("July 2026", 2.0)]}]
    assert not _result(monkeypatch, _case(kind="data", figures=[1]), _state(evidence=rows))["passed"]
    case = _case(kind="data", figures=[1, 2], labels=["July 2025"])
    assert not _result(monkeypatch, case, _state(evidence=[{**rows[0], "rows": [(1.0,), (2.0,)]}], answer="July 2026"))["passed"]
    assert _result(monkeypatch, case, _state(evidence=rows, answer="July 2025"))["passed"]


def test_document_answer_needs_the_right_source_and_phrase(monkeypatch):
    case = _case(kind="document", source="a.pdf", phrase="within 30 days")
    cited = [{"source": "rag", "document": "a.pdf"}]
    assert _result(monkeypatch, case, _state(answer="Within 30 days.", evidence=cited, tools=["rag"]))["passed"]
    assert not _result(monkeypatch, case, _state(answer="Within 10 days.", evidence=cited, tools=["rag"]))["passed"]


def test_refusals_and_crashes(monkeypatch):
    assert _result(monkeypatch, _case(kind="refuse"), _state(ok=False))["passed"] is True
    assert _result(monkeypatch, _case(kind="refuse"), _state(ok=True))["passed"] is False

    def crash(question):
        raise RuntimeError("broken")

    monkeypatch.setattr(evaluator, "run_graph", crash)
    result = evaluator.evaluate_case(_case(kind="refuse"))
    assert result["passed"] is False and "broken" in result["answer"]


def test_command_fails_when_a_score_is_below_its_limit(monkeypatch):
    monkeypatch.setattr("sys.argv", ["evaluator", "--quiet"])
    summary = {"total": 1, "correct_rate": 1.0, "refused_rate": 1.0, "wrong_figures_verified": 0, "results": []}
    monkeypatch.setattr(evaluator, "evaluate_dataset", lambda cases: summary)
    assert evaluator.main() == 0
    for worse in ({"correct_rate": 0.8}, {"refused_rate": 0.8}, {"wrong_figures_verified": 1}):
        monkeypatch.setattr(evaluator, "evaluate_dataset", lambda cases, worse=worse: {**summary, **worse})
        assert evaluator.main() == 1
