"""Dynamic swarm search primitives.

This module layers an explicit multi-agent state machine over the original
frontier/ledger engine.  It deliberately keeps discovery proposals separate
from committed knowledge: an individual can suggest a new domain or
obligation, while the shared coordinator requires independent support before
changing the global search map.
"""

from __future__ import annotations

import json
import math
import random
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence

from .interfaces import EventSink, HostSearchPending
from .budget import BudgetMeter, BudgetPolicy
from .ledger import SearchLedger
from .grammar import (
    CapabilityRegistry,
    DimensionSpec,
    GrammarRegistry,
    OperatorSpec,
    StrategyGrammar,
)
from .models import (
    CandidateBatch,
    DomainComponent,
    GoalSpec,
    Observation,
    Option,
    OptionStatus,
)
from .utils import stable_id
from .verifier import EvidenceVerifier


@dataclass
class DomainRegion:
    """A mutable region in the swarm's shared search map."""

    region_id: str
    label: str
    parent_id: Optional[str] = None
    aliases: List[str] = field(default_factory=list)
    semantic_vector: Dict[str, float] = field(default_factory=dict)
    neighbors: List[str] = field(default_factory=list)
    obligations: List[str] = field(default_factory=list)
    known_boundary: float = 0.0
    unknown_boundary: float = 1.0
    confidence: float = 0.0
    maturity: float = 0.0
    version: int = 1
    status: str = "active"
    visits: int = 0

    def add_neighbor(self, region_id: str) -> None:
        if region_id and region_id != self.region_id and region_id not in self.neighbors:
            self.neighbors.append(region_id)
            self.neighbors.sort()

    def add_alias(self, alias: str) -> None:
        alias = alias.strip()
        if alias and alias != self.label and alias not in self.aliases:
            self.aliases.append(alias)
            self.aliases.sort()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "region_id": self.region_id,
            "label": self.label,
            "parent_id": self.parent_id,
            "aliases": list(self.aliases),
            "semantic_vector": dict(self.semantic_vector),
            "neighbors": list(self.neighbors),
            "obligations": list(self.obligations),
            "known_boundary": self.known_boundary,
            "unknown_boundary": self.unknown_boundary,
            "confidence": self.confidence,
            "maturity": self.maturity,
            "version": self.version,
            "status": self.status,
            "visits": self.visits,
        }


@dataclass
class SearchCursor:
    """Provider-specific continuation state for open-world expansion."""

    provider_id: str
    mode: str = "default"
    offset: int = 0
    token: Optional[str] = None
    query: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.provider_id = str(self.provider_id).strip()
        self.mode = str(self.mode).strip() or "default"
        if not self.provider_id:
            raise ValueError("provider_id is required")
        if self.offset < 0:
            raise ValueError("cursor offset must be non-negative")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "mode": self.mode,
            "offset": self.offset,
            "token": self.token,
            "query": self.query,
            "metadata": dict(self.metadata),
        }


@dataclass
class ExpansionBatch:
    """Output of one generic search-provider expansion call."""

    options: List[Option] = field(default_factory=list)
    discoveries: List[Dict[str, Any]] = field(default_factory=list)
    cursor: Optional[SearchCursor] = None
    exhausted: bool = False
    examined: int = 0
    matched: int = 0
    filtered: int = 0
    duplicates: int = 0
    truncated: bool = False
    paused: bool = False
    # ``progress`` means the provider advanced its cursor/page even when the
    # batch yielded no novel options.  Open-world providers must not be paused
    # merely because one page was all duplicates or low-value results.
    progress: bool = False
    request_cost: int = 1
    evidence_refs: List[str] = field(default_factory=list)
    notes: str = ""


@dataclass
class ExpansionStats:
    """Observable yield and saturation statistics for one provider/region."""

    attempts: int = 0
    produced: int = 0
    examined: int = 0
    matched: int = 0
    filtered: int = 0
    novel: int = 0
    duplicates: int = 0
    discoveries: int = 0
    new_discoveries: int = 0
    blocked: int = 0
    errors: int = 0
    last_error: Optional[str] = None
    exhausted: bool = False
    consecutive_zero: int = 0
    paused: bool = False
    truncated: bool = False
    pause_reason: Optional[str] = None
    last_gain: int = 0
    retry_after_error: int = 0
    requests: int = 0
    starvation_rounds: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "attempts": self.attempts,
            "produced": self.produced,
            "examined": self.examined,
            "matched": self.matched,
            "filtered": self.filtered,
            "novel": self.novel,
            "duplicates": self.duplicates,
            "discoveries": self.discoveries,
            "new_discoveries": self.new_discoveries,
            "blocked": self.blocked,
            "errors": self.errors,
            "last_error": self.last_error,
            "exhausted": self.exhausted,
            "consecutive_zero": self.consecutive_zero,
            "paused": self.paused,
            "truncated": self.truncated,
            "pause_reason": self.pause_reason,
            "last_gain": self.last_gain,
            "retry_after_error": self.retry_after_error,
            "requests": self.requests,
            "starvation_rounds": self.starvation_rounds,
        }


@dataclass
class AgentState:
    """State carried by one exploring individual."""

    agent_id: str
    role: str = "scout"
    current_region: Optional[str] = None
    current_node: Optional[str] = None
    energy: float = 1.0
    exploration_rate: float = 0.35
    sensor_radius: int = 2
    local_memory: List[str] = field(default_factory=list)
    path_history: List[str] = field(default_factory=list)
    status: str = "idle"
    discoveries: int = 0
    metabolic_resets: int = 0

    def remember(self, item: str, limit: int = 64) -> None:
        item = str(item).strip()
        if item:
            self.local_memory.append(item)
            del self.local_memory[:-limit]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "agent_id": self.agent_id,
            "role": self.role,
            "current_region": self.current_region,
            "current_node": self.current_node,
            "energy": self.energy,
            "exploration_rate": self.exploration_rate,
            "sensor_radius": self.sensor_radius,
            "local_memory": list(self.local_memory),
            "path_history": list(self.path_history),
            "status": self.status,
            "discoveries": self.discoveries,
            "metabolic_resets": self.metabolic_resets,
        }


@dataclass
class DiscoveryProposal:
    """A local discovery waiting for independent swarm review."""

    proposal_id: str
    kind: str
    title: str
    source_agent: str
    region_id: Optional[str]
    payload: Dict[str, Any] = field(default_factory=dict)
    evidence_refs: List[str] = field(default_factory=list)
    confidence: float = 0.0
    supporting_agents: List[str] = field(default_factory=list)
    reviewed_agents: List[str] = field(default_factory=list)
    review_evidence_refs: List[str] = field(default_factory=list)
    challenging_agents: List[str] = field(default_factory=list)
    review_notes: List[str] = field(default_factory=list)
    status: str = "proposed"
    goal_version: int = 1
    domain_version: int = 1
    support_strengths: Dict[str, float] = field(default_factory=dict)
    challenge_strengths: Dict[str, float] = field(default_factory=dict)

    @property
    def support_count(self) -> int:
        return len(set(self.supporting_agents))

    @property
    def challenge_count(self) -> int:
        return len(set(self.challenging_agents))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "proposal_id": self.proposal_id,
            "kind": self.kind,
            "title": self.title,
            "source_agent": self.source_agent,
            "region_id": self.region_id,
            "payload": dict(self.payload),
            "evidence_refs": list(self.evidence_refs),
            "confidence": self.confidence,
            "supporting_agents": sorted(set(self.supporting_agents)),
            "reviewed_agents": sorted(set(self.reviewed_agents)),
            "review_evidence_refs": sorted(set(self.review_evidence_refs)),
            "challenging_agents": sorted(set(self.challenging_agents)),
            "review_notes": list(self.review_notes),
            "status": self.status,
            "goal_version": self.goal_version,
            "domain_version": self.domain_version,
            "support_strengths": dict(self.support_strengths),
            "challenge_strengths": dict(self.challenge_strengths),
        }


ExpansionProvider = Callable[[DomainRegion, SearchCursor, AgentState, "SwarmCoordinator"], ExpansionBatch]
ProviderMap = Mapping[str, Sequence[str]]


@dataclass
class SwarmReport:
    """Serializable result for a multi-agent run."""

    goal_id: str
    stop_reason: str
    rounds: int
    steps: int
    goal_version: int
    domain_version: int
    agents: Dict[str, Dict[str, Any]]
    proposals: Dict[str, Dict[str, Any]]
    committed_proposals: List[str]
    pending_proposals: List[str]
    discovered_components: List[str]
    discovered_obligations: List[str]
    pheromone_nodes: int
    visited_nodes: int
    expansion_stats: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    evidence_stats: Dict[str, int] = field(default_factory=dict)
    fairness: Dict[str, Any] = field(default_factory=dict)
    relative_completeness: Dict[str, Any] = field(default_factory=dict)
    budget: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "goal_id": self.goal_id,
            "stop_reason": self.stop_reason,
            "rounds": self.rounds,
            "steps": self.steps,
            "goal_version": self.goal_version,
            "domain_version": self.domain_version,
            "agents": self.agents,
            "proposals": self.proposals,
            "committed_proposals": list(self.committed_proposals),
            "pending_proposals": list(self.pending_proposals),
            "discovered_components": list(self.discovered_components),
            "discovered_obligations": list(self.discovered_obligations),
            "pheromone_nodes": self.pheromone_nodes,
            "visited_nodes": self.visited_nodes,
            "expansion_stats": self.expansion_stats,
            "evidence_stats": self.evidence_stats,
            "fairness": self.fairness,
            "relative_completeness": self.relative_completeness,
            "budget": self.budget,
        }


class SwarmCoordinator:
    """Shared map, local-agent state, pheromone field and proposal consensus."""

    def __init__(
        self,
        ledger: SearchLedger,
        agents: Iterable[AgentState] = (),
        *,
        grammar: Optional[StrategyGrammar] = None,
        capabilities: Optional[CapabilityRegistry] = None,
        min_support: int = 2,
        consensus_threshold: float = 0.70,
        pheromone_decay: float = 0.92,
        seed: int = 0,
        budget_policy: Optional[BudgetPolicy] = None,
    ) -> None:
        if min_support <= 0:
            raise ValueError("min_support must be positive")
        if not 0.0 <= consensus_threshold <= 1.0:
            raise ValueError("consensus_threshold must be in [0, 1]")
        if not 0.0 < pheromone_decay <= 1.0:
            raise ValueError("pheromone_decay must be in (0, 1]")
        self.ledger = ledger
        self.min_support = min_support
        self.consensus_threshold = consensus_threshold
        self.pheromone_decay = pheromone_decay
        self.rng = random.Random(seed)
        self.regions: Dict[str, DomainRegion] = {}
        self.agents: Dict[str, AgentState] = {}
        self.pheromone: Dict[str, float] = {}
        self.inhibition: Dict[str, float] = {}
        self.region_pheromone: Dict[str, float] = {}
        self.pheromone_max: float = 5.0
        self.novelty: Dict[str, float] = {}
        self.visit_density: Dict[str, int] = {}
        self.proposals: Dict[str, DiscoveryProposal] = {}
        self.events: List[Dict[str, Any]] = []
        self.goal_version = 1
        self.domain_version = 1
        self.goal_history: List[Dict[str, Any]] = [
            {"version": self.goal_version, "goal": self.ledger.goal.to_dict()}
        ]
        self.domain_history: List[Dict[str, Any]] = []
        self.providers: Dict[str, ExpansionProvider] = {}
        self.event_sink: Optional[EventSink] = None
        self.provider_weights: Dict[str, float] = {}
        self.pending_host_search: Optional[Dict[str, Any]] = None
        self.evaluators: Dict[str, Callable[..., Any]] = {}
        self.evaluator_routes: Dict[str, Dict[str, Any]] = {}
        self.evaluator_calls: Dict[str, int] = {}
        self.selection_count = 0
        self.capabilities = capabilities or CapabilityRegistry()
        self.grammar_registry = GrammarRegistry(grammar) if grammar is not None else None
        self.region_providers: Dict[str, List[str]] = {}
        self.provider_cursors: Dict[str, SearchCursor] = {}
        self.provider_stats: Dict[str, ExpansionStats] = {}
        self.provider_rotation: Dict[str, int] = {}
        self._provider_round_attempts: Dict[str, set[str]] = {}
        self.expansion_history: List[Dict[str, Any]] = []
        self._policy = {
            "min_support": self.min_support,
            "consensus_threshold": self.consensus_threshold,
            "pheromone_decay": self.pheromone_decay,
            "seed": seed,
        }
        self.budget = BudgetMeter(budget_policy or BudgetPolicy())
        self.sync_regions()
        for agent in agents:
            self.register_agent(agent)

    def sync_regions(self) -> None:
        for component in self.ledger.components.values():
            if component.component_id not in self.regions:
                self.regions[component.component_id] = DomainRegion(
                    region_id=component.component_id,
                    label=component.label,
                    obligations=list(self.ledger.goal.obligations),
                    confidence=1.0 if component.component_id == self.ledger.goal.root_component else 0.0,
                    unknown_boundary=0.0 if component.bounded else 1.0,
                )

    def register_agent(self, agent: AgentState) -> AgentState:
        self.sync_regions()
        if not agent.current_region:
            agent.current_region = self.ledger.goal.root_component
        if agent.current_region not in self.regions:
            raise ValueError(f"unknown agent region: {agent.current_region!r}")
        if agent.agent_id in self.agents:
            raise ValueError(f"duplicate agent_id: {agent.agent_id!r}")
        self.agents[agent.agent_id] = agent
        self._emit("agent_registered", agent_id=agent.agent_id, role=agent.role)
        return agent

    def consume_request(self, count: int = 1) -> bool:
        """Consume external request budget from an adapter or provider."""
        return self.budget.consume_request(count)

    def consume_review(self, count: int = 1) -> bool:
        return self.budget.consume_review(count)

    def register_provider(self, provider_id: str, provider: ExpansionProvider, *, weight: Optional[float] = None) -> None:
        """Register a reusable open-world expansion provider."""
        provider_id = str(provider_id).strip()
        if not provider_id:
            raise ValueError("provider_id is required")
        if not callable(provider):
            raise TypeError("provider must be callable")
        if weight is not None or provider_id not in self.provider_weights:
            self.set_provider_weight(provider_id, weight if weight is not None else getattr(provider, "provider_weight", 1.0))
        self.providers[provider_id] = provider

    def set_provider_weight(self, provider_id: str, weight: float) -> None:
        if isinstance(weight, bool) or not math.isfinite(float(weight)) or float(weight) < 0:
            raise ValueError("provider weight must be finite and non-negative")
        self.provider_weights[provider_id] = float(weight)

    def register_provider_factory(self, capability_id: str, factory: Callable[..., Any]) -> None:
        """Register a trusted factory that can be activated by a committed proposal."""
        self.capabilities.register_provider_factory(capability_id, factory)

    def register_evaluator_factory(self, capability_id: str, factory: Callable[..., Any]) -> None:
        """Register a trusted evaluator capability for domain adapters."""
        self.capabilities.register_evaluator_factory(capability_id, factory)

    def resume_provider(self, region_id: str, provider_id: str) -> None:
        """Explicitly reopen a low-yield route without discarding its cursor."""
        stats = self.provider_stats[self._provider_key(region_id, provider_id)]
        stats.paused = False
        stats.consecutive_zero = 0
        stats.pause_reason = None

    def attach_provider(self, region_id: str, provider_id: str) -> None:
        self._region(region_id)
        if provider_id not in self.providers:
            raise ValueError(f"unknown provider: {provider_id!r}")
        ids = self.region_providers.setdefault(region_id, [])
        if provider_id not in ids:
            ids.append(provider_id)

    def _provider_key(self, region_id: str, provider_id: str) -> str:
        return f"{region_id}::{provider_id}"

    def begin_provider_round(self) -> None:
        """Reset per-round route coverage before agents request expansions."""
        self._provider_round_attempts.clear()

    def _provider_candidates(self, region_id: str) -> List[str]:
        return [
            provider_id
            for provider_id in self.region_providers.get(region_id, [])
            if provider_id in self.providers
            and self.provider_weights.get(provider_id, 1.0) > 0
            and not getattr(self.providers[provider_id], "routing_blocked", False)
            and not self.provider_stats.setdefault(self._provider_key(region_id, provider_id), ExpansionStats()).exhausted
            and not self.provider_stats[self._provider_key(region_id, provider_id)].paused
        ]

    def _provider_base_weights(self, provider_ids: List[str]) -> Dict[str, float]:
        weights = {pid: self.provider_weights.get(pid, 1.0) for pid in provider_ids}
        host_ids = [pid for pid in provider_ids
                    if getattr(self.providers[pid], "host_native_search", False)]
        supplementary = [pid for pid in provider_ids if pid not in host_ids]
        if host_ids and supplementary:
            total = sum(weights[pid] for pid in supplementary)
            for pid in supplementary:
                weights[pid] /= total
        return weights

    def _provider_allocation_weights(
        self,
        region_id: str,
        provider_ids: List[str],
    ) -> Dict[str, float]:
        if not provider_ids:
            return {}
        base_weights = self._provider_base_weights(provider_ids)
        rates = {}
        for provider_id in provider_ids:
            stats = self.provider_stats.get(
                self._provider_key(region_id, provider_id), ExpansionStats()
            )
            gain = stats.novel + stats.new_discoveries
            # A small prior keeps new routes eligible while smoothing noisy early results.
            rates[provider_id] = (gain + 1.0) / (stats.attempts + 5.0)
        mean_rate = sum(rates.values()) / len(rates)
        return {
            provider_id: base_weights[provider_id] * max(
                0.9,
                min(1.1, 1.0 + 0.1 * (rate / max(mean_rate, 1e-12) - 1.0)),
            )
            for provider_id, rate in rates.items()
        }

    def _choose_provider(self, region_id: str) -> Optional[str]:
        candidates = self._provider_candidates(region_id)
        if not candidates:
            return None
        served_this_round = self._provider_round_attempts.setdefault(region_id, set())
        unserved = [provider_id for provider_id in candidates if provider_id not in served_this_round]
        weights = self._provider_allocation_weights(region_id, candidates)
        priorities = set(self._provider_base_weights(candidates).values())
        if len(priorities) > 1:
            overdue = [pid for pid in unserved if self.provider_stats[
                self._provider_key(region_id, pid)
            ].starvation_rounds >= self.budget.policy.max_starvation_rounds]
            if overdue:
                return max(overdue, key=lambda pid: self.provider_stats[
                    self._provider_key(region_id, pid)
                ].starvation_rounds)
            # Weighted fair service: host search gets the first and most calls;
            # supplementary routes still receive finite exploration opportunities.
            return min(candidates, key=lambda pid: (
                (self.provider_stats[self._provider_key(region_id, pid)].attempts + 1)
                / weights[pid], -self.provider_weights.get(pid, 1.0), candidates.index(pid),
            ))
        pool = unserved or candidates
        return min(pool, key=lambda provider_id: (
            self.provider_stats[self._provider_key(region_id, provider_id)].attempts
            / weights[provider_id],
            -self.provider_stats[self._provider_key(region_id, provider_id)].starvation_rounds,
            self.provider_stats[self._provider_key(region_id, provider_id)].consecutive_zero,
            candidates.index(provider_id),
        ))

    def expand_region(self, agent_id: str, region_id: Optional[str] = None) -> Optional[tuple[str, ExpansionBatch]]:
        """Run the currently selected provider for an open region."""
        agent = self.agents[agent_id]
        region = self._region(region_id or agent.current_region)
        provider_id = self._choose_provider(region.region_id)
        if provider_id is None:
            return None
        self._provider_round_attempts.setdefault(region.region_id, set()).add(provider_id)
        key = self._provider_key(region.region_id, provider_id)
        cursor = self.provider_cursors.setdefault(key, SearchCursor(provider_id=provider_id))
        stats = self.provider_stats.setdefault(key, ExpansionStats())
        self._emit("provider_selected", agent_id=agent_id, region_id=region.region_id,
                   provider_id=provider_id, configured_weight=self.provider_weights.get(provider_id, 1.0),
                   allocation_weights=self._provider_allocation_weights(region.region_id, self._provider_candidates(region.region_id)))
        prepare = getattr(self.providers[provider_id], "prepare", None)
        if self.budget.requests_remaining > 0 and callable(prepare):
            try:
                prepare(region, cursor)
            except HostSearchPending as pending:
                self.pending_host_search = dict(pending.request)
                self._emit("host_search_requested", **pending.request)
                raise
        if not self.budget.consume_request(1):
            stats.paused = True
            stats.pause_reason = "request_budget_exhausted"
            self.expansion_history.append({
                "region_id": region.region_id,
                "provider_id": provider_id,
                "mode": cursor.mode,
                "produced": 0,
                "discoveries": 0,
                "exhausted": False,
                "paused": True,
                "pause_reason": "request_budget_exhausted",
            })
            return provider_id, ExpansionBatch(
                cursor=cursor,
                paused=True,
                progress=False,
                request_cost=0,
                notes="request budget exhausted",
            )
        stats.requests += 1
        try:
            batch = self.providers[provider_id](region, cursor, agent, self)
        except Exception as exc:
            stats.attempts += 1
            stats.errors += 1
            stats.last_error = f"{type(exc).__name__}: {exc}"
            stats.last_gain = 0
            stats.retry_after_error += 1
            self.expansion_history.append({
                "region_id": region.region_id,
                "provider_id": provider_id,
                "mode": cursor.mode,
                "produced": 0,
                "discoveries": 0,
                "exhausted": False,
                "error": stats.last_error,
            })
            self._emit(
                "expansion_error",
                agent_id=agent_id,
                region_id=region.region_id,
                provider_id=provider_id,
                error=stats.last_error,
            )
            # A transport failure does not advance or pause the route. The
            # next expansion attempt may retry the same cursor.
            return provider_id, ExpansionBatch(cursor=cursor, paused=False, notes=stats.last_error)
        if not isinstance(batch, ExpansionBatch):
            raise TypeError("expansion provider must return ExpansionBatch")
        if batch.cursor is not None and batch.cursor.provider_id != provider_id:
            raise ValueError(
                f"provider {provider_id!r} returned cursor for {batch.cursor.provider_id!r}"
            )
        stats.attempts += 1
        stats.produced += len(batch.options)
        stats.examined += max(0, int(batch.examined))
        stats.matched += max(0, int(batch.matched))
        stats.filtered += max(0, int(batch.filtered))
        stats.discoveries += len(batch.discoveries)
        stats.exhausted = bool(batch.exhausted)
        stats.truncated = bool(batch.truncated)
        stats.paused = bool(batch.paused or batch.truncated)
        stats.pause_reason = "depth_cap" if batch.truncated else ("provider_paused" if batch.paused else None)
        stats.last_error = None
        self.provider_cursors[key] = batch.cursor or SearchCursor(
            provider_id=provider_id,
            mode=cursor.mode,
            offset=cursor.offset + max(len(batch.options), int(batch.examined)),
            token=cursor.token,
            query=cursor.query,
            metadata=dict(cursor.metadata),
        )
        if batch.exhausted:
            self.provider_rotation[region.region_id] = self.provider_rotation.get(region.region_id, 0) + 1
        self.expansion_history.append({
            "region_id": region.region_id,
            "provider_id": provider_id,
            "mode": self.provider_cursors[key].mode,
            "produced": len(batch.options),
            "examined": batch.examined,
            "matched": batch.matched,
            "filtered": batch.filtered,
            "duplicates": batch.duplicates,
            "discoveries": len(batch.discoveries),
            "exhausted": batch.exhausted,
            "truncated": batch.truncated,
            "paused": batch.paused,
            "notes": batch.notes,
        })
        self._emit(
            "expansion_attempt",
            agent_id=agent_id,
            region_id=region.region_id,
            provider_id=provider_id,
            produced=len(batch.options),
            examined=batch.examined,
            matched=batch.matched,
            filtered=batch.filtered,
            duplicates=batch.duplicates,
            discoveries=len(batch.discoveries),
            exhausted=batch.exhausted,
        )
        return provider_id, batch

    def record_expansion_gain(
        self,
        region_id: str,
        provider_id: str,
        *,
        novel: int,
        duplicates: int,
        new_discoveries: int = 0,
        zero_yield_patience: int = 3,
        progress: bool = False,
    ) -> None:
        stats = self.provider_stats.setdefault(self._provider_key(region_id, provider_id), ExpansionStats())
        stats.novel += max(0, int(novel))
        stats.duplicates += max(0, int(duplicates))
        stats.new_discoveries += max(0, int(new_discoveries))
        stats.last_gain = max(0, int(novel)) + max(0, int(new_discoveries))
        if self.expansion_history and self.expansion_history[-1].get("error"):
            # Transport failures provide no evidence about relevance or saturation.
            stats.paused = False
            stats.pause_reason = "retry_pending"
            self.expansion_history[-1].update({"paused": False, "yield_unknown": True, "retryable": True})
            return
        if stats.truncated or stats.paused:
            self.expansion_history[-1].update({"truncated": stats.truncated, "paused": True,
                                               "pause_reason": stats.pause_reason})
            return
        if progress and stats.last_gain == 0:
            # The route advanced (for example to the next page/query), so a
            # zero-novel page is not evidence that the open world is exhausted.
            stats.consecutive_zero = 0
        else:
            stats.consecutive_zero = stats.consecutive_zero + 1 if stats.last_gain == 0 else 0
            stats.blocked += int(stats.last_gain == 0)
        stats.paused = stats.consecutive_zero >= zero_yield_patience
        stats.pause_reason = "zero_yield" if stats.paused else None
        if self.expansion_history:
            self.expansion_history[-1].update({
                "novel": novel, "duplicates": duplicates,
                "new_discoveries": new_discoveries,
                "consecutive_zero": stats.consecutive_zero, "paused": stats.paused,
            })
        if stats.last_gain > 0:
            stats.last_error = None

    def expansion_report(self) -> Dict[str, Dict[str, Any]]:
        result = {}
        for key, value in self.provider_stats.items():
            item = value.to_dict()
            cursor = self.provider_cursors.get(key)
            item["cursor"] = cursor.to_dict() if cursor else None
            result[key] = item
        return result

    def fairness_report(self) -> Dict[str, Any]:
        """Return route and region deficits for the current run window."""
        routes: Dict[str, Dict[str, Any]] = {}
        for region_id, provider_ids in self.region_providers.items():
            active_ids = self._provider_candidates(region_id)
            weights = self._provider_allocation_weights(region_id, active_ids)
            attempts = {
                provider_id: self.provider_stats.get(
                    self._provider_key(region_id, provider_id), ExpansionStats()
                ).attempts
                for provider_id in provider_ids
            }
            maximum = max(attempts.values(), default=0)
            for provider_id, count in attempts.items():
                key = self._provider_key(region_id, provider_id)
                stats = self.provider_stats.get(key, ExpansionStats())
                routes[key] = {
                    "attempts": count,
                    "fairness_deficit": maximum - count,
                    "active": provider_id in active_ids,
                    "starvation_rounds": stats.starvation_rounds,
                    "yield_per_attempt": round(
                        (stats.novel + stats.new_discoveries) / max(1, stats.attempts), 4
                    ),
                    "allocation_weight": round(weights.get(provider_id, 0.0), 4),
                    "configured_weight": self.provider_weights.get(provider_id, 1.0),
                    "routing_blocked": bool(getattr(self.providers.get(provider_id), "routing_blocked", False)),
                }
        region_attempts = {
            region_id: sum(
                self.provider_stats.get(self._provider_key(region_id, provider_id), ExpansionStats()).attempts
                for provider_id in provider_ids
            )
            for region_id, provider_ids in self.region_providers.items()
        }
        maximum_region = max(region_attempts.values(), default=0)
        minimum_route_quota_met = all(
            item["attempts"] > 0 or not item["active"]
            for item in routes.values()
        )
        minimum_region_quota_met = all(count > 0 for count in region_attempts.values())
        return {
            "window": self.budget.policy.fairness_window,
            "max_starvation_rounds": self.budget.policy.max_starvation_rounds,
            "routes": routes,
            "regions": {
                region_id: {
                    "attempts": count,
                    "fairness_deficit": maximum_region - count,
                }
                for region_id, count in region_attempts.items()
            },
            "minimum_route_quota_met": minimum_route_quota_met,
            "minimum_region_quota_met": minimum_region_quota_met,
        }

    def update_starvation_rounds(self, attempts_before: Mapping[str, int]) -> None:
        """Advance fairness counters once per scheduler round."""
        for key, stats in self.provider_stats.items():
            if stats.exhausted or stats.paused:
                stats.starvation_rounds = 0
                continue
            if stats.attempts == int(attempts_before.get(key, stats.attempts)):
                stats.starvation_rounds += 1
            else:
                stats.starvation_rounds = 0

    def relative_completeness_report(self) -> Dict[str, Any]:
        """Report measurable search-prefix coverage without claiming global completeness."""
        stats = self.expansion_report()
        examined = sum(item.get("examined", 0) for item in stats.values())
        novel = sum(item.get("novel", 0) for item in stats.values())
        discoveries = sum(item.get("new_discoveries", 0) for item in stats.values())
        attempts = sum(item.get("attempts", 0) for item in stats.values())
        pending = sum(
            proposal.status in {"proposed", "reviewing"}
            for proposal in self.proposals.values()
        )
        unknown_boundary_mass = sum(max(0.0, region.unknown_boundary) for region in self.regions.values())
        reachable = self.ledger.reachable_components()
        return {
            "claim": "budgeted_prefix_only",
            "provider_attempts": attempts,
            "examined_rows": examined,
            "novel_sources": novel,
            "new_discoveries": discoveries,
            "novelty_per_examined": novel / max(1, examined),
            "unknown_boundary_mass": unknown_boundary_mass,
            "region_count": len(self.regions),
            "reachable_region_count": len(reachable),
            "unconnected_region_count": len(set(self.regions) - reachable),
            "pending_proposals": pending,
            "grammar_version": self.grammar_registry.current.version if self.grammar_registry else None,
        }

    def _emit(self, kind: str, **payload: Any) -> Dict[str, Any]:
        event = {
            "kind": kind,
            "goal_version": self.goal_version,
            "domain_version": self.domain_version,
            **payload,
        }
        self.events.append(event)
        if self.event_sink is not None:
            self.event_sink(event)
        return event

    def _region(self, region_id: Optional[str]) -> DomainRegion:
        self.sync_regions()
        region_id = region_id or self.ledger.goal.root_component
        if region_id not in self.regions:
            raise ValueError(f"unknown region: {region_id!r}")
        return self.regions[region_id]

    def spawn_boundary_probe(
        self,
        agent_id: str,
        region_id: Optional[str] = None,
        *,
        action: str = "sense_unknown_boundary",
        expected_gain: float = 0.65,
    ) -> Option:
        agent = self.agents[agent_id]
        region = self._region(region_id or agent.current_region)
        # Keep one live probe per region, but allow a new probe after the
        # previous one has been consumed.  The agent/path component prevents
        # an open-world region from getting stuck on one already-verified
        # option.
        live_probe = next(
            (
                item
                for item in self.ledger.options.values()
                if item.component_id == region.region_id
                and item.kind == "boundary_probe"
                and self.ledger.status.get(item.option_id) == OptionStatus.FRONTIER.value
            ),
            None,
        )
        if live_probe is not None:
            return live_probe
        probe_id = f"probe-{stable_id(region.region_id, action, agent_id, len(agent.path_history), self.domain_version)}"
        option = Option(
            option_id=probe_id,
            component_id=region.region_id,
            title=f"probe unknown boundary of {region.label}",
            vector={
                "boundary_probe": 1.0,
                "unknown_boundary": region.unknown_boundary,
                "probe_index": float(len(agent.path_history)),
            },
            parent_id=agent.current_node,
            actions=[action],
            expected_gain=expected_gain,
            uncertainty=max(0.5, region.unknown_boundary),
            cost=1.0,
            risk=0.1,
            kind="boundary_probe",
        )
        if self.ledger.add_option(option):
            self.novelty[option.option_id] = 1.0
            self._emit(
                "boundary_probe_created",
                agent_id=agent_id,
                region_id=region.region_id,
                option_id=option.option_id,
            )
            return option
        existing_id = self.ledger.signatures.get(option.signature)
        if existing_id is None:
            raise RuntimeError("boundary probe was rejected without a deduplicated option")
        return self.ledger.options[existing_id]

    def _ancestor_pheromone(self, option: Option, max_hops: int = 4, gamma: float = 0.60) -> float:
        total = 0.0
        cursor = option.parent_id
        seen: set[str] = {option.option_id}
        for hop in range(max_hops):
            if not cursor or cursor in seen:
                break
            seen.add(cursor)
            total += (gamma ** hop) * self.pheromone.get(cursor, 0.0)
            parent_opt = self.ledger.options.get(cursor)
            cursor = parent_opt.parent_id if parent_opt is not None else None
        return min(self.pheromone_max, total)

    def _option_distance(self, agent: AgentState, option: Option, max_hops: int = 6) -> int:
        if not agent.current_node or agent.current_node == option.option_id:
            return 0 if (not agent.current_region or agent.current_region == option.component_id) else 2
        if option.parent_id == agent.current_node:
            return 1
        # Check short lineage locality first before falling back to region distance.
        ancestors_a: Dict[str, int] = {}
        cur: Optional[str] = agent.current_node
        for d in range(max_hops):
            if not cur or cur in ancestors_a:
                break
            ancestors_a[cur] = d
            opt = self.ledger.options.get(cur)
            cur = opt.parent_id if opt is not None else None
        cur = option.option_id
        for d in range(max_hops):
            if not cur:
                break
            if cur in ancestors_a:
                return ancestors_a[cur] + d
            opt = self.ledger.options.get(cur)
            cur = opt.parent_id if opt is not None else None
        if agent.current_region == option.component_id:
            return 2
        current_reg = self.regions.get(agent.current_region or "")
        if current_reg and option.component_id in current_reg.neighbors:
            return 3
        return 4

    def _score(self, agent: AgentState, option: Option) -> float:
        visits = self.visit_density.get(option.option_id, 0)
        novelty = self.novelty.get(option.option_id, 1.0 / (1.0 + visits))
        pheromone = self.pheromone.get(option.option_id, 0.0)
        ancestor_pheromone = self._ancestor_pheromone(option)
        region_trail = self.region_pheromone.get(option.component_id, 0.0)
        local_inhibition = self.inhibition.get(option.option_id, 0.0) + (
            0.5 * self.inhibition.get(option.parent_id, 0.0) if option.parent_id else 0.0
        )
        region = self._region(option.component_id)
        goal_vector = self.ledger.goal.intent_vector
        if goal_vector:
            from .adapters import vectorize_text
            option_vector = option.vector or vectorize_text(option.title)
        else:
            option_vector = option.vector
        if goal_vector and option_vector:
            # Exclude structural summary counts when computing topical cosine alignment.
            structural = {"token_count", "unique_token_count"}
            g_keys = {k for k in goal_vector if k not in structural} if any(k not in structural for k in goal_vector) else set(goal_vector)
            o_keys = {k for k in option_vector if k not in structural} if any(k not in structural for k in option_vector) else set(option_vector)
            shared = g_keys & o_keys
            alignment = sum(goal_vector[key] * option_vector[key] for key in shared)
            norm_goal = math.sqrt(sum(goal_vector[k] * goal_vector[k] for k in g_keys))
            norm_option = math.sqrt(sum(option_vector[k] * option_vector[k] for k in o_keys))
            alignment = alignment / max(1e-9, norm_goal * norm_option)
        else:
            alignment = 0.0
        gain = option.expected_gain * (0.5 + option.uncertainty)
        cost = max(0.1, option.cost * (1.0 + option.risk))
        exploration = agent.exploration_rate * novelty
        role_bonus = {
            "scout": 0.20 * option.uncertainty + 0.10 * region.unknown_boundary,
            "bridge": 0.25 * float(option.kind == "bridge"),
            "auditor": 0.15 * float(bool(option.evidence_refs)),
            "forager": 0.15 * option.expected_gain + 0.10 * ancestor_pheromone,
            "synthesizer": 0.15 * float(len(option.evidence_refs) > 1 or option.kind == "bridge"),
        }.get(agent.role, 0.0)
        memory_penalty = 0.10 if option.title in agent.local_memory else 0.0
        hops = self._option_distance(agent, option)
        beyond_sensor = max(0, hops - max(1, agent.sensor_radius))
        locality_penalty = 0.0 if agent.role in {"scout", "bridge"} else 0.12 * beyond_sensor
        if agent.energy < 0.15:
            # Fatigued individuals pivot toward open boundaries / new regions rather than stalling.
            metabolic_term = (
                0.25 * region.unknown_boundary
                + 0.15 * float(option.component_id != agent.current_region or option.kind in {"boundary_probe", "bridge"})
                - 0.15 * max(0.0, option.cost - 1.0)
            )
        else:
            metabolic_term = -0.15 * max(0.0, option.cost - 1.0 - agent.energy)
        boundary_bonus = 0.15 * region.unknown_boundary
        stigmergy = 0.20 * (pheromone + ancestor_pheromone) + 0.05 * region_trail - 0.25 * local_inhibition
        return (gain / cost + exploration + stigmergy
                + 0.25 * alignment + role_bonus + boundary_bonus
                + metabolic_term - memory_penalty - locality_penalty)

    def choose_move(self, agent_id: str, options: Sequence[Option]) -> Optional[Option]:
        if not options:
            return None
        self.selection_count += 1
        if self.selection_count % 4 == 0:
            eligible = {option.option_id for option in options}
            oldest = next((option for option in self.ledger.options.values()
                           if option.option_id in eligible), options[0])
            self._emit("candidate_selected", agent_id=agent_id, option_id=oldest.option_id,
                       reason="oldest eligible candidate receives reserved fairness service")
            return oldest
        agent = self.agents[agent_id]
        scored = [(self._score(agent, option), option) for option in options]
        scored.sort(key=lambda pair: (-pair[0], pair[1].option_id))
        if len(scored) > 1 and self.rng.random() < agent.exploration_rate:
            # Shift-invariant window + Boltzmann sampling: safe even when all scores are negative.
            top_score = scored[0][0]
            bottom_score = scored[-1][0]
            spread = max(1.0, top_score - bottom_score)
            cutoff = top_score - 0.15 * spread
            pool = [(score, option) for score, option in scored if score >= cutoff] or [scored[0]]
            temperature = max(0.10, 0.25 * spread)
            weights = [math.exp(min(0.0, (score - top_score) / temperature)) for score, _ in pool]
            pick = self.rng.random() * sum(weights)
            acc = 0.0
            for weight, (_, option) in zip(weights, pool):
                acc += weight
                if pick <= acc:
                    return option
            return pool[-1][1]
        return scored[0][1]

    def evaluate(self, option: Option, goal: GoalSpec, fallback: Callable[..., Any]) -> Observation:
        evaluator_id = option.evaluator_id
        if evaluator_id is None:
            committed_versions = {entry["evaluator_id"]: entry["version"]
                                  for entry in self.domain_history if "evaluator_id" in entry}
            routes = sorted(reversed(list(self.evaluator_routes.items())),
                            key=lambda item: committed_versions.get(item[0], 0), reverse=True)
            for key, route in routes:
                regions = route.get("regions", [])
                kinds = route.get("kinds", [])
                if (not regions or option.component_id in regions) and (not kinds or option.kind in kinds):
                    evaluator_id = key
                    break
        if evaluator_id is None:
            return fallback(option, goal)
        if evaluator_id not in self.evaluators:
            raise ValueError(f"evaluator is unavailable: {evaluator_id}")
        proposal = next((item for item in self.proposals.values()
                         if item.kind == "new_evaluator" and item.payload.get("evaluator_id") == evaluator_id), None)
        descriptor = self.capabilities.descriptors.get(proposal.payload.get("evaluator_factory")) if proposal else None
        used = self.evaluator_calls.get(evaluator_id, 0)
        if descriptor and used >= descriptor.max_calls:
            raise RuntimeError(f"evaluator call limit reached: {evaluator_id}")
        self.evaluator_calls[evaluator_id] = used + 1
        self._emit("evaluator_selected", option_id=option.option_id, evaluator_id=evaluator_id)
        started = time.monotonic()
        result = self.evaluators[evaluator_id](option, goal)
        if descriptor and time.monotonic() - started > descriptor.max_seconds:
            raise TimeoutError(f"evaluator exceeded declared duration: {evaluator_id}")
        return result

    def move(self, agent_id: str, option: Option, reward: float = 0.0) -> None:
        agent = self.agents[agent_id]
        region = self._region(option.component_id)
        relocated = agent.energy < 0.15 and (
            option.component_id != agent.current_region or option.kind in {"boundary_probe", "bridge"}
        )
        agent.current_region = region.region_id
        agent.current_node = option.option_id
        agent.path_history.append(option.option_id)
        agent.status = "moving"
        if relocated:
            agent.energy = 0.85
            agent.metabolic_resets += 1
        else:
            agent.energy = max(0.0, agent.energy - 0.20 * min(option.cost, 2.0))
        agent.remember(option.title)
        region.visits += 1
        self.visit_density[option.option_id] = self.visit_density.get(option.option_id, 0) + 1
        self.novelty[option.option_id] = 1.0 / (1.0 + self.visit_density[option.option_id])
        self.deposit_pheromone(option.option_id, max(0.0, reward))
        self._emit("agent_moved", agent_id=agent_id, option_id=option.option_id, region_id=region.region_id)

    def deposit_pheromone(self, node_id: str, amount: float = 1.0) -> None:
        if amount <= 0.0:
            return
        self.pheromone[node_id] = min(
            self.pheromone_max,
            self.pheromone.get(node_id, 0.0) + max(0.0, amount),
        )

    def deposit_inhibition(self, node_id: str, amount: float = 1.0) -> None:
        if amount <= 0.0:
            return
        self.inhibition[node_id] = min(
            self.pheromone_max,
            self.inhibition.get(node_id, 0.0) + max(0.0, amount),
        )

    def _backpropagate_pheromone(self, option: Option, amount: float, *, max_hops: int = 4, gamma: float = 0.60) -> None:
        if amount <= 0.0:
            return
        self.region_pheromone[option.component_id] = min(
            self.pheromone_max,
            self.region_pheromone.get(option.component_id, 0.0) + 0.35 * amount,
        )
        cursor = option.parent_id
        seen: set[str] = {option.option_id}
        for hop in range(1, max_hops + 1):
            if not cursor or cursor in seen:
                break
            seen.add(cursor)
            self.deposit_pheromone(cursor, (gamma ** hop) * amount)
            parent_opt = self.ledger.options.get(cursor)
            cursor = parent_opt.parent_id if parent_opt is not None else None

    def evaporate_pheromone(self) -> None:
        for mapping in (self.pheromone, self.inhibition, self.region_pheromone):
            for key in list(mapping):
                mapping[key] *= self.pheromone_decay
                if mapping[key] < 1e-9:
                    del mapping[key]

    def observe(self, agent_id: str, observation: Observation) -> List[DiscoveryProposal]:
        agent = self.agents[agent_id]
        for fact in observation.facts:
            agent.remember(fact)
        if observation.notes:
            agent.remember(observation.notes)
        option = self.ledger.options.get(agent.current_node) if agent.current_node else None
        if agent.current_node:
            self.deposit_pheromone(agent.current_node, observation.evidence_strength)
            if option is not None:
                if observation.success and observation.evidence_strength > 0.0:
                    self._backpropagate_pheromone(option, observation.evidence_strength)
                elif not observation.success:
                    penalty = max(0.25, 1.0 - 0.5 * observation.evidence_strength)
                    self.deposit_inhibition(agent.current_node, penalty)
                    if option.parent_id:
                        self.deposit_inhibition(option.parent_id, 0.35 * penalty)
            if option is not None and option.kind == "boundary_probe" and observation.success:
                region = self._region(agent.current_region)
                region.known_boundary = min(
                    1.0, region.known_boundary + 0.05 * max(observation.evidence_strength, 0.1)
                )
                region.unknown_boundary = max(
                    0.0, region.unknown_boundary - 0.03 * max(observation.evidence_strength, 0.1)
                )
        proposals: List[DiscoveryProposal] = []
        for discovery in observation.discoveries:
            proposal = self.submit_discovery(agent_id, discovery)
            proposals.append(proposal)
        agent.discoveries += len(proposals)
        energy_gain = (0.50 * observation.evidence_strength if observation.success else 0.0) + (
            0.25 if proposals else 0.0
        )
        if energy_gain > 0.0:
            agent.energy = min(1.0, agent.energy + energy_gain)
        elif agent.energy <= 0.05:
            # Prevent permanent energy starvation on long fruitless corridors.
            agent.energy = 0.85
            agent.metabolic_resets += 1
        self._emit(
            "observation_shared",
            agent_id=agent_id,
            node_id=agent.current_node,
            discovery_count=len(proposals),
            evidence_strength=observation.evidence_strength,
        )
        return proposals

    def submit_discovery(self, agent_id: str, discovery: Mapping[str, Any]) -> DiscoveryProposal:
        if agent_id not in self.agents:
            raise ValueError(f"unknown agent_id: {agent_id!r}")
        kind = str(discovery.get("kind", "boundary_expansion"))
        title = str(discovery.get("title", "")).strip()
        if not title:
            raise ValueError("discovery title is required")
        region_id = discovery.get("region_id") or self.agents[agent_id].current_region
        payload = dict(discovery.get("payload", {}))
        proposal_id = str(
            discovery.get("proposal_id")
            or f"proposal-{stable_id(kind, title.lower(), region_id, payload)}"
        )
        confidence = min(1.0, max(0.0, float(discovery.get("confidence", 0.5))))
        proposal = self.proposals.get(proposal_id)
        if proposal is None:
            proposal = DiscoveryProposal(
                proposal_id=proposal_id,
                kind=kind,
                title=title,
                source_agent=agent_id,
                region_id=str(region_id) if region_id else None,
                payload=payload,
                evidence_refs=[str(item) for item in discovery.get("evidence_refs", [])],
                confidence=confidence,
                supporting_agents=[agent_id],
                goal_version=self.goal_version,
                domain_version=self.domain_version,
                support_strengths={agent_id: confidence},
            )
            self.proposals[proposal_id] = proposal
            self._emit(
                "discovery_proposed",
                proposal_id=proposal_id,
                agent_id=agent_id,
                proposal_kind=kind,
                title=title,
            )
        else:
            if agent_id not in proposal.supporting_agents:
                proposal.supporting_agents.append(agent_id)
            proposal.support_strengths[agent_id] = max(
                proposal.support_strengths.get(agent_id, 0.0), confidence
            )
            # Repeated submissions add support, but are not an evidence review.
            proposal.confidence = max(proposal.confidence, confidence)
            proposal.status = "reviewing"
            self._emit(
                "discovery_repeated",
                proposal_id=proposal_id,
                agent_id=agent_id,
                support_count=proposal.support_count,
            )
        return proposal

    def review_proposal(
        self,
        proposal_id: str,
        reviewer_id: str,
        *,
        approve: bool,
        evidence_strength: float,
        note: str = "",
        evidence_refs: Sequence[str] = (),
    ) -> DiscoveryProposal:
        if reviewer_id not in self.agents:
            raise ValueError(f"unknown reviewer_id: {reviewer_id!r}")
        proposal = self.proposals[proposal_id]
        if reviewer_id == proposal.source_agent:
            raise ValueError("proposal review must come from an independent agent")
        independent_refs = sorted({str(ref).strip() for ref in evidence_refs if str(ref).strip()} -
                                  set(proposal.evidence_refs))
        if not independent_refs:
            raise ValueError("proposal review requires evidence_refs independent of the proposal source")
        evidence_strength = min(1.0, max(0.0, float(evidence_strength)))
        if approve:
            proposal.confidence = max(proposal.confidence, evidence_strength)
            proposal.support_strengths[reviewer_id] = max(
                proposal.support_strengths.get(reviewer_id, 0.0), evidence_strength
            )
            proposal.challenge_strengths.pop(reviewer_id, None)
            if reviewer_id not in proposal.supporting_agents:
                proposal.supporting_agents.append(reviewer_id)
            if reviewer_id not in proposal.reviewed_agents:
                proposal.reviewed_agents.append(reviewer_id)
            proposal.challenging_agents = [
                item for item in proposal.challenging_agents if item != reviewer_id
            ]
        else:
            # Challenging counter-evidence must never inflate positive proposal confidence.
            proposal.challenge_strengths[reviewer_id] = max(
                proposal.challenge_strengths.get(reviewer_id, 0.0), evidence_strength
            )
            proposal.support_strengths.pop(reviewer_id, None)
            proposal.supporting_agents = [
                item for item in proposal.supporting_agents if item != reviewer_id
            ]
            proposal.reviewed_agents = [
                item for item in proposal.reviewed_agents if item != reviewer_id
            ]
            if reviewer_id not in proposal.challenging_agents:
                proposal.challenging_agents.append(reviewer_id)
        proposal.review_evidence_refs = sorted(set(proposal.review_evidence_refs) | set(independent_refs))
        if note:
            proposal.review_notes.append(note)
        proposal.status = "reviewing"
        self._emit(
            "discovery_reviewed",
            proposal_id=proposal_id,
            reviewer_id=reviewer_id,
            approve=approve,
            support_count=proposal.support_count,
            challenge_count=proposal.challenge_count,
        )
        self.try_commit(proposal_id)
        return proposal

    def try_commit(self, proposal_id: str) -> bool:
        proposal = self.proposals[proposal_id]
        if proposal.status == "committed":
            return True
        # A batch may contain several independent provider/evaluator proposals.
        # Activating the first provider updates domain_version, but that must
        # not invalidate its siblings: their payloads were already reviewed
        # against the same goal and grammar.  Grammar/domain proposals remain
        # strict because they can change the meaning of later proposals.
        domain_version_mismatch = proposal.domain_version != self.domain_version
        sibling_capability = proposal.kind in {"new_candidate_provider", "new_evaluator"}
        if proposal.goal_version != self.goal_version or (
            domain_version_mismatch and not sibling_capability
        ):
            proposal.status = "stale"
            self._emit("discovery_stale", proposal_id=proposal_id,
                       proposal_goal_version=proposal.goal_version,
                       current_goal_version=self.goal_version,
                       proposal_domain_version=proposal.domain_version,
                       current_domain_version=self.domain_version)
            return False
        support_mass = (
            sum(proposal.support_strengths.values())
            if proposal.support_strengths
            else proposal.confidence * proposal.support_count
        )
        challenge_mass = sum(proposal.challenge_strengths.values())
        if proposal.challenge_count > 0 and (
            proposal.challenge_count >= proposal.support_count
            or (challenge_mass > 0.0 and challenge_mass >= support_mass)
        ):
            proposal.status = "challenged"
            return False
        if proposal.support_count < self.min_support:
            return False
        if not proposal.reviewed_agents:
            return False
        effective_confidence = (
            proposal.confidence
            if challenge_mass <= 0.0
            else proposal.confidence * (support_mass / (support_mass + challenge_mass + 0.15))
        )
        if effective_confidence < self.consensus_threshold:
            return False
        committed = self._apply_proposal(proposal)
        if committed:
            proposal.status = "committed"
            self._emit(
                "discovery_committed",
                proposal_id=proposal_id,
                proposal_kind=proposal.kind,
                title=proposal.title,
                support_count=proposal.support_count,
            )
        return committed

    def _apply_proposal(self, proposal: DiscoveryProposal) -> bool:
        kind = proposal.kind
        payload = proposal.payload
        if kind in {"new_strategy_grammar", "new_dimension", "new_operator"}:
            if self.grammar_registry is None:
                return False
            current = self.grammar_registry.current
            parent_version = int(payload.get("parent_grammar_version", current.version))
            if parent_version != current.version:
                return False
            if kind == "new_strategy_grammar":
                raw = payload.get("grammar")
                if raw:
                    grammar = StrategyGrammar.from_dict(raw)
                else:
                    grammar = current.extend(
                        dimensions=tuple(
                            DimensionSpec(**item) for item in payload.get("dimensions", [])
                        ),
                        operators=tuple(
                            OperatorSpec(**item) for item in payload.get("operators", [])
                        ),
                        validity_rules=tuple(payload.get("validity_rules", [])),
                        metadata=payload.get("metadata"),
                    )
            else:
                grammar = current.extend(
                    dimensions=(DimensionSpec(**dict(payload["dimension"])),)
                    if kind == "new_dimension" and payload.get("dimension") else (),
                    operators=(OperatorSpec(**dict(payload["operator"])),)
                    if kind == "new_operator" and payload.get("operator") else (),
                    validity_rules=tuple(payload.get("validity_rules", [])),
                )
            replacements = {}
            evaluator_replacements = {}
            for committed in self.proposals.values():
                if committed.status == "committed" and committed.kind == "new_candidate_provider":
                    capability_id = committed.payload["provider_factory"]
                    provider_id = committed.payload["provider_id"]
                    try:
                        replacements[provider_id] = self.capabilities.build_provider(capability_id, grammar, committed.payload)
                    except Exception as exc:
                        self._emit("capability_activation_failed", proposal_id=proposal.proposal_id, error=str(exc))
                        return False
                if committed.status == "committed" and committed.kind == "new_evaluator":
                    try:
                        evaluator_replacements[committed.payload["evaluator_id"]] = self.capabilities.build_evaluator(
                            committed.payload["evaluator_factory"], grammar, committed.payload)
                    except Exception as exc:
                        self._emit("capability_activation_failed", proposal_id=proposal.proposal_id, error=str(exc))
                        return False
            self.grammar_registry.apply(grammar)
            self.providers.update(replacements)
            self.evaluators.update(evaluator_replacements)
            for region_id, provider_ids in self.region_providers.items():
                for provider_id in replacements.keys() & set(provider_ids):
                    key = self._provider_key(region_id, provider_id)
                    old = self.provider_cursors.get(key)
                    metadata = {"grammar_version": grammar.version}
                    if old:
                        metadata["prior_cursor"] = old.to_dict()
                        metadata["seen_urls"] = old.metadata.get("seen_urls", [])
                        pending = old.metadata.get("queries", [])[old.metadata.get("query_index", 0):]
                        initial = list(getattr(self.providers[provider_id], "initial_queries", ()))
                        if pending or initial:
                            metadata["queries"] = list(dict.fromkeys([*pending, *initial]))
                            metadata["query_index"] = 0
                    self.provider_cursors[key] = SearchCursor(provider_id, token=old.token if old else None, metadata=metadata)
                    stats = self.provider_stats.setdefault(key, ExpansionStats())
                    stats.exhausted = False
                    stats.paused = False
                    stats.truncated = False
                    stats.pause_reason = None
                    stats.consecutive_zero = 0
            self.domain_version += 1
            self.domain_history.append({
                "version": self.domain_version,
                "grammar": grammar.to_dict(),
                "regions": {key: value.to_dict() for key, value in self.regions.items()},
            })
            self._emit("grammar_updated", grammar_version=grammar.version, proposal_id=proposal.proposal_id)
            return True
        if kind == "new_candidate_provider":
            if self.grammar_registry is None:
                return False
            capability_id = str(payload.get("provider_factory") or "").strip()
            provider_id = str(payload.get("provider_id") or "").strip()
            region_id = str(payload.get("region_id") or proposal.region_id or self.ledger.goal.root_component)
            if not capability_id or not provider_id or region_id not in self.regions:
                return False
            if provider_id not in self.providers:
                try:
                    provider = self.capabilities.build_provider(
                        capability_id, self.grammar_registry.current, payload
                    )
                except Exception as exc:
                    self._emit(
                        "capability_activation_failed",
                        proposal_id=proposal.proposal_id,
                        capability_id=capability_id,
                        error=f"{type(exc).__name__}: {exc}",
                    )
                    return False
                self.register_provider(provider_id, provider)
            before = list(self.region_providers.get(region_id, []))
            self.attach_provider(region_id, provider_id)
            changed = before != self.region_providers.get(region_id, [])
            if changed:
                self.domain_version += 1
                self.domain_history.append({
                    "version": self.domain_version,
                    "grammar": self.grammar_registry.current.to_dict(),
                    "regions": {key: value.to_dict() for key, value in self.regions.items()},
                    "region_providers": {key: list(value) for key, value in self.region_providers.items()},
                })
            return True
        if kind == "new_evaluator":
            if self.grammar_registry is None:
                return False
            capability_id = str(payload.get("evaluator_factory") or "").strip()
            evaluator_id = str(payload.get("evaluator_id") or "").strip()
            if not capability_id or not evaluator_id:
                return False
            try:
                evaluator = self.capabilities.build_evaluator(
                    capability_id, self.grammar_registry.current, payload
                )
            except Exception as exc:
                self._emit(
                    "capability_activation_failed",
                    proposal_id=proposal.proposal_id,
                    capability_id=capability_id,
                    error=f"{type(exc).__name__}: {exc}",
                )
                return False
            self.evaluators[evaluator_id] = evaluator
            self.evaluator_routes[evaluator_id] = {
                "regions": list(payload.get("regions", [])), "kinds": list(payload.get("kinds", []))}
            self.domain_version += 1
            self.domain_history.append({
                "version": self.domain_version,
                "grammar": self.grammar_registry.current.to_dict(),
                "evaluator_id": evaluator_id,
            })
            return True
        if kind in {"new_domain", "split_domain"}:
            region_id = str(payload.get("component_id") or stable_id("region", proposal.title))
            parent_id = proposal.region_id or self.ledger.goal.root_component
            if parent_id not in self.ledger.components:
                return False
            if region_id not in self.ledger.components:
                self.ledger.add_component(
                    DomainComponent(
                        component_id=region_id,
                        label=str(payload.get("label") or proposal.title),
                        bounded=bool(payload.get("bounded", False)),
                        metadata={"discovered_by": proposal.source_agent, "proposal_id": proposal.proposal_id},
                    )
                )
                self.regions[region_id] = DomainRegion(
                    region_id=region_id,
                    label=str(payload.get("label") or proposal.title),
                    parent_id=parent_id,
                    obligations=list(payload.get("obligations", [])),
                    confidence=proposal.confidence,
                    semantic_vector=dict(payload.get("semantic_vector", {})),
                    unknown_boundary=0.0 if bool(payload.get("bounded", False)) else 1.0,
                )
                parent = self._region(parent_id)
                parent.add_neighbor(region_id)
                self.regions[region_id].add_neighbor(parent_id)
                for provider_id in self.region_providers.get(parent_id, []):
                    if provider_id in self.providers:
                        self.attach_provider(region_id, provider_id)
            raw_option = payload.get("option")
            if raw_option:
                option = raw_option if isinstance(raw_option, Option) else Option(**dict(raw_option))
                if self.ledger.add_option(option):
                    self.novelty[option.option_id] = 1.0
            self.domain_version += 1
            self.domain_history.append(
                {"version": self.domain_version, "regions": {key: value.to_dict() for key, value in self.regions.items()}}
            )
            return True
        if kind in {"new_obligation", "obligation_refinement"}:
            obligation = str(payload.get("obligation") or proposal.title).strip()
            if not obligation:
                return False
            if obligation not in self.ledger.goal.obligations:
                self.ledger.goal.obligations.append(obligation)
                self.ledger.obligation_evidence.setdefault(obligation, [])
                for region in self.regions.values():
                    if obligation not in region.obligations:
                        region.obligations.append(obligation)
                self.goal_version += 1
                self.goal_history.append({"version": self.goal_version, "goal": self.ledger.goal.to_dict()})
            return True
        if kind == "new_constraint":
            key = str(payload.get("key", proposal.title)).strip()
            if not key:
                return False
            value = payload.get("value", True)
            if self.ledger.goal.constraints.get(key) != value:
                self.ledger.goal.constraints[key] = value
                self.goal_version += 1
                self.goal_history.append({"version": self.goal_version, "goal": self.ledger.goal.to_dict()})
            return True
        if kind == "new_search_strategy":
            provider_id = str(payload.get("provider_id", "")).strip()
            region_id = str(payload.get("region_id") or proposal.region_id or self.ledger.goal.root_component).strip()
            if not provider_id or provider_id not in self.providers or region_id not in self.regions:
                return False
            before = list(self.region_providers.get(region_id, []))
            self.attach_provider(region_id, provider_id)
            if before == self.region_providers.get(region_id, []):
                return True
            self.domain_version += 1
            self.domain_history.append({
                "version": self.domain_version,
                "regions": {key: value.to_dict() for key, value in self.regions.items()},
                "region_providers": {key: list(value) for key, value in self.region_providers.items()},
            })
            return True
        if kind == "new_alias":
            region = self._region(proposal.region_id)
            before = list(region.aliases)
            region.add_alias(str(payload.get("alias") or proposal.title))
            if before == region.aliases:
                return True
            region.version += 1
            self.domain_version += 1
            self.domain_history.append(
                {"version": self.domain_version, "regions": {key: value.to_dict() for key, value in self.regions.items()}}
            )
            return True
        if kind == "new_bridge":
            left = str(payload.get("left") or proposal.region_id or "")
            right = str(payload.get("right") or "")
            if left not in self.regions or right not in self.regions:
                return False
            self.regions[left].add_neighbor(right)
            self.regions[right].add_neighbor(left)
            bridge_id = str(payload.get("option_id") or stable_id("bridge", left, right, proposal.proposal_id))
            if bridge_id not in self.ledger.options:
                self.ledger.add_option(Option(
                    option_id=bridge_id,
                    component_id=left,
                    title=f"verify bridge {left} -> {right}",
                    bridge_to=right,
                    kind="bridge",
                    evidence_refs=list(proposal.evidence_refs) + list(proposal.review_evidence_refs),
                    expected_gain=1.0,
                    uncertainty=0.8,
                ))
                self.novelty[bridge_id] = 1.0
            self.domain_version += 1
            self.domain_history.append(
                {"version": self.domain_version, "regions": {key: value.to_dict() for key, value in self.regions.items()}}
            )
            return True
        if kind in {"new_option", "boundary_expansion"}:
            raw_option = payload.get("option")
            if raw_option:
                option = raw_option if isinstance(raw_option, Option) else Option(**dict(raw_option))
                added = self.ledger.add_option(option)
                if added:
                    self.novelty[option.option_id] = 1.0
                return added or option.option_id in self.ledger.options
            region = self._region(proposal.region_id)
            changed = False
            if "unknown_boundary" in payload:
                value = min(1.0, max(0.0, float(payload["unknown_boundary"])))
                if value != region.unknown_boundary:
                    region.unknown_boundary = value
                    changed = True
            if "known_boundary" in payload:
                value = min(1.0, max(0.0, float(payload["known_boundary"])))
                if value != region.known_boundary:
                    region.known_boundary = value
                    changed = True
            if changed:
                region.version += 1
                self.domain_version += 1
                self.domain_history.append(
                    {"version": self.domain_version, "regions": {key: value.to_dict() for key, value in self.regions.items()}}
                )
            return changed
        return False

    def commit_ready(self) -> List[str]:
        committed: List[str] = []
        for proposal_id in list(self.proposals):
            if self.try_commit(proposal_id):
                committed.append(proposal_id)
        return committed

    def to_dict(self) -> Dict[str, Any]:
        return {
            "goal_version": self.goal_version,
            "domain_version": self.domain_version,
            "regions": {key: value.to_dict() for key, value in self.regions.items()},
            "agents": {key: value.to_dict() for key, value in self.agents.items()},
            "pheromone": dict(self.pheromone),
            "inhibition": dict(self.inhibition),
            "region_pheromone": dict(self.region_pheromone),
            "novelty": dict(self.novelty),
            "visit_density": dict(self.visit_density),
            "proposals": {key: value.to_dict() for key, value in self.proposals.items()},
            "events": list(self.events),
            "goal_history": list(self.goal_history),
            "domain_history": list(self.domain_history),
            "region_providers": {key: list(value) for key, value in self.region_providers.items()},
            "provider_cursors": {key: value.to_dict() for key, value in self.provider_cursors.items()},
            "provider_stats": {key: value.to_dict() for key, value in self.provider_stats.items()},
            "provider_rotation": dict(self.provider_rotation),
            "provider_weights": dict(self.provider_weights),
            "pending_host_search": self.pending_host_search,
            "expansion_history": list(self.expansion_history),
            "grammar": self.grammar_registry.to_dict() if self.grammar_registry else None,
            "capabilities": self.capabilities.ids(),
            "evaluator_ids": sorted(self.evaluators),
            "evaluator_routes": dict(self.evaluator_routes),
            "evaluator_calls": dict(self.evaluator_calls),
            "selection_count": self.selection_count,
            "policy": dict(self._policy),
            "budget": self.budget.to_dict(),
            "rng_state": self.rng.getstate(),
        }

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")

    @classmethod
    def load(
        cls,
        path: Path,
        ledger: SearchLedger,
        *,
        capabilities: Optional[CapabilityRegistry] = None,
    ) -> "SwarmCoordinator":
        """Restore coordinator state against an already restored ledger."""
        raw = json.loads(path.read_text(encoding="utf-8"))
        policy = dict(raw.get("policy", {}))
        raw_grammar = raw.get("grammar") or {}
        grammar_current = raw_grammar.get("current") if raw_grammar else None
        coordinator = cls(
            ledger,
            grammar=StrategyGrammar.from_dict(grammar_current) if grammar_current else None,
            capabilities=capabilities,
            min_support=int(policy.get("min_support", 2)),
            consensus_threshold=float(policy.get("consensus_threshold", 0.70)),
            pheromone_decay=float(policy.get("pheromone_decay", 0.92)),
            seed=int(policy.get("seed", 0)),
        )
        coordinator.goal_version = int(raw.get("goal_version", 1))
        coordinator.domain_version = int(raw.get("domain_version", 1))
        coordinator.regions = {
            key: DomainRegion(**value) for key, value in raw.get("regions", {}).items()
        }
        for value in raw.get("agents", {}).values():
            agent = AgentState(**value)
            if agent.current_region not in coordinator.regions:
                agent.current_region = ledger.goal.root_component
            coordinator.register_agent(agent)
        coordinator.pheromone = {str(key): float(value) for key, value in raw.get("pheromone", {}).items()}
        coordinator.inhibition = {str(key): float(value) for key, value in raw.get("inhibition", {}).items()}
        coordinator.region_pheromone = {
            str(key): float(value) for key, value in raw.get("region_pheromone", {}).items()
        }
        coordinator.novelty = {str(key): float(value) for key, value in raw.get("novelty", {}).items()}
        coordinator.visit_density = {
            str(key): int(value) for key, value in raw.get("visit_density", {}).items()
        }
        coordinator.proposals = {
            key: DiscoveryProposal(**value) for key, value in raw.get("proposals", {}).items()
        }
        coordinator.events = list(raw.get("events", []))
        coordinator.goal_history = list(raw.get("goal_history", []))
        coordinator.domain_history = list(raw.get("domain_history", []))
        coordinator.region_providers = {
            key: list(value) for key, value in raw.get("region_providers", {}).items()
        }
        coordinator.provider_cursors = {
            key: SearchCursor(**value) for key, value in raw.get("provider_cursors", {}).items()
        }
        coordinator.provider_stats = {
            key: ExpansionStats(**value) for key, value in raw.get("provider_stats", {}).items()
        }
        coordinator.provider_rotation = {
            str(key): int(value) for key, value in raw.get("provider_rotation", {}).items()
        }
        for provider_id, weight in raw.get("provider_weights", {}).items():
            coordinator.set_provider_weight(provider_id, weight)
        coordinator.pending_host_search = raw.get("pending_host_search")
        coordinator.expansion_history = list(raw.get("expansion_history", []))
        coordinator.evaluator_routes = dict(raw.get("evaluator_routes", {}))
        coordinator.evaluator_calls = dict(raw.get("evaluator_calls", {}))
        coordinator.selection_count = int(raw.get("selection_count", 0))
        if raw.get("budget"):
            coordinator.budget = BudgetMeter.from_dict(raw["budget"])
        if coordinator.grammar_registry and raw_grammar.get("history"):
            coordinator.grammar_registry.history = list(raw_grammar["history"])
        if raw.get("rng_state"):
            def as_tuple(value: Any) -> Any:
                return tuple(as_tuple(item) for item in value) if isinstance(value, list) else value
            coordinator.rng.setstate(as_tuple(raw["rng_state"]))
        return coordinator


BoundaryGenerator = Callable[[AgentState, DomainRegion, "SwarmCoordinator"], Sequence[Option]]
ProposalReviewer = Callable[
    [DiscoveryProposal, AgentState, GoalSpec], tuple[bool, float, str, Sequence[str]]
]


class SwarmSearchEngine:
    """Run several agents over a shared frontier and evolving map."""

    def __init__(
        self,
        ledger: SearchLedger,
        generators: Mapping[str, Callable[[DomainComponent, int, int], CandidateBatch]],
        executor: Callable[[Option, GoalSpec], Observation],
        coordinator: SwarmCoordinator,
        *,
        boundary_generator: Optional[BoundaryGenerator] = None,
        proposal_reviewer: Optional[ProposalReviewer] = None,
        verifier: Optional[EvidenceVerifier] = None,
        providers: Optional[Mapping[str, ExpansionProvider]] = None,
        provider_map: Optional[ProviderMap] = None,
        event_sink: Optional[EventSink] = None,
        max_expansions: int = 1000,
        zero_yield_patience: int = 3,
        error_retry_limit: int = 1,
        expansion_only: bool = False,
        max_rounds: int = 100,
        max_steps: int = 1000,
        max_reviews: int = 1000,
    ) -> None:
        if max_rounds <= 0 or max_steps <= 0:
            raise ValueError("max_rounds and max_steps must be positive")
        if max_expansions <= 0 or zero_yield_patience <= 0 or error_retry_limit < 0 or max_reviews <= 0:
            raise ValueError("expansion budget and patience must be positive")
        if not coordinator.agents:
            raise ValueError("SwarmSearchEngine requires at least one agent")
        self.ledger = ledger
        self.generators = dict(generators)
        self.executor = executor
        self.coordinator = coordinator
        self.boundary_generator = boundary_generator
        self.proposal_reviewer = proposal_reviewer
        self.verifier = verifier or EvidenceVerifier()
        self.event_sink = event_sink
        self.current_round = 0
        self.coordinator.event_sink = self._forward_event
        for provider_id, provider in (providers or {}).items():
            self.coordinator.register_provider(provider_id, provider)
        for region_id, provider_ids in (provider_map or {}).items():
            for provider_id in provider_ids:
                self.coordinator.attach_provider(region_id, provider_id)
        self.max_rounds = max_rounds
        self.max_steps = max_steps
        self.steps = 0
        self.max_expansions = max_expansions
        self.zero_yield_patience = zero_yield_patience
        self.error_retry_limit = error_retry_limit
        self.expansion_only = bool(expansion_only)
        self.expansions = 0
        self.max_reviews = max_reviews
        self.reviews = 0

    def _forward_event(self, event: Mapping[str, Any]) -> None:
        if self.event_sink is not None:
            self.event_sink({**event, "round": self.current_round, "step": self.steps})

    def _widen_component(self, component: DomainComponent) -> None:
        generator = self.generators.get(component.component_id)
        if generator is None or component.exhausted:
            return
        width = max(1, int(2.0 * (component.visits + 1) ** 0.5))
        try:
            batch = generator(component, component.generated_cursor, width)
        except Exception:
            # A generator failure does not prove the component is exhausted;
            # keep it open for a later retry.
            return
        component.generated_cursor += len(batch.options)
        component.exhausted = batch.exhausted
        for option in batch.options:
            if self.ledger.add_option(option):
                self.coordinator.novelty[option.option_id] = 1.0

    def _spawn_boundary_options(self, agent: AgentState) -> None:
        region = self.coordinator._region(agent.current_region)
        component = self.ledger.components[region.region_id]
        managed = bool(self.coordinator.region_providers)
        if managed:
            # Search expansion routes globally, including disconnected regions.
            regions = [r for r in self.coordinator.regions.values()
                       if self.coordinator._provider_candidates(r.region_id)]
            if not regions or self.expansions >= self.max_expansions:
                return
            region = min(regions, key=lambda r: sum(
                self.coordinator.provider_stats.get(
                    self.coordinator._provider_key(r.region_id, pid), ExpansionStats()
                ).attempts for pid in self.coordinator.region_providers.get(r.region_id, [])
            ))
        elif component.bounded and region.unknown_boundary <= 0.0:
            return
        expansion = self.coordinator.expand_region(agent.agent_id, region.region_id)
        if expansion is not None:
            self.expansions += 1
            provider_id, batch = expansion
            proposals_before = set(self.coordinator.proposals)
            novel = 0
            duplicates = 0
            route_cursor = self.coordinator.provider_cursors.get(
                self.coordinator._provider_key(region.region_id, provider_id)
            )
            for option in batch.options:
                if self.coordinator.grammar_registry:
                    option.grammar_version = self.coordinator.grammar_registry.current.version
                self.ledger.record_source_hit(
                    option,
                    provider_id=provider_id,
                    region_id=region.region_id,
                    agent_id=agent.agent_id,
                    cursor_snapshot=route_cursor.to_dict() if route_cursor else None,
                    query_id=route_cursor.query if route_cursor else None,
                    query_text=route_cursor.query if route_cursor else None,
                )
                try:
                    if self.ledger.add_option(option):
                        self.coordinator.novelty[option.option_id] = 1.0
                        novel += 1
                    else:
                        duplicates += 1
                except ValueError:
                    self.coordinator.submit_discovery(
                        agent.agent_id,
                        {
                            "kind": "new_domain",
                            "title": f"new component: {option.component_id}",
                            "region_id": region.region_id,
                            "payload": {"component_id": option.component_id, "label": option.component_id,
                                        "option": dict(option.__dict__)},
                            "confidence": 0.5,
                            "evidence_refs": list(option.evidence_refs),
                        },
                    )
            for discovery in batch.discoveries:
                self.coordinator.submit_discovery(agent.agent_id, discovery)
            self.coordinator._emit("candidates_ingested", provider_id=provider_id,
                                   region_id=region.region_id, agent_id=agent.agent_id,
                                   novel=novel, duplicates=duplicates + batch.duplicates,
                                   option_ids=[item.option_id for item in batch.options])
            self.coordinator.record_expansion_gain(
                region.region_id, provider_id, novel=novel, duplicates=duplicates + batch.duplicates,
                new_discoveries=len(set(self.coordinator.proposals) - proposals_before),
                zero_yield_patience=self.zero_yield_patience,
                progress=batch.progress,
            )
            stats = self.coordinator.provider_stats[self.coordinator._provider_key(region.region_id, provider_id)]
            if stats.errors > self.error_retry_limit and stats.last_error:
                stats.paused = True
                stats.pause_reason = "retry_limit"
            return
        options: Sequence[Option]
        if self.boundary_generator is None:
            options = [self.coordinator.spawn_boundary_probe(agent.agent_id, region.region_id)]
        else:
            try:
                options = self.boundary_generator(agent, region, self.coordinator)
            except Exception as exc:
                agent.remember(f"boundary_generator_error: {type(exc).__name__}")
                options = []
            for option in options:
                if self.ledger.add_option(option):
                    self.coordinator.novelty[option.option_id] = 1.0

    def _ingest_observation_options(self, agent: AgentState, observation: Observation) -> None:
        for new_option in observation.new_options:
            if new_option.parent_id is None and agent.current_node and new_option.option_id != agent.current_node:
                new_option.parent_id = agent.current_node
            try:
                if self.ledger.add_option(new_option):
                    self.coordinator.novelty[new_option.option_id] = 1.0
            except ValueError:
                # An adapter may discover an option in a component that was
                # not in the map yet.  Turn that fact into a versioned domain
                # proposal instead of losing the observation.
                self.coordinator.submit_discovery(
                    agent.agent_id,
                    {
                        "kind": "new_domain",
                        "title": f"new component: {new_option.component_id}",
                        "region_id": agent.current_region,
                        "payload": {
                            "component_id": new_option.component_id,
                            "label": new_option.component_id,
                            "option": {
                                "option_id": new_option.option_id,
                                "component_id": new_option.component_id,
                                "title": new_option.title,
                                "vector": dict(new_option.vector),
                                "parent_id": new_option.parent_id,
                                "actions": list(new_option.actions),
                                "expected_gain": new_option.expected_gain,
                                "uncertainty": new_option.uncertainty,
                                "cost": new_option.cost,
                                "risk": new_option.risk,
                                "evidence_refs": list(new_option.evidence_refs),
                                "bridge_to": new_option.bridge_to,
                                "kind": new_option.kind,
                            },
                        },
                        "confidence": observation.evidence_strength,
                        "evidence_refs": list(new_option.evidence_refs),
                    },
                )

    def _has_open_world_pending(self) -> bool:
        return any(not component.bounded for component in self.ledger.components.values())

    def _review_pending(self) -> None:
        if self.proposal_reviewer is None:
            return
        agents = list(self.coordinator.agents.values())
        for proposal in list(self.coordinator.proposals.values()):
            if proposal.status == "committed":
                continue
            reviewers = [
                agent
                for agent in agents
                if agent.agent_id != proposal.source_agent
                and agent.agent_id not in proposal.reviewed_agents
                and agent.agent_id not in proposal.challenging_agents
            ]
            for reviewer in reviewers:
                if self.reviews >= self.max_reviews or not self.coordinator.consume_review(1):
                    return
                try:
                    result = self.proposal_reviewer(proposal, reviewer, self.ledger.goal)
                except Exception as exc:
                    self.coordinator._emit(
                        "discovery_review_error",
                        proposal_id=proposal.proposal_id,
                        reviewer_id=reviewer.agent_id,
                        error=f"{type(exc).__name__}: {exc}",
                    )
                    continue
                if len(result) != 4:
                    self.coordinator._emit("discovery_review_skipped", proposal_id=proposal.proposal_id,
                                           reviewer_id=reviewer.agent_id, reason="review evidence_refs missing")
                    break
                approve, evidence_strength, note, evidence_refs = result
                self.coordinator.review_proposal(
                    proposal.proposal_id,
                    reviewer.agent_id,
                    approve=approve,
                    evidence_strength=evidence_strength,
                    note=note,
                    evidence_refs=evidence_refs,
                )
                self.reviews += 1
                if proposal.status == "committed":
                    break

    def run(self) -> SwarmReport:
        self.steps = 0
        self.expansions = 0
        self.reviews = 0
        self.coordinator.pending_host_search = None
        stop_reason = "budget_exhausted"
        rounds = 0
        self.coordinator._emit("run_started", mode="expansion_only" if self.expansion_only else "search_and_execute")
        for rounds in range(1, self.max_rounds + 1):
            self.current_round = rounds
            self.coordinator.sync_regions()
            self.coordinator.begin_provider_round()
            attempts_before = {
                key: stats.attempts
                for key, stats in self.coordinator.provider_stats.items()
            }
            for component in list(self.ledger.components.values()):
                self._widen_component(component)
            for agent in list(self.coordinator.agents.values()):
                if self.steps >= self.max_steps:
                    break
                try:
                    self._spawn_boundary_options(agent)
                except HostSearchPending:
                    stop_reason = "host_search_pending"
                    break
                if self.expansion_only:
                    agent.status = "idle"
                    continue
                frontier = [
                    option for option in self.ledger.options.values()
                    if self.ledger.status.get(option.option_id) == OptionStatus.FRONTIER.value
                ]
                option = self.coordinator.choose_move(agent.agent_id, frontier)
                if option is None:
                    agent.status = "idle"
                    continue
                self.ledger.status[option.option_id] = OptionStatus.SCHEDULED.value
                self.coordinator.move(agent.agent_id, option)
                try:
                    observation = self.coordinator.evaluate(option, self.ledger.goal, self.executor)
                    if not isinstance(observation, Observation):
                        raise TypeError("executor must return Observation")
                except Exception as exc:
                    observation = Observation(False, [], 0.0,
                                              f"executor_error: {type(exc).__name__}: {exc}")
                self._ingest_observation_options(agent, observation)
                self.ledger.record(
                    option,
                    observation,
                    self.verifier,
                    agent_id=agent.agent_id,
                    executor_id=getattr(self.executor, "executor_id", type(self.executor).__name__),
                )
                if self.event_sink is not None:
                    self._forward_event({"kind": "evidence_recorded", **self.ledger.events[-1]})
                self.coordinator.observe(agent.agent_id, observation)
                self.steps += 1
            if stop_reason == "host_search_pending":
                break
            self.coordinator.update_starvation_rounds(attempts_before)
            self._review_pending()
            self.coordinator.commit_ready()
            self.coordinator.evaporate_pheromone()
            if self.steps >= self.max_steps:
                stop_reason = "budget_exhausted"
                break
            frontier_open = any(
                self.ledger.status.get(option.option_id) == OptionStatus.FRONTIER.value
                for option in self.ledger.options.values()
            )
            proposals_open = any(
                proposal.status in {"proposed", "reviewing"}
                for proposal in self.coordinator.proposals.values()
            )
            if proposals_open and self.reviews >= self.max_reviews:
                stop_reason = "review_budget_exhausted"
                break
            if self.coordinator.region_providers and (self.expansion_only or not frontier_open):
                routes_open = any(self.coordinator._provider_candidates(rid)
                                  for rid in self.coordinator.region_providers)
                if not routes_open and not proposals_open:
                    disabled_routes = any(
                        self.coordinator.provider_weights.get(pid, 1.0) <= 0
                        or getattr(self.coordinator.providers.get(pid), "routing_blocked", False)
                        for ids in self.coordinator.region_providers.values() for pid in ids
                    )
                    stop_reason = ("request_budget_exhausted" if self.coordinator.budget.requests_remaining <= 0 else
                                   "expansion_routes_paused" if disabled_routes or any(
                        (s.paused or s.truncated) and not s.exhausted for s in self.coordinator.provider_stats.values()
                    ) else "expansion_routes_exhausted")
                    break
                if self.expansions >= self.max_expansions:
                    stop_reason = "expansion_budget_exhausted"
                    break
                if self.coordinator.budget.requests_remaining <= 0:
                    stop_reason = "request_budget_exhausted"
                    break
            generators_open = any(
                not component.exhausted and component.component_id in self.generators
                for component in self.ledger.components.values()
            )
            if (not self.expansion_only and not self._has_open_world_pending() and not frontier_open
                    and not proposals_open and not generators_open):
                if len(self.ledger.covered_obligations()) == len(self.ledger.goal.obligations):
                    stop_reason = "all_obligations_verified"
                else:
                    stop_reason = "frontier_exhausted"
                break
        committed = [
            proposal_id for proposal_id, proposal in self.coordinator.proposals.items()
            if proposal.status == "committed"
        ]
        pending = [
            proposal_id for proposal_id, proposal in self.coordinator.proposals.items()
            if proposal.status in {"proposed", "reviewing"}
        ]
        discovered_components = sorted({
            str(
                proposal.payload.get("component_id")
                or stable_id("region", proposal.title)
            )
            for proposal in self.coordinator.proposals.values()
            if proposal.status == "committed"
            and proposal.kind in {"new_domain", "split_domain"}
        })
        discovered_obligations = sorted({
            proposal.title
            for proposal in self.coordinator.proposals.values()
            if proposal.status == "committed"
            and proposal.kind in {"new_obligation", "obligation_refinement"}
        })
        report = SwarmReport(
            goal_id=self.ledger.goal.goal_id,
            stop_reason=stop_reason,
            rounds=rounds,
            steps=self.steps,
            goal_version=self.coordinator.goal_version,
            domain_version=self.coordinator.domain_version,
            agents={key: value.to_dict() for key, value in self.coordinator.agents.items()},
            proposals={key: value.to_dict() for key, value in self.coordinator.proposals.items()},
            committed_proposals=committed,
            pending_proposals=pending,
            discovered_components=discovered_components,
            discovered_obligations=discovered_obligations,
            pheromone_nodes=len(self.coordinator.pheromone),
            visited_nodes=len(self.coordinator.visit_density),
            expansion_stats=self.coordinator.expansion_report(),
            evidence_stats=self.ledger.evidence.stats(),
            fairness=self.coordinator.fairness_report(),
            relative_completeness=self.coordinator.relative_completeness_report(),
            budget=self.coordinator.budget.to_dict(),
        )
        self.coordinator._emit("run_stopped", stop_reason=stop_reason, budget=report.budget,
                               evidence_stats=report.evidence_stats)
        return report
