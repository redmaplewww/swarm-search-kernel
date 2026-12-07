"""Generic initialization for domain-agnostic swarm search sessions.

The search kernel deliberately keeps domain providers and evidence semantics out
of the core.  This module supplies the missing session bootstrap layer: a raw
request is compiled into a serializable plan, providers are selected from a
registry, agents and budgets are created, and a :class:`SwarmSearchEngine` is
returned.  It never falls back to the deterministic demo; a missing provider
or executor is an initialization error.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Mapping, Optional, Sequence

from .interfaces import BridgeGenerator, EventSink, Executor, Verifier
from .budget import BudgetPolicy
from .grammar import CapabilityDescriptor, CapabilityRegistry, StrategyGrammar
from .ledger import SearchLedger
from .models import DomainComponent, GoalSpec, Observation, Option
from .swarm import (
    AgentState,
    ExpansionProvider,
    SwarmCoordinator,
    SwarmReport,
    SwarmSearchEngine,
)
from .utils import stable_id
from .verifier import EvidenceVerifier


class SearchInitializationError(ValueError):
    """Raised when a real search session cannot be safely initialized."""


@dataclass(frozen=True)
class SearchRequest:
    """User-facing, domain-neutral search request.

    ``obligations`` and ``components`` are optional.  When omitted, the
    bootstrapper creates one open root component and a small generic evidence
    contract; domain-specific expansion is then delegated to registered
    providers and their discovery proposals.
    """

    statement: str
    obligations: Sequence[str] = ()
    constraints: Mapping[str, Any] = field(default_factory=dict)
    metadata: Mapping[str, Any] = field(default_factory=dict)
    initial_grammar: Mapping[str, Any] = field(default_factory=dict)
    root_component: str = "root"
    components: Sequence[DomainComponent] = ()
    provider_ids: Sequence[str] = ()
    provider_weights: Mapping[str, float] = field(default_factory=dict)
    agent_count: int = 4
    agent_roles: Sequence[str] = ("scout", "forager", "auditor", "bridge")
    evidence_threshold: float = 0.70
    max_steps: int = 1000
    max_rounds: int = 100
    max_expansions: int = 1000
    zero_yield_patience: int = 3
    error_retry_limit: int = 1
    review_budget: int = 1000
    request_budget: int = 1000
    fairness_window: int = 16
    max_starvation_rounds: int = 8
    expansion_only: bool = False
    min_support: int = 2
    consensus_threshold: float = 0.70
    pheromone_decay: float = 0.92
    seed: int = 0
    checkpoint_dir: Optional[str] = None

    def __post_init__(self) -> None:
        if not self.statement or not self.statement.strip():
            raise SearchInitializationError("statement is required")
        if self.agent_count <= 0:
            raise SearchInitializationError("agent_count must be positive")
        for name in ("max_steps", "max_rounds", "max_expansions", "zero_yield_patience"):
            if getattr(self, name) <= 0:
                raise SearchInitializationError(f"{name} must be positive")
        if self.error_retry_limit < 0 or self.min_support <= 0:
            raise SearchInitializationError("error_retry_limit/min_support are invalid")
        for weight in self.provider_weights.values():
            if isinstance(weight, bool) or not math.isfinite(float(weight)) or float(weight) < 0:
                raise SearchInitializationError("provider weights must be finite and non-negative")
        try:
            BudgetPolicy(
                review_budget=self.review_budget,
                request_budget=self.request_budget,
                fairness_window=self.fairness_window,
                max_starvation_rounds=self.max_starvation_rounds,
            )
        except ValueError as exc:
            raise SearchInitializationError(str(exc)) from exc
        if not 0.0 <= self.evidence_threshold <= 1.0:
            raise SearchInitializationError("evidence_threshold must be in [0, 1]")
        if not 0.0 <= self.consensus_threshold <= 1.0:
            raise SearchInitializationError("consensus_threshold must be in [0, 1]")
        if not 0.0 < self.pheromone_decay <= 1.0:
            raise SearchInitializationError("pheromone_decay must be in (0, 1]")

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "SearchRequest":
        raw = dict(value)
        raw["components"] = tuple(
            item if isinstance(item, DomainComponent) else DomainComponent(**item)
            for item in raw.get("components", ())
        )
        return cls(**raw)


@dataclass(frozen=True)
class RuntimePolicy:
    """The execution policy copied into a :class:`SearchPlan`."""

    max_steps: int
    max_rounds: int
    max_expansions: int
    zero_yield_patience: int
    error_retry_limit: int
    expansion_only: bool
    min_support: int
    consensus_threshold: float
    pheromone_decay: float
    seed: int
    budget: BudgetPolicy


@dataclass(frozen=True)
class ProviderDefinition:
    """A provider factory and optional request matcher."""

    provider_id: str
    factory: Callable[["SearchPlan"], ExpansionProvider]
    capabilities: frozenset[str] = frozenset()
    matcher: Optional[Callable[[SearchRequest], bool]] = None


class ProviderRegistry:
    """Registry used by the generic bootstrapper, with no domain hard-coding."""

    def __init__(self) -> None:
        self._definitions: Dict[str, ProviderDefinition] = {}
        self.capabilities = CapabilityRegistry(strict=True)

    def register_provider_capability(
        self,
        capability_id: str,
        factory: Callable[..., Any],
        *,
        descriptor: Optional[CapabilityDescriptor] = None,
    ) -> None:
        """Register a trusted factory that proposals may activate."""
        self.capabilities.register_provider_factory(capability_id, factory, descriptor=descriptor)

    def register_evaluator_capability(
        self,
        capability_id: str,
        factory: Callable[..., Any],
        *,
        descriptor: Optional[CapabilityDescriptor] = None,
    ) -> None:
        self.capabilities.register_evaluator_factory(capability_id, factory, descriptor=descriptor)

    def register(
        self,
        provider_id: str,
        factory: Callable[["SearchPlan"], ExpansionProvider],
        *,
        capabilities: Iterable[str] = (),
        matcher: Optional[Callable[[SearchRequest], bool]] = None,
    ) -> None:
        provider_id = str(provider_id).strip()
        if not provider_id or not callable(factory):
            raise SearchInitializationError("provider_id and callable factory are required")
        if provider_id in self._definitions:
            raise SearchInitializationError(f"provider already registered: {provider_id}")
        self._definitions[provider_id] = ProviderDefinition(
            provider_id, factory, frozenset(str(x) for x in capabilities), matcher
        )

    def ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._definitions))

    def register_host_search(self, search: Optional[Callable[..., Any]] = None,
                             *, provider_id: str = "host-search") -> None:
        """Mount host-native search (default weight 8), using a mailbox if needed."""
        from .host_provider import HostSearchProvider

        self.register(provider_id, lambda plan: HostSearchProvider(
            plan, search=search, provider_id=provider_id,
        ), capabilities=("web", "host-native-search", "discovery"))

    def matching_ids(self, request: SearchRequest) -> tuple[str, ...]:
        requested = tuple(str(x).strip() for x in request.provider_ids if str(x).strip())
        if requested:
            missing = sorted(set(requested) - set(self._definitions))
            if missing:
                raise SearchInitializationError(f"unknown provider(s): {', '.join(missing)}")
            return requested
        return tuple(
            item.provider_id for item in self._definitions.values()
            if item.matcher is None or item.matcher(request)
        )

    def select(self, request: SearchRequest, plan: "SearchPlan") -> Dict[str, ExpansionProvider]:
        selected_ids = self.matching_ids(request)
        definitions = [self._definitions[x] for x in selected_ids]
        if not definitions:
            raise SearchInitializationError(
                "no search Provider matched the request; register a real provider or pass provider_ids"
            )
        factory_plan = replace(plan, provider_ids=selected_ids)
        providers: Dict[str, ExpansionProvider] = {}
        for definition in definitions:
            provider = definition.factory(factory_plan)
            if not callable(provider):
                raise SearchInitializationError(
                    f"provider factory {definition.provider_id!r} did not return a callable"
                )
            providers[definition.provider_id] = provider
        return providers


@dataclass(frozen=True)
class SearchPlan:
    """Serializable plan produced before any external search is executed."""

    request: SearchRequest
    goal: GoalSpec
    components: tuple[DomainComponent, ...]
    provider_ids: tuple[str, ...]
    agent_ids: tuple[str, ...]
    policy: RuntimePolicy
    grammar: StrategyGrammar

    def to_dict(self) -> Dict[str, Any]:
        return {
            "request": asdict(self.request),
            "goal": self.goal.to_dict(),
            "components": [asdict(item) for item in self.components],
            "provider_ids": list(self.provider_ids),
            "agent_ids": list(self.agent_ids),
            "policy": asdict(self.policy),
            "grammar": self.grammar.to_dict(),
        }


@dataclass
class SearchSession:
    """A ready-to-run initialized swarm session."""

    plan: SearchPlan
    ledger: SearchLedger
    coordinator: SwarmCoordinator
    engine: SwarmSearchEngine
    output_dir: Optional[Path] = None

    def run(self) -> SwarmReport:
        if self.output_dir:
            self.output_dir.mkdir(parents=True, exist_ok=True)
            (self.output_dir / "plan.json").write_text(
                json.dumps(self.plan.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
            )
        report = self.engine.run()
        if self.output_dir:
            self.ledger.save(self.output_dir / "ledger.json")
            self.coordinator.save(self.output_dir / "coordinator.json")
            (self.output_dir / "report.json").write_text(
                json.dumps(report.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
            )
        return report

    @classmethod
    def resume(
        cls,
        checkpoint_dir: str | Path,
        *,
        registry: ProviderRegistry,
        executor: Executor,
        verifier: Optional[Verifier] = None,
        proposal_reviewer: Optional[Callable[..., Any]] = None,
        generators: Optional[Mapping[str, Callable[..., Any]]] = None,
        boundary_generator: Optional[Callable[..., Any]] = None,
        event_sink: Optional[EventSink] = None,
        bridge_generator: Optional[BridgeGenerator] = None,
        capabilities: Optional[CapabilityRegistry] = None,
        overrides: Optional[Mapping[str, Any]] = None,
    ) -> "SearchSession":
        """Restore a saved session and continue from its search prefix.

        Provider functions are rebuilt from the supplied registry. Dynamic
        providers committed during the previous run are reconstructed from
        their committed capability proposals; missing capability factories
        fail explicitly instead of silently restarting the search.
        """
        output_dir = Path(checkpoint_dir)
        plan_path = output_dir / "plan.json"
        ledger_path = output_dir / "ledger.json"
        coordinator_path = output_dir / "coordinator.json"
        if not plan_path.exists() or not ledger_path.exists() or not coordinator_path.exists():
            raise SearchInitializationError(
                "checkpoint_dir must contain plan.json, ledger.json and coordinator.json"
            )
        raw_plan = json.loads(plan_path.read_text(encoding="utf-8"))
        request = SearchRequest.from_dict(raw_plan["request"])
        request_values = dict(overrides or {})
        request_values["checkpoint_dir"] = str(output_dir)
        request = replace(request, **request_values)
        builder = SearchBootstrapper(registry)
        fresh = builder.build(
            request,
            executor=executor,
            verifier=verifier,
            proposal_reviewer=proposal_reviewer,
            generators=generators,
            boundary_generator=boundary_generator,
            event_sink=event_sink,
            bridge_generator=bridge_generator,
            capabilities=capabilities,
        )
        ledger = SearchLedger.load(ledger_path)
        capability_registry = capabilities or registry.capabilities
        coordinator = SwarmCoordinator.load(
            coordinator_path,
            ledger,
            capabilities=capability_registry,
        )
        raw_coordinator = json.loads(coordinator_path.read_text(encoding="utf-8"))
        saved_policy = raw_coordinator.get("budget", {}).get("policy", {})
        override_keys = set(overrides or {})
        coordinator.budget.policy = BudgetPolicy(
            review_budget=request.review_budget if ("review_budget" in override_keys or "review_budget" not in saved_policy) else int(saved_policy["review_budget"]),
            request_budget=request.request_budget if ("request_budget" in override_keys or "request_budget" not in saved_policy) else int(saved_policy["request_budget"]),
            fairness_window=request.fairness_window if ("fairness_window" in override_keys or "fairness_window" not in saved_policy) else int(saved_policy["fairness_window"]),
            max_starvation_rounds=request.max_starvation_rounds if ("max_starvation_rounds" in override_keys or "max_starvation_rounds" not in saved_policy) else int(saved_policy["max_starvation_rounds"]),
        )
        # Rebuild providers selected at initialization and dynamically
        # committed providers from their capability payloads.
        providers = dict(fresh.coordinator.providers)
        for proposal in coordinator.proposals.values():
            if proposal.status == "committed" and proposal.kind == "new_evaluator":
                evaluator_id = str(proposal.payload["evaluator_id"])
                coordinator.evaluators[evaluator_id] = capability_registry.build_evaluator(
                    str(proposal.payload["evaluator_factory"]), coordinator.grammar_registry.current,
                    proposal.payload)
                coordinator.evaluator_routes.setdefault(evaluator_id, {
                    "regions": list(proposal.payload.get("regions", [])),
                    "kinds": list(proposal.payload.get("kinds", []))})
            if proposal.status != "committed" or proposal.kind != "new_candidate_provider":
                continue
            provider_id = str(proposal.payload.get("provider_id") or "").strip()
            capability_id = str(proposal.payload.get("provider_factory") or "").strip()
            if provider_id and provider_id not in providers:
                if not capability_id:
                    raise SearchInitializationError(
                        f"dynamic provider {provider_id!r} has no capability factory id"
                    )
                providers[provider_id] = capability_registry.build_provider(
                    capability_id,
                    coordinator.grammar_registry.current if coordinator.grammar_registry else fresh.plan.grammar,
                    proposal.payload,
                )
        region_map = {key: list(value) for key, value in coordinator.region_providers.items()}
        engine = SwarmSearchEngine(
            ledger,
            dict(fresh.engine.generators),
            executor,
            coordinator,
            boundary_generator=boundary_generator,
            proposal_reviewer=proposal_reviewer,
            verifier=verifier or EvidenceVerifier(),
            event_sink=event_sink,
            providers=providers,
            provider_map=region_map,
            max_expansions=request.max_expansions,
            zero_yield_patience=request.zero_yield_patience,
            error_retry_limit=request.error_retry_limit,
            expansion_only=request.expansion_only,
            max_rounds=request.max_rounds,
            max_steps=request.max_steps,
            max_reviews=request.review_budget,
        )
        for provider_id, weight in request.provider_weights.items():
            coordinator.set_provider_weight(provider_id, weight)
        restored_plan = replace(
            fresh.plan,
            goal=ledger.goal,
            components=tuple(ledger.components.values()),
            grammar=(coordinator.grammar_registry.current
                     if coordinator.grammar_registry else fresh.plan.grammar),
        )
        return cls(restored_plan, ledger, coordinator, engine, output_dir)


class SearchBootstrapper:
    """Compile a request and create a real, provider-backed swarm session."""

    def __init__(self, registry: ProviderRegistry) -> None:
        self.registry = registry

    @staticmethod
    def _obligations(request: SearchRequest) -> list[str]:
        if request.obligations:
            result = [str(item).strip() for item in request.obligations if str(item).strip()]
            if result:
                return list(dict.fromkeys(result))
        return [
            "relevant evidence discovered",
            "evidence quality verified",
            "findings synthesized with limitations",
        ]

    @staticmethod
    def _components(request: SearchRequest, obligations: Sequence[str]) -> tuple[DomainComponent, ...]:
        if request.components:
            components = tuple(request.components)
        else:
            # Keep initialization domain-neutral: providers may discover and
            # propose additional regions during the run.
            components = (DomainComponent(request.root_component, request.statement, bounded=False),)
        ids = [item.component_id for item in components]
        if len(ids) != len(set(ids)):
            raise SearchInitializationError("component_id values must be unique")
        if request.root_component not in ids:
            raise SearchInitializationError("root_component is missing from components")
        return components

    @staticmethod
    def _grammar(request: SearchRequest) -> StrategyGrammar:
        raw = request.initial_grammar
        if isinstance(raw, StrategyGrammar):
            return raw
        if raw:
            return StrategyGrammar.from_dict(raw)
        return StrategyGrammar(
            grammar_id="generic-open-world",
            version=1,
            metadata={"scope": "domain-neutral", "goal_id": request.statement},
        )

    def compile_plan(self, request: SearchRequest) -> SearchPlan:
        from .adapters import vectorize_text
        obligations = self._obligations(request)
        constraints = dict(request.constraints)
        constraints.setdefault("open_world", True)
        goal = GoalSpec(
            goal_id=stable_id("search-goal", request.statement, tuple(obligations)),
            statement=request.statement,
            obligations=obligations,
            intent_vector=vectorize_text(f"{request.statement} {' '.join(obligations)}"),
            constraints=constraints,
            evidence_threshold=request.evidence_threshold,
            root_component=request.root_component,
        )
        components = self._components(request, obligations)
        grammar = self._grammar(request)
        policy = RuntimePolicy(
            request.max_steps, request.max_rounds, request.max_expansions,
            request.zero_yield_patience, request.error_retry_limit, request.expansion_only,
            request.min_support, request.consensus_threshold, request.pheromone_decay, request.seed,
            BudgetPolicy(
                review_budget=request.review_budget,
                request_budget=request.request_budget,
                fairness_window=request.fairness_window,
                max_starvation_rounds=request.max_starvation_rounds,
            ),
        )
        agents = tuple(
            f"agent-{index + 1}"
            for index in range(request.agent_count)
        )
        return SearchPlan(request, goal, components, tuple(), agents, policy, grammar)

    def build(
        self,
        request: SearchRequest,
        *,
        executor: Executor,
        verifier: Optional[Verifier] = None,
        proposal_reviewer: Optional[Callable[..., Any]] = None,
        generators: Optional[Mapping[str, Callable[..., Any]]] = None,
        boundary_generator: Optional[Callable[..., Any]] = None,
        event_sink: Optional[EventSink] = None,
        bridge_generator: Optional[BridgeGenerator] = None,
        capabilities: Optional[CapabilityRegistry] = None,
    ) -> SearchSession:
        if not callable(executor):
            raise SearchInitializationError("a real executor is required; demo fallback is disabled")
        plan = self.compile_plan(request)
        generators = dict(generators or {})
        try:
            providers = self.registry.select(request, plan)
        except SearchInitializationError:
            # A caller may provide a real CandidateGenerator instead of an
            # ExpansionProvider.  Empty configuration is still rejected.
            if request.provider_ids or not generators:
                raise
            providers = {}
        plan = SearchPlan(
            plan.request, plan.goal, plan.components, tuple(providers), plan.agent_ids, plan.policy,
            plan.grammar,
        )
        ledger = SearchLedger(plan.goal, plan.components)
        roles = tuple(request.agent_roles) or ("scout",)
        agents = [
            AgentState(
                agent_id=agent_id,
                role=roles[index % len(roles)],
                exploration_rate=max(0.05, min(0.95, 0.35 + 0.10 * (index % 4))),
            )
            for index, agent_id in enumerate(plan.agent_ids)
        ]
        coordinator = SwarmCoordinator(
            ledger, agents, min_support=plan.policy.min_support,
            consensus_threshold=plan.policy.consensus_threshold,
            pheromone_decay=plan.policy.pheromone_decay,
            grammar=plan.grammar,
            capabilities=capabilities or self.registry.capabilities,
            budget_policy=plan.policy.budget,
            seed=plan.policy.seed,
        )
        provider_map = {component.component_id: list(providers) for component in plan.components}
        engine = SwarmSearchEngine(
            ledger, generators, executor, coordinator,
            boundary_generator=boundary_generator,
            proposal_reviewer=proposal_reviewer,
            verifier=verifier or EvidenceVerifier(),
            event_sink=event_sink,
            providers=providers,
            provider_map=provider_map,
            max_expansions=plan.policy.max_expansions,
            zero_yield_patience=plan.policy.zero_yield_patience,
            error_retry_limit=plan.policy.error_retry_limit,
            expansion_only=plan.policy.expansion_only,
            max_rounds=plan.policy.max_rounds,
            max_steps=plan.policy.max_steps,
            max_reviews=plan.policy.budget.review_budget,
        )
        for provider_id, weight in request.provider_weights.items():
            coordinator.set_provider_weight(provider_id, weight)
        return SearchSession(
            plan, ledger, coordinator, engine,
            Path(request.checkpoint_dir) if request.checkpoint_dir else None,
        )


def initialize_search(
    request: SearchRequest,
    *,
    registry: ProviderRegistry,
    executor: Executor,
    verifier: Optional[Verifier] = None,
    **kwargs: Any,
) -> SearchSession:
    """Convenience entry point for a real, domain-neutral search session."""

    return SearchBootstrapper(registry).build(
        request, executor=executor, verifier=verifier, **kwargs
    )
