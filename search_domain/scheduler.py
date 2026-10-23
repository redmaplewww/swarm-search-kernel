"""Candidate scheduling policy."""

from __future__ import annotations

import math
from typing import Optional

from .ledger import SearchLedger
from .models import Option


class ProgressiveScheduler:
    def __init__(self, exploration: float = 0.85):
        if exploration < 0:
            raise ValueError("exploration must be non-negative")
        self.exploration = exploration

    def choose(self, ledger: SearchLedger) -> Optional[Option]:
        candidates = [item for item in ledger.options.values() if ledger.status.get(item.option_id) == "frontier"]
        if not candidates:
            return None
        total_visits = 1 + sum(component.visits for component in ledger.components.values())
        scored: list[tuple[float, Option]] = []
        for option in candidates:
            component = ledger.components[option.component_id]
            local_visits = component.visits + 1
            explore = self.exploration * math.sqrt(math.log(total_visits + 1) / local_visits)
            novelty = 1.0 if option.kind == "bridge" else 0.85
            denominator = max(0.1, option.cost * (1.0 + option.risk))
            score = option.expected_gain * (0.5 + option.uncertainty) / denominator
            score *= novelty + explore
            scored.append((score, option))
        scored.sort(key=lambda pair: (-pair[0], pair[1].option_id))
        return scored[0][1]
