"""Runtime budget and fairness policies for long-running search sessions."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Dict


@dataclass(frozen=True)
class BudgetPolicy:
    """Hard limits shared by expansion, review, and external requests."""

    review_budget: int = 1000
    request_budget: int = 1000
    fairness_window: int = 16
    max_starvation_rounds: int = 8

    def __post_init__(self) -> None:
        for name in ("review_budget", "request_budget", "fairness_window", "max_starvation_rounds"):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} must be positive")

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class BudgetMeter:
    """Monotonic counters with explicit remaining-budget checks."""

    def __init__(self, policy: BudgetPolicy) -> None:
        self.policy = policy
        self.reviews_used = 0
        self.requests_used = 0

    @property
    def reviews_remaining(self) -> int:
        return max(0, self.policy.review_budget - self.reviews_used)

    @property
    def requests_remaining(self) -> int:
        return max(0, self.policy.request_budget - self.requests_used)

    def consume_review(self, count: int = 1) -> bool:
        count = max(0, int(count))
        if count > self.reviews_remaining:
            return False
        self.reviews_used += count
        return True

    def consume_request(self, count: int = 1) -> bool:
        count = max(0, int(count))
        if count > self.requests_remaining:
            return False
        self.requests_used += count
        return True

    def to_dict(self) -> Dict[str, Any]:
        return {
            "policy": self.policy.to_dict(),
            "reviews_used": self.reviews_used,
            "requests_used": self.requests_used,
            "reviews_remaining": self.reviews_remaining,
            "requests_remaining": self.requests_remaining,
        }

    @classmethod
    def from_dict(cls, value: Dict[str, Any]) -> "BudgetMeter":
        meter = cls(BudgetPolicy(**dict(value.get("policy", {}))))
        meter.reviews_used = int(value.get("reviews_used", 0))
        meter.requests_used = int(value.get("requests_used", 0))
        return meter

