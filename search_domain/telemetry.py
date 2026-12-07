"""Persistent, truthful snapshots shared by replay and campaign reports."""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from .epistemic import review_access_state


def snapshot(coordinator: Any, ledger: Any, *, sources: Mapping[str, Any] | None = None,
             reviews: Mapping[str, Any] | None = None) -> dict[str, Any]:
    sources, reviews = sources or {}, reviews or {}
    components = list(ledger.components.values())
    regions, centers = [], {}
    for index, component in enumerate(components):
        cx = .5 if len(components) == 1 else .15 + .7 * index / max(1, len(components) - 1)
        cy = .45
        centers[component.component_id] = (cx, cy)
        region = coordinator.regions[component.component_id]
        regions.append({"id": component.component_id, "label": component.label,
                        "center": {"x": cx, "y": cy}, "label_position": {"x": max(.02, cx - .12), "y": .08},
                        "unknown_boundary": region.unknown_boundary,
                        "vector": {"evidence": region.confidence, "novelty": region.unknown_boundary}})
    nodes, counts = [], {}
    for option in ledger.options.values():
        index = counts.get(option.component_id, 0)
        counts[option.component_id] = index + 1
        cx, cy = centers.get(option.component_id, (.5, .45))
        angle = index * 2.399963
        radius = .05 + .28 * ((index % 31) / 30) ** .5
        source = next((uri for uri in option.evidence_refs if uri in reviews), option.evidence_refs[0] if option.evidence_refs else "")
        record, review = sources.get(source, {}), reviews.get(source, {})
        status = ledger.status.get(option.option_id, "frontier")
        nodes.append({"id": option.option_id, "region_id": option.component_id,
                      "x": max(.04, min(.96, cx + radius * math.cos(angle))),
                      "y": max(.14, min(.9, cy + radius * math.sin(angle))),
                      "title": option.title, "kind": status, "status": status, "source": source,
                      "source_aliases": list(option.evidence_refs),
                      "grammar_version": option.grammar_version, "evaluator_id": option.evaluator_id,
                      "content": review.get("rationale") or record.get("snippet", "待阅读原文"),
                      "query": record.get("query", ""), "action": " / ".join(option.actions),
                      "access_state": review_access_state(review) or "pending",
                      "review_decision": review.get("decision", "pending"),
                      "claims": review.get("claims", []), "work_id": review.get("work_id"),
                      "evidence_strength": ledger.observations[option.option_id].evidence_strength
                      if option.option_id in ledger.observations else 0})
    positions = {node["id"]: {"x": node["x"], "y": node["y"]} for node in nodes}
    agents = []
    routes = []
    for agent in coordinator.agents.values():
        cx, cy = centers.get(agent.current_region, (.5, .45))
        agents.append({**agent.to_dict(), "position": positions.get(agent.current_node, {"x": cx, "y": cy}),
                       "local_memory_count": len(agent.local_memory), "visits": len(agent.path_history)})
        path = [item for item in agent.path_history if item in positions]
        if len(path) > 1:
            routes.append({"nodes": path[-12:], "strength": sum(coordinator.pheromone.get(item, 0) for item in path[-12:])})
    evidence_stats = ledger.evidence.stats()
    covered = len(ledger.covered_obligations())
    return {
        "goal": ledger.goal.statement, "agents": agents, "nodes": nodes, "regions": regions,
        "edges": [{"from": left, "to": right, "kind": "bridge"}
                  for left, targets in ledger.edges.items() for right in targets],
        "bridge_links": [{"from": left, "to": right, "status": "committed"}
                         for left, targets in ledger.edges.items() for right in targets],
        "pheromone": dict(coordinator.pheromone), "pheromone_routes": routes,
        "proposals": [proposal.to_dict() for proposal in coordinator.proposals.values()],
        "frontier": sum(value == "frontier" for value in ledger.status.values()),
        "bridges": sum(len(targets) for targets in ledger.edges.values()),
        "unknown_boundary": sum(region.unknown_boundary for region in coordinator.regions.values()) / max(1, len(regions)),
        "coverage": covered / max(1, len(ledger.goal.obligations)),
        "coverage_label": "义务覆盖（非全网召回率）", "evidence_stats": evidence_stats,
        "budget": coordinator.budget.to_dict(), "providers": coordinator.fairness_report()["routes"],
        "pending_host_search": coordinator.pending_host_search,
        "vector_axes": {"x": "稳定布局 X", "y": "稳定布局 Y"},
        "layout_note": "坐标为可回放布局，非语义向量；线和信息素来自真实状态。",
        "source_mode": "real", "tokens": None,
    }


class TraceRecorder:
    def __init__(self, directory: str | Path, *, sources=None, reviews=None) -> None:
        self.directory = Path(directory)
        self.path = self.directory / "events.jsonl"
        self.seq = sum(1 for line in self.path.read_text(encoding="utf-8").splitlines() if line.strip()) if self.path.exists() else 0
        self.sources, self.reviews = sources or {}, reviews or {}
        self.session = None

    def bind(self, session: Any) -> None:
        self.session = session

    def __call__(self, event: Mapping[str, Any]) -> None:
        if self.session is None:
            raise RuntimeError("bind the trace recorder before running")
        if event.get("kind") == "candidates_ingested":
            from .campaign import catalog
            self.sources = catalog(self.directory)
        self.seq += 1
        frame = {**snapshot(self.session.coordinator, self.session.ledger, sources=self.sources, reviews=self.reviews),
                 **event, "seq": self.seq, "run_id": self.directory.name,
                 "timestamp": datetime.now(timezone.utc).isoformat()}
        self.directory.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(frame, ensure_ascii=False) + "\n")

    def export(self) -> dict[str, Any]:
        frames = [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines() if line.strip()] if self.path.exists() else []
        bundle = {"schema_version": "2", "run_id": self.directory.name, "source_mode": "real", "frames": frames}
        (self.directory / "trace.json").write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")
        return bundle
