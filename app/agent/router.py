from __future__ import annotations

from typing import List, Dict, Any
from app.config import settings

ALLOWED_TOOLS = {"sql", "rag", "calculator", "data_analysis"}


def route(plan: List[str]) -> List[str]:
    """Validate and convert planner output into an ordered list of tools to run."""
    if not isinstance(plan, list) or any(not isinstance(p, str) for p in plan):
        raise ValueError("Planner returned an invalid tool plan")
    if len(plan) > settings.agent_max_steps:
        raise ValueError("Planner exceeded the configured step limit")
    selected: List[str] = []
    for p in plan:
        if p not in ALLOWED_TOOLS:
            raise ValueError(f"Invalid tool selection: {p}")
        if p not in selected:
            selected.append(p)
    return selected
