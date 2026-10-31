"""Versioned strategy grammar and capability registry for open-world search.

The core search engine treats a strategy grammar as data.  Domain adapters may
register trusted provider/evaluator factories, while discoveries can propose
grammar extensions through the normal review and consensus path.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Dict, Iterable, Mapping, Optional

from .utils import canonical_json, stable_id


@dataclass(frozen=True)
class DimensionSpec:
    name: str
    kind: str = "continuous"
    values: tuple[Any, ...] = ()
    lower: Optional[float] = None
    upper: Optional[float] = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("dimension name is required")
        if self.lower is not None and self.upper is not None and self.lower > self.upper:
            raise ValueError("dimension lower bound must not exceed upper bound")


@dataclass(frozen=True)
class OperatorSpec:
    name: str
    arity: int = 1
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("operator name is required")
        if self.arity < 0:
            raise ValueError("operator arity must be non-negative")


@dataclass(frozen=True)
class StrategyGrammar:
    grammar_id: str
    version: int = 1
    dimensions: tuple[DimensionSpec, ...] = ()
    operators: tuple[OperatorSpec, ...] = ()
    validity_rules: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.grammar_id.strip():
            raise ValueError("grammar_id is required")
        if self.version <= 0:
            raise ValueError("grammar version must be positive")
        if len({item.name for item in self.dimensions}) != len(self.dimensions):
            raise ValueError("duplicate grammar dimensions")
        if len({item.name for item in self.operators}) != len(self.operators):
            raise ValueError("duplicate grammar operators")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "grammar_id": self.grammar_id,
            "version": self.version,
            "dimensions": [asdict(item) for item in self.dimensions],
            "operators": [asdict(item) for item in self.operators],
            "validity_rules": list(self.validity_rules),
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "StrategyGrammar":
        return cls(
            grammar_id=str(value["grammar_id"]),
            version=int(value.get("version", 1)),
            dimensions=tuple(DimensionSpec(**item) for item in value.get("dimensions", [])),
            operators=tuple(OperatorSpec(**item) for item in value.get("operators", [])),
            validity_rules=tuple(str(item) for item in value.get("validity_rules", [])),
            metadata=dict(value.get("metadata", {})),
        )

    def extend(
        self,
        *,
        dimensions: Iterable[DimensionSpec] = (),
        operators: Iterable[OperatorSpec] = (),
        validity_rules: Iterable[str] = (),
        metadata: Optional[Mapping[str, Any]] = None,
    ) -> "StrategyGrammar":
        dim_map = {item.name: item for item in self.dimensions}
        op_map = {item.name: item for item in self.operators}
        for item in dimensions:
            dim_map[item.name] = item
        for item in operators:
            op_map[item.name] = item
        rules = list(dict.fromkeys([*self.validity_rules, *(str(item) for item in validity_rules)]))
        merged = dict(self.metadata)
        if metadata:
            merged.update(metadata)
        return StrategyGrammar(
            grammar_id=self.grammar_id,
            version=self.version + 1,
            dimensions=tuple(dim_map[name] for name in sorted(dim_map)),
            operators=tuple(op_map[name] for name in sorted(op_map)),
            validity_rules=tuple(rules),
            metadata=merged,
        )


class GrammarRegistry:
    """Mutable versioned grammar with append-only history."""

    def __init__(self, grammar: StrategyGrammar):
        self.current = grammar
        self.history = [grammar.to_dict()]

    def apply(self, grammar: StrategyGrammar) -> StrategyGrammar:
        if grammar.grammar_id != self.current.grammar_id:
            raise ValueError("grammar id mismatch")
        if grammar.version <= self.current.version:
            raise ValueError("grammar version must increase")
        self.current = grammar
        self.history.append(grammar.to_dict())
        return grammar

    def extend(self, **kwargs: Any) -> StrategyGrammar:
        return self.apply(self.current.extend(**kwargs))

    def to_dict(self) -> Dict[str, Any]:
        return {"current": self.current.to_dict(), "history": list(self.history)}


ProviderFactory = Callable[[StrategyGrammar, Mapping[str, Any]], Callable[..., Any]]
EvaluatorFactory = Callable[[StrategyGrammar, Mapping[str, Any]], Callable[..., Any]]


@dataclass(frozen=True)
class CapabilityDescriptor:
    """Declarative limits required before a dynamic capability is activated."""

    capability_id: str
    kind: str = "provider"
    max_calls: int = 1
    max_seconds: float = 30.0
    witness: Optional[str] = None

    def __post_init__(self) -> None:
        if not self.capability_id.strip():
            raise ValueError("capability_id is required")
        if self.kind not in {"provider", "evaluator"}:
            raise ValueError("capability kind must be provider or evaluator")
        if self.max_calls <= 0 or self.max_seconds <= 0:
            raise ValueError("capability resource limits must be positive")

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class CapabilityRegistry:
    """Trusted factories that turn committed discoveries into executable hooks."""

    def __init__(self, *, strict: bool = False) -> None:
        self.provider_factories: Dict[str, ProviderFactory] = {}
        self.evaluator_factories: Dict[str, EvaluatorFactory] = {}
        self.descriptors: Dict[str, CapabilityDescriptor] = {}
        self.strict = bool(strict)

    def register_provider_factory(
        self,
        capability_id: str,
        factory: ProviderFactory,
        *,
        descriptor: Optional[CapabilityDescriptor] = None,
    ) -> None:
        capability_id = str(capability_id).strip()
        if not capability_id or not callable(factory):
            raise ValueError("provider capability id and callable factory are required")
        descriptor = descriptor or getattr(factory, "descriptor", None)
        if descriptor is not None and descriptor.kind != "provider":
            raise ValueError("provider factory requires a provider capability descriptor")
        if self.strict and descriptor is None:
            raise ValueError(f"strict capability registry requires descriptor: {capability_id}")
        self.provider_factories[capability_id] = factory
        if descriptor is not None:
            self.descriptors[capability_id] = descriptor

    def register_evaluator_factory(
        self,
        capability_id: str,
        factory: EvaluatorFactory,
        *,
        descriptor: Optional[CapabilityDescriptor] = None,
    ) -> None:
        capability_id = str(capability_id).strip()
        if not capability_id or not callable(factory):
            raise ValueError("evaluator capability id and callable factory are required")
        descriptor = descriptor or getattr(factory, "descriptor", None)
        if descriptor is not None and descriptor.kind != "evaluator":
            raise ValueError("evaluator factory requires an evaluator capability descriptor")
        if self.strict and descriptor is None:
            raise ValueError(f"strict capability registry requires descriptor: {capability_id}")
        self.evaluator_factories[capability_id] = factory
        if descriptor is not None:
            self.descriptors[capability_id] = descriptor

    def build_provider(self, capability_id: str, grammar: StrategyGrammar, payload: Mapping[str, Any]) -> Callable[..., Any]:
        if capability_id not in self.provider_factories:
            raise KeyError(f"unknown provider capability: {capability_id}")
        factory = self.provider_factories[capability_id]
        descriptor = self.descriptors.get(capability_id)
        if self.strict and descriptor and descriptor.witness:
            if str(payload.get("capability_witness", "")) != descriptor.witness:
                raise ValueError(f"provider capability witness mismatch: {capability_id}")
        validator = getattr(factory, "validate", None)
        if callable(validator) and validator(grammar, payload) is False:
            raise ValueError(f"provider capability validation failed: {capability_id}")
        provider = factory(grammar, payload)
        if not callable(provider):
            raise TypeError(f"provider capability {capability_id!r} did not build a callable")
        return provider

    def build_evaluator(self, capability_id: str, grammar: StrategyGrammar, payload: Mapping[str, Any]) -> Callable[..., Any]:
        if capability_id not in self.evaluator_factories:
            raise KeyError(f"unknown evaluator capability: {capability_id}")
        factory = self.evaluator_factories[capability_id]
        descriptor = self.descriptors.get(capability_id)
        if self.strict and descriptor and descriptor.witness:
            if str(payload.get("capability_witness", "")) != descriptor.witness:
                raise ValueError(f"evaluator capability witness mismatch: {capability_id}")
        validator = getattr(factory, "validate", None)
        if callable(validator) and validator(grammar, payload) is False:
            raise ValueError(f"evaluator capability validation failed: {capability_id}")
        evaluator = factory(grammar, payload)
        if not callable(evaluator):
            raise TypeError(f"evaluator capability {capability_id!r} did not build a callable")
        return evaluator

    def ids(self) -> Dict[str, list[str]]:
        return {
            "provider_factories": sorted(self.provider_factories),
            "evaluator_factories": sorted(self.evaluator_factories),
            "descriptors": {key: value.to_dict() for key, value in self.descriptors.items()},
            "strict": self.strict,
        }


def proposal_fingerprint(kind: str, title: str, payload: Mapping[str, Any]) -> str:
    return stable_id("grammar-proposal", kind, title.strip().lower(), canonical_json(dict(payload)))
