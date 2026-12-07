"""Public input, event and output models for long-horizon search."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .utils import canonical_json, ensure_finite, stable_id


class OptionStatus(str, Enum):
    FRONTIER = "frontier"
    SCHEDULED = "scheduled"
    VERIFIED = "verified"
    REJECTED = "rejected"
    BLOCKED = "blocked"


@dataclass
class GoalSpec:
    goal_id: str
    statement: str
    obligations: List[str]
    intent_vector: Dict[str, float] = field(default_factory=dict)
    constraints: Dict[str, Any] = field(default_factory=dict)
    evidence_threshold: float = 0.70
    root_component: str = "root"

    def __post_init__(self) -> None:
        if not self.goal_id or not self.statement.strip():
            raise ValueError("goal_id and statement are required")
        if not self.obligations or any(not str(item).strip() for item in self.obligations):
            raise ValueError("obligations must contain at least one non-empty string")
        self.intent_vector = {str(k): ensure_finite(f"intent_vector[{k}]", v) for k, v in self.intent_vector.items()}
        self.evidence_threshold = ensure_finite("evidence_threshold", self.evidence_threshold, 0.0)
        if self.evidence_threshold > 1.0:
            raise ValueError("evidence_threshold must be <= 1")
        if not self.root_component:
            raise ValueError("root_component is required")

    def vector(self) -> Dict[str, float]:
        out = dict(self.intent_vector)
        out.update(
            {
                "obligation_count": float(len(self.obligations)),
                "constraint_count": float(len(self.constraints)),
                "evidence_threshold": self.evidence_threshold,
                "open_world": float(bool(self.constraints.get("open_world", True))),
                "bridge_required": float(bool(self.constraints.get("bridge_required", False))),
            }
        )
        return out

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "GoalSpec":
        return cls(**dict(value))


@dataclass
class DomainComponent:
    component_id: str
    label: str
    bounded: bool = False
    metadata: Dict[str, Any] = field(default_factory=dict)
    exhausted: bool = False
    generated_cursor: int = 0
    visits: int = 0
    reward_sum: float = 0.0

    def __post_init__(self) -> None:
        if not self.component_id or not self.label.strip():
            raise ValueError("component_id and label are required")
        if self.generated_cursor < 0 or self.visits < 0:
            raise ValueError("component counters must be non-negative")


_GENERIC_OPTION_TITLES = frozenset({
    "readme", "readme.md", "readme.rst", "readme.txt", "index", "index.html",
    "home", "homepage", "documentation", "docs", "abstract", "pdf", "full text",
    "supplementary information", "supplementary material", "supporting information",
    "untitled", "technical report", "403 forbidden", "access denied", "login", "sign in",
})


@dataclass
class Option:
    option_id: str
    component_id: str
    title: str
    vector: Dict[str, float] = field(default_factory=dict)
    parent_id: Optional[str] = None
    actions: List[str] = field(default_factory=list)
    expected_gain: float = 0.5
    uncertainty: float = 0.5
    cost: float = 1.0
    risk: float = 0.0
    evidence_refs: List[str] = field(default_factory=list)
    bridge_to: Optional[str] = None
    kind: str = "search"
    grammar_version: int = 1
    evaluator_id: Optional[str] = None

    def __post_init__(self) -> None:
        if not self.option_id or not self.component_id or not self.title.strip():
            raise ValueError("option_id, component_id and title are required")
        self.vector = {str(k): ensure_finite(f"vector[{k}]", v) for k, v in self.vector.items()}
        self.expected_gain = ensure_finite("expected_gain", self.expected_gain, 0.0)
        self.uncertainty = ensure_finite("uncertainty", self.uncertainty, 0.0)
        self.cost = ensure_finite("cost", self.cost, 0.0)
        if self.cost <= 0.0:
            raise ValueError("cost must be > 0")
        self.risk = ensure_finite("risk", self.risk, 0.0)

    @property
    def signature(self) -> str:
        normal = re.sub(r"\s+", " ", self.title.strip().lower())
        tokens = re.findall(r"[\w\u4e00-\u9fff]+", normal)
        is_generic = normal in _GENERIC_OPTION_TITLES or (bool(self.evidence_refs) and len(tokens) < 2)
        parts: list[Any] = [
            self.component_id,
            normal,
            canonical_json(self.vector),
            self.parent_id,
            tuple(sorted(self.actions)),
            self.kind,
            self.bridge_to,
        ]
        if is_generic and self.evidence_refs:
            from .evidence import canonicalize_reference
            parts.append(canonicalize_reference(self.evidence_refs[0]))
        if self.grammar_version != 1:
            parts.append(f"grammar:{self.grammar_version}")
        return stable_id(*parts)


@dataclass
class Observation:
    success: bool
    facts: List[str] = field(default_factory=list)
    evidence_strength: float = 0.0
    notes: str = ""
    new_options: List[Option] = field(default_factory=list)
    connected_component: Optional[str] = None
    evidence_refs: List[str] = field(default_factory=list)
    # Structured discoveries are proposals for the shared swarm map.  They are
    # intentionally kept as dictionaries at this boundary so adapters can
    # attach domain-specific payloads without coupling the core to one schema.
    discoveries: List[Dict[str, Any]] = field(default_factory=list)
    obligation_evidence: Dict[str, List[str]] = field(default_factory=dict)
    independent_group: Optional[str] = None

    def __post_init__(self) -> None:
        if type(self.success) is not bool:
            raise TypeError("success must be a boolean")
        if not isinstance(self.facts, list) or any(not isinstance(item, str) for item in self.facts):
            raise TypeError("facts must be a list of strings")
        if not isinstance(self.notes, str):
            raise TypeError("notes must be a string")
        if not isinstance(self.evidence_refs, list) or any(not isinstance(ref, str) or not ref.strip() for ref in self.evidence_refs):
            raise TypeError("evidence_refs must be a list of non-empty strings")
        if not isinstance(self.obligation_evidence, dict):
            raise TypeError("obligation_evidence must be a mapping")
        if self.independent_group is not None and not str(self.independent_group).strip():
            raise ValueError("independent_group must be non-empty when provided")
        normalized_evidence: Dict[str, List[str]] = {}
        for obligation, refs in self.obligation_evidence.items():
            if not isinstance(obligation, str) or not obligation.strip():
                raise ValueError("obligation_evidence keys must be non-empty strings")
            if not isinstance(refs, list) or any(not isinstance(ref, str) or not ref.strip() for ref in refs):
                raise ValueError("each obligation_evidence value must be a list of non-empty source references")
            normalized_evidence[obligation] = sorted(set(refs))
        self.obligation_evidence = normalized_evidence
        self.evidence_strength = ensure_finite("evidence_strength", self.evidence_strength, 0.0)
        if self.evidence_strength > 1.0:
            raise ValueError("evidence_strength must be <= 1")


@dataclass
class VerificationResult:
    matched_obligations: List[str]
    coverage: float
    passed: bool
    rationale: str = ""


@dataclass
class CandidateBatch:
    options: List[Option]
    exhausted: bool = False


@dataclass
class SearchConfig:
    """Serializable runtime policy for a long-horizon search session."""

    max_steps: int = 100
    widening_constant: float = 2.0
    widening_alpha: float = 0.5
    exploration: float = 0.85
    checkpoint: Optional[str] = None

    def __post_init__(self) -> None:
        if self.max_steps <= 0:
            raise ValueError("max_steps must be positive")
        self.widening_constant = ensure_finite("widening_constant", self.widening_constant, 0.0)
        self.widening_alpha = ensure_finite("widening_alpha", self.widening_alpha, 0.0)
        self.exploration = ensure_finite("exploration", self.exploration, 0.0)
        if self.widening_constant == 0.0 or not 0.0 < self.widening_alpha <= 1.0:
            raise ValueError("invalid progressive widening parameters")


@dataclass
class SearchReport:
    goal_id: str
    goal_vector: Dict[str, float]
    stop_reason: str
    steps: int
    obligations: Dict[str, List[str]]
    coverage: float
    reachable_components: List[str]
    unconnected_components: List[str]
    frontier_remaining: int
    verified_options: int
    blocked_options: int

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    # Mapping-style compatibility keeps older callers working while the public
    # API now returns a typed report object.
    def __getitem__(self, key: str) -> Any:
        return self.to_dict()[key]

    def get(self, key: str, default: Any = None) -> Any:
        return self.to_dict().get(key, default)
