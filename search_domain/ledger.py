"""Persistent search state and graph connectivity."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Any, Iterable

from .evidence import EvidenceLedger
from .models import DomainComponent, GoalSpec, Observation, Option, OptionStatus
from .verifier import EvidenceVerifier


class SearchLedger:
    def __init__(self, goal: GoalSpec, components: Iterable[DomainComponent]):
        self.goal = goal
        self.components = {item.component_id: item for item in components}
        if goal.root_component not in self.components:
            raise ValueError(f"root component {goal.root_component!r} is missing")
        self.options: dict[str, Option] = {}
        self.status: dict[str, str] = {}
        self.signatures: dict[str, str] = {}
        self.observations: dict[str, Observation] = {}
        self.obligation_evidence: dict[str, list[str]] = {item: [] for item in goal.obligations}
        self.edges: dict[str, set[str]] = {key: set() for key in self.components}
        self.events: list[dict[str, Any]] = []
        self.evidence = EvidenceLedger()

    def add_component(self, component: DomainComponent) -> None:
        self.components.setdefault(component.component_id, component)
        self.edges.setdefault(component.component_id, set())

    def add_option(self, option: Option) -> bool:
        if option.component_id not in self.components:
            raise ValueError(f"unknown component {option.component_id!r}")
        if option.option_id in self.options:
            return False
        if option.signature in self.signatures:
            return False
        self.options[option.option_id] = option
        self.signatures[option.signature] = option.option_id
        self.status[option.option_id] = OptionStatus.FRONTIER.value
        for reference in option.evidence_refs:
            self.evidence.upsert_source(reference, title=option.title)
        return True

    def record_source_hit(
        self,
        option: Option,
        *,
        provider_id: str,
        region_id: str,
        agent_id: str | None = None,
        cursor_snapshot: dict[str, Any] | None = None,
        rank: int | None = None,
        query_id: str | None = None,
        query_text: str | None = None,
        relevance_features: dict[str, Any] | None = None,
        raw_response_ref: str | None = None,
    ) -> None:
        """Record every discovery route without changing frontier deduplication."""
        for reference in option.evidence_refs:
            self.evidence.record_hit(
                reference=reference,
                provider_id=provider_id,
                region_id=region_id,
                agent_id=agent_id,
                cursor_snapshot=cursor_snapshot,
                rank=rank,
                query_id=query_id,
                query_text=query_text,
                relevance_features=relevance_features,
                raw_response_ref=raw_response_ref,
                title=option.title,
            )

    def record(
        self,
        option: Option,
        observation: Observation,
        verifier: EvidenceVerifier,
        *,
        agent_id: str | None = None,
        executor_id: str = "default-executor",
        independent_group: str | None = None,
        observation_id: str | None = None,
    ) -> dict[str, Any]:
        result = verifier.verify(self.goal, observation)
        target = observation.connected_component or option.bridge_to
        bridge_verified = bool(
            option.kind == "bridge"
            and observation.success
            and observation.evidence_strength >= self.goal.evidence_threshold
            and target
            and target in self.components
        )
        self.observations[option.option_id] = observation
        self.status[option.option_id] = OptionStatus.VERIFIED.value if (result.passed or bridge_verified) else (
            OptionStatus.REJECTED.value if observation.success else OptionStatus.BLOCKED.value
        )
        component = self.components[option.component_id]
        component.visits += 1
        component.reward_sum += result.coverage * observation.evidence_strength
        for obligation in result.matched_obligations:
            refs = observation.obligation_evidence.get(obligation, [])
            evidence_id = option.option_id if not refs else f"{option.option_id}:{'|'.join(refs)}"
            if evidence_id not in self.obligation_evidence[obligation]:
                self.obligation_evidence[obligation].append(evidence_id)
        if bridge_verified:
            self.edges[option.component_id].add(target)
            self.edges[target].add(option.component_id)
        source_references = list(dict.fromkeys(option.evidence_refs + observation.evidence_refs))
        self.evidence.record_observation(
            observation_id=observation_id,
            option_id=option.option_id,
            source_references=source_references,
            agent_id=agent_id,
            executor_id=executor_id,
            status=self.status[option.option_id],
            facts=observation.facts,
            evidence_refs=observation.evidence_refs,
            evidence_strength=observation.evidence_strength,
            obligation_matches=result.matched_obligations,
            independent_group=observation.independent_group or independent_group,
            error=observation.notes if not observation.success else None,
            notes=observation.notes,
        )
        event = {
            "option_id": option.option_id,
            "component_id": option.component_id,
            "status": self.status[option.option_id],
            "matched_obligations": result.matched_obligations,
            "coverage": result.coverage,
            "evidence_strength": observation.evidence_strength,
            "rationale": result.rationale,
            "notes": observation.notes,
        }
        self.events.append(event)
        return event

    def covered_obligations(self) -> list[str]:
        return [key for key, value in self.obligation_evidence.items() if value]

    def reachable_components(self) -> set[str]:
        seen = {self.goal.root_component}
        stack = [self.goal.root_component]
        while stack:
            current = stack.pop()
            for target in self.edges.get(current, set()):
                if target not in seen:
                    seen.add(target)
                    stack.append(target)
        return seen

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "1.1",
            "goal": self.goal.to_dict(),
            "components": {key: asdict(value) for key, value in self.components.items()},
            "options": {key: asdict(value) for key, value in self.options.items()},
            "status": self.status,
            "signatures": self.signatures,
            "observations": {key: asdict(value) for key, value in self.observations.items()},
            "obligation_evidence": self.obligation_evidence,
            "edges": {key: sorted(value) for key, value in self.edges.items()},
            "events": self.events,
            "evidence": self.evidence.to_dict(),
        }

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "SearchLedger":
        raw = json.loads(path.read_text(encoding="utf-8"))
        goal = GoalSpec.from_dict(raw["goal"])
        ledger = cls(goal, [DomainComponent(**item) for item in raw["components"].values()])
        for item in raw["options"].values():
            option = Option(**item)
            ledger.options[option.option_id] = option
        ledger.status = dict(raw["status"])
        ledger.signatures = dict(raw["signatures"])
        ledger.observations = {}
        for key, value in raw["observations"].items():
            observation = dict(value)
            observation["new_options"] = [
                item if isinstance(item, Option) else Option(**item)
                for item in observation.get("new_options", [])
            ]
            ledger.observations[key] = Observation(**observation)
        ledger.obligation_evidence = {key: list(value) for key, value in raw["obligation_evidence"].items()}
        ledger.edges = {key: set(value) for key, value in raw["edges"].items()}
        ledger.events = list(raw["events"])
        ledger.evidence = EvidenceLedger.from_dict(raw.get("evidence", {}))
        return ledger
