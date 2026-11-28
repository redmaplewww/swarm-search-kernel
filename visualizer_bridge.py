"""Small SDK bridge for streaming SwarmSearchEngine telemetry to the visualizer.

The bridge is intentionally transport-light.  A running Codex process can call
``bridge.emit(event)`` from the engine's ``event_sink`` (or from a coordinator
event hook) and the local visualizer server will broadcast the normalized frame
over SSE.  The search engine remains the source of truth; the browser only
renders what it receives.
"""
from __future__ import annotations

import json
import hashlib
import threading
import urllib.request
from typing import Any, Callable, Mapping, Optional


def normalize_event(event: Mapping[str, Any], *, seq: int = 0) -> dict[str, Any]:
    """Map a kernel event to the UI's stable, additive event envelope."""
    kind = str(event.get("kind") or event.get("status") or "event")
    status = str(event.get("status") or ("waiting" if kind == "host_search_requested" else "frontier"))
    return {
        **dict(event),
        "seq": seq,
        "round": int(event.get("round", event.get("round_id", 0)) or 0),
        "step": int(event.get("step", seq) or 0),
        "kind": kind,
        "status": status,
        "agent_id": event.get("agent_id") or event.get("source_agent") or "swarm",
        "option_id": event.get("option_id") or event.get("node_id"),
        "component_id": event.get("component_id") or event.get("region_id"),
        "evidence_strength": float(event.get("evidence_strength") or 0),
        "coverage": float(event.get("coverage") or 0),
        "reason": event.get("reason") or event.get("rationale") or event.get("notes") or kind,
        "frontier": int(event.get("frontier") or 0),
        "bridges": int(event.get("bridges") or 0),
        "unknown_boundary": float(event.get("unknown_boundary") or 0),
        "agents": event.get("agents") or [],
        "nodes": event.get("nodes") or [],
        "regions": event.get("regions") or [],
        "search_boundary": event.get("search_boundary"),
        "edges": event.get("edges") or [],
        "bridge_links": event.get("bridge_links") or [],
        "pheromone_routes": event.get("pheromone_routes") or [],
        "pheromone": event.get("pheromone") or {},
        "proposals": event.get("proposals") or [],
    }


class VisualizerEventBridge:
    """POST normalized kernel events to a running local visualizer server."""

    def __init__(self, endpoint: str = "http://127.0.0.1:8765/api/ingest", *, on_error: Optional[Callable[[Exception], None]] = None) -> None:
        self.endpoint = endpoint
        self.on_error = on_error
        self._lock = threading.Lock()
        self._seq = 0

    def emit(self, event: Mapping[str, Any]) -> None:
        with self._lock:
            self._seq += 1
            payload = normalize_event(event, seq=self._seq)
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(self.endpoint, data=body, headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=1.5) as response:
                response.read()
        except Exception as exc:  # telemetry must never break the search run
            if self.on_error:
                self.on_error(exc)

    def emit_snapshot(self, event: Mapping[str, Any], *, coordinator: Any = None, ledger: Any = None) -> None:
        """Attach a serializable coordinator/ledger snapshot, then emit it.

        This helper keeps the browser independent from kernel classes.  It is
        safe to call after each engine step; missing objects simply leave the
        event as a normal telemetry envelope.
        """
        payload = dict(event)
        if coordinator is not None and ledger is not None:
            from search_domain.telemetry import snapshot
            for key, value in snapshot(coordinator, ledger).items():
                payload.setdefault(key, value)
        elif coordinator is not None:
            regions = list(getattr(coordinator, "regions", {}).values())
            def pos(key: str, index: int) -> dict[str, float]:
                digest = hashlib.sha1(str(key).encode("utf-8")).digest()
                return {"x": .12 + (digest[0] / 255) * .76, "y": .14 + (digest[1] / 255) * .72}
            payload.setdefault("nodes", [{"id": r.region_id, **pos(r.region_id, i), "kind": "frontier", "status": "unverified"} for i, r in enumerate(regions)])
            payload.setdefault("agents", [{**a.to_dict(), "position": pos(a.current_node or a.current_region or a.agent_id, i), "local_memory_count": len(a.local_memory), "visits": len(a.path_history)} for i, a in enumerate(getattr(coordinator, "agents", {}).values())])
            payload.setdefault("pheromone", dict(getattr(coordinator, "pheromone", {})))
        if ledger is not None:
            payload.setdefault("edges", [{"from": source, "to": target, "kind": "bridge"} for source, targets in getattr(ledger, "edges", {}).items() for target in targets])
            payload.setdefault("frontier", sum(status == "frontier" for status in getattr(ledger, "status", {}).values()))
        self.emit(payload)

    __call__ = emit
