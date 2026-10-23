"""Anytime search loop with progressive widening and bridge handling."""

from __future__ import annotations

from pathlib import Path
from typing import Mapping, Optional

from .interfaces import BridgeGenerator, CandidateGenerator, EventSink, Executor
from .ledger import SearchLedger
from .models import CandidateBatch, DomainComponent, SearchConfig, SearchReport
from .scheduler import ProgressiveScheduler
from .verifier import EvidenceVerifier


class SearchEngine:
    def __init__(
        self,
        ledger: SearchLedger,
        generators: Mapping[str, CandidateGenerator],
        executor: Executor,
        bridge_generator: Optional[BridgeGenerator] = None,
        verifier: Optional[EvidenceVerifier] = None,
        scheduler: Optional[ProgressiveScheduler] = None,
        max_steps: int = 100,
        widening_constant: float = 2.0,
        widening_alpha: float = 0.5,
        checkpoint: Optional[Path] = None,
        config: Optional[SearchConfig] = None,
        event_sink: Optional[EventSink] = None,
    ):
        if config is not None:
            max_steps = config.max_steps
            widening_constant = config.widening_constant
            widening_alpha = config.widening_alpha
            checkpoint = Path(config.checkpoint) if config.checkpoint else checkpoint
            exploration = config.exploration
        else:
            exploration = 0.85
        runtime_config = SearchConfig(
            max_steps=max_steps,
            widening_constant=widening_constant,
            widening_alpha=widening_alpha,
            exploration=exploration,
            checkpoint=str(checkpoint) if checkpoint else None,
        )
        self.ledger = ledger
        self.generators = dict(generators)
        self.executor = executor
        self.bridge_generator = bridge_generator
        self.verifier = verifier or EvidenceVerifier()
        self.scheduler = scheduler or ProgressiveScheduler(runtime_config.exploration)
        self.config = runtime_config
        self.max_steps = runtime_config.max_steps
        self.widening_constant = runtime_config.widening_constant
        self.widening_alpha = runtime_config.widening_alpha
        self.checkpoint = Path(runtime_config.checkpoint) if runtime_config.checkpoint else None
        self.event_sink = event_sink
        self._bridge_pairs: set[tuple[str, str]] = set()

    def _widen(self) -> int:
        added = 0
        for component in list(self.ledger.components.values()):
            generator = self.generators.get(component.component_id)
            if generator is None or component.exhausted:
                continue
            width = max(1, int(self.widening_constant * (component.visits + 1) ** self.widening_alpha))
            batch: CandidateBatch = generator(component, component.generated_cursor, width)
            component.generated_cursor += len(batch.options)
            component.exhausted = batch.exhausted
            for option in batch.options:
                if self.ledger.add_option(option):
                    added += 1
        return added

    def _generate_bridges(self) -> int:
        if self.bridge_generator is None:
            return 0
        added = 0
        components = list(self.ledger.components.values())
        for index, left in enumerate(components):
            for right in components[index + 1 :]:
                pair = tuple(sorted((left.component_id, right.component_id)))
                if pair in self._bridge_pairs:
                    continue
                self._bridge_pairs.add(pair)
                for option in self.bridge_generator(left, right, self.ledger.goal):
                    if self.ledger.add_option(option):
                        added += 1
        return added

    def _stop_reason(self, step: int) -> Optional[str]:
        obligations_done = len(self.ledger.covered_obligations()) == len(self.ledger.goal.obligations)
        bridge_done = (not self.ledger.goal.constraints.get("bridge_required", False)
                       or len(self.ledger.reachable_components()) == len(self.ledger.components))
        if obligations_done and bridge_done:
            return "all_obligations_verified"
        if step >= self.max_steps:
            return "budget_exhausted"
        frontier = [item for item in self.ledger.options.values() if self.ledger.status.get(item.option_id) == "frontier"]
        open_components = [item for item in self.ledger.components.values() if not item.exhausted]
        if not frontier and not open_components:
            return "frontier_exhausted"
        return None

    def run(self) -> SearchReport:
        reason: Optional[str] = None
        for step in range(1, self.max_steps + 1):
            self._widen()
            self._generate_bridges()
            option = self.scheduler.choose(self.ledger)
            if option is None and self._generate_bridges():
                option = self.scheduler.choose(self.ledger)
            if option is None:
                reason = self._stop_reason(step)
                if reason:
                    break
                continue
            self.ledger.status[option.option_id] = "scheduled"
            observation = self.executor(option, self.ledger.goal)
            for new_option in observation.new_options:
                self.ledger.add_option(new_option)
            self.ledger.record(option, observation, self.verifier)
            if self.event_sink is not None:
                self.event_sink(self.ledger.events[-1])
            if self.checkpoint:
                self.ledger.save(self.checkpoint)
            reason = self._stop_reason(step)
            if reason:
                break
        reason = reason or "budget_exhausted"
        reachable = self.ledger.reachable_components()
        report = SearchReport(
            goal_id=self.ledger.goal.goal_id,
            goal_vector=self.ledger.goal.vector(),
            stop_reason=reason,
            steps=len(self.ledger.events),
            obligations=self.ledger.obligation_evidence,
            coverage=len(self.ledger.covered_obligations()) / max(1, len(self.ledger.goal.obligations)),
            reachable_components=sorted(reachable),
            unconnected_components=sorted(set(self.ledger.components) - reachable),
            frontier_remaining=sum(value == "frontier" for value in self.ledger.status.values()),
            verified_options=sum(value == "verified" for value in self.ledger.status.values()),
            blocked_options=sum(value == "blocked" for value in self.ledger.status.values()),
        )
        if self.checkpoint:
            self.ledger.save(self.checkpoint)
        return report
