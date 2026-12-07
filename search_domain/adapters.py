"""Convenience adapters for constructing a structured goal from user text."""

from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

from .models import GoalSpec
from .utils import stable_id


_VECTOR_STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "in", "into",
    "is", "it", "of", "on", "or", "that", "the", "their", "this", "to", "with",
    "find", "search", "study", "research", "verify", "check",
})


def vectorize_text(text: str, *, buckets: int = 64) -> dict[str, float]:
    """Build a deterministic, zero-dependency lexical + CJK bigram feature map."""
    raw = str(text or "").lower()
    latin_tokens = [
        tok for tok in re.findall(r"[a-z0-9]{2,}", raw)
        if tok not in _VECTOR_STOPWORDS
    ]
    cjk_runs = re.findall(r"[\u4e00-\u9fff]+", raw)
    features: list[str] = list(latin_tokens)
    for run in cjk_runs:
        if len(run) == 1:
            features.append(run)
        else:
            features.extend(run[i : i + 2] for i in range(len(run) - 1))
    if not features:
        return {}
    counts: dict[str, float] = {}
    for feat in features:
        bucket = int(stable_id("vec", feat)[:8], 16) % max(8, buckets)
        key = f"f{bucket}"
        counts[key] = counts.get(key, 0.0) + 1.0
    # Sublinear TF damping prevents long boilerplate titles from dominating.
    return {key: round(1.0 + (val - 1.0) * 0.35, 4) for key, val in counts.items()}


def vectorize_goal(
    statement: str,
    obligations: Sequence[str],
    constraints: Mapping[str, Any] | None = None,
    root_component: str = "root",
) -> GoalSpec:
    """Build a structural + lexical intent vector; learned embeddings remain pluggable."""
    constraints = dict(constraints or {})
    tokens = re.findall(r"[\w\u4e00-\u9fff]+", statement.lower())
    intent = vectorize_text(f"{statement} {' '.join(obligations)}")
    intent["token_count"] = float(len(tokens))
    intent["unique_token_count"] = float(len(set(tokens)))
    return GoalSpec(
        goal_id=stable_id(statement, tuple(obligations)),
        statement=statement,
        obligations=list(obligations),
        intent_vector=intent,
        constraints=constraints,
        root_component=root_component,
    )
