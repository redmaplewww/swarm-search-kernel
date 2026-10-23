"""Convenience adapters for constructing a structured goal from user text."""

from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

from .models import GoalSpec
from .utils import stable_id


def vectorize_goal(
    statement: str,
    obligations: Sequence[str],
    constraints: Mapping[str, Any] | None = None,
    root_component: str = "root",
) -> GoalSpec:
    """Build a structural vector; learned semantic embeddings remain pluggable."""
    constraints = dict(constraints or {})
    tokens = re.findall(r"[\w\u4e00-\u9fff]+", statement.lower())
    return GoalSpec(
        goal_id=stable_id(statement, tuple(obligations)),
        statement=statement,
        obligations=list(obligations),
        intent_vector={"token_count": float(len(tokens)), "unique_token_count": float(len(set(tokens)))},
        constraints=constraints,
        root_component=root_component,
    )
