"""The labelled questions the agent is scored on.

The file is built by scripts/build_evaluation_set.py, which works out every
expected figure from the CSV files without using the agent.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import List, Literal

from pydantic import BaseModel, ConfigDict

QUESTIONS = Path(__file__).with_name("questions.json")


class EvaluationCase(BaseModel):
    id: str
    split: Literal["development", "held_out"]
    kind: Literal["data", "document", "refuse"]
    question: str
    # Data questions: exactly these figures, and these names in the answer.
    figures: List[float] = []
    labels: List[str] = []
    # Document questions: the document that must be cited and a phrase that must be quoted.
    source: str = ""
    phrase: str = ""
    model_config = ConfigDict(extra="forbid")


def get_evaluation_dataset(split: str | None = None) -> List[EvaluationCase]:
    cases = [EvaluationCase.model_validate(item) for item in json.loads(QUESTIONS.read_text(encoding="utf-8"))]
    return [case for case in cases if split in (None, case.split)]
