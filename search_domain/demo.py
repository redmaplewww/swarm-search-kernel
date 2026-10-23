"""Deterministic demo used for smoke tests and documentation."""

from __future__ import annotations

from pathlib import Path
from typing import Optional, Sequence

from .adapters import vectorize_goal
from .engine import SearchEngine
from .ledger import SearchLedger
from .models import CandidateBatch, DomainComponent, GoalSpec, Observation, Option, SearchReport


def demo_generator(component: DomainComponent, start: int, count: int) -> CandidateBatch:
    templates = {
        "research": [("survey primary evidence", "evidence_quality"), ("check counterexample", "risk"), ("replicate minimal experiment", "validation")],
        "implementation": [("build deterministic prototype", "implementation"), ("run adversarial test", "validation"), ("measure checkpoint recovery", "reliability")],
    }.get(component.component_id, [("sample frontier", "exploration")])
    options = []
    for index in range(start, start + count):
        title, feature = templates[index % len(templates)]
        options.append(Option(
            option_id=f"{component.component_id}-{index}",
            component_id=component.component_id,
            title=f"{title} #{index}",
            vector={feature: 1.0, "depth": float(index)},
            expected_gain=0.45 + 0.05 * (index % 3),
            uncertainty=0.8 if index < 3 else 0.4,
            cost=1.0 + 0.2 * (index % 2),
        ))
    return CandidateBatch(options, exhausted=component.bounded and start + count >= len(templates))


def demo_bridges(left: DomainComponent, right: DomainComponent, _goal: GoalSpec) -> Sequence[Option]:
    return [Option(
        option_id=f"bridge-{left.component_id}-{right.component_id}",
        component_id=left.component_id,
        title=f"transfer verified findings to {right.label}",
        vector={"bridge": 1.0},
        expected_gain=0.9,
        uncertainty=0.6,
        cost=1.5,
        bridge_to=right.component_id,
        kind="bridge",
    )]


def demo_executor(option: Option, _goal: GoalSpec) -> Observation:
    if option.kind == "bridge":
        return Observation(True, ["bridge verified"], 0.92, "cross-domain handoff established")
    if "primary evidence" in option.title:
        return Observation(True, ["evidence coverage"], 0.88, "independent source recorded")
    if "prototype" in option.title:
        return Observation(True, ["implementation"], 0.86, "prototype executed")
    if "adversarial" in option.title:
        return Observation(True, ["validation"], 0.82, "failure mode tested")
    return Observation(False, [], 0.25, "insufficient evidence")


def run_demo(checkpoint: Optional[Path] = None) -> SearchReport:
    goal = vectorize_goal(
        "construct a reliable long-horizon search agent",
        ["evidence coverage", "implementation", "validation"],
        {"open_world": True, "bridge_required": True},
        root_component="research",
    )
    ledger = SearchLedger(goal, [
        DomainComponent("research", "research domain"),
        DomainComponent("implementation", "implementation domain"),
    ])
    return SearchEngine(
        ledger,
        {"research": demo_generator, "implementation": demo_generator},
        demo_executor,
        bridge_generator=demo_bridges,
        max_steps=20,
        checkpoint=checkpoint,
    ).run()
