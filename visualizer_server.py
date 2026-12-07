"""Local static server and SSE event bridge for Swarm Observatory.

Run from the repository root:

    python visualizer_server.py

Then open http://127.0.0.1:8765/visualizer/.  The demo generator is only a
replay source for the UI.  Real Codex work can POST event envelopes to
``/api/ingest`` or use ``VisualizerEventBridge`` as an event_sink.
"""
from __future__ import annotations

from collections import OrderedDict
import json
import gzip
import math
import random
import re
import uuid
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from queue import Empty, Queue
from typing import Any
from urllib.parse import urlparse, parse_qs

from visualizer_bridge import normalize_event

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "visualizer"
ARTIFACTS = ROOT / "artifacts"
CAMPAIGN_LOCK = threading.Lock()
REPLAY_LOCK = threading.Lock()
REPLAY_CACHE: OrderedDict[str, dict[str, Any]] = OrderedDict()
MAX_REPLAY_CACHE = 6


def _sample_sqlite_frames(directory: Path, max_frames: int = 240) -> dict[str, Any] | None:
    db_path = directory / "workflow.sqlite3"
    if not db_path.is_file():
        return None
    from search_domain.actions import ActionStore
    keep_kinds = {
        "traversal_wave_advanced",
        "traversal_outward_discovered",
        "boundary_probes_queued",
        "content_reviewed",
        "action_completed",
        "capability_effect_checked",
        "evaluator_effect_checked",
    }
    first_seen: set[str] = set()
    last_by_kind: dict[str, dict[str, Any]] = {}
    kept: list[dict[str, Any]] = []
    total = 0
    last_frame = None
    store = ActionStore(directory)
    try:
        for frame in store.iter_frames():
            total += 1
            last_frame = frame
            kind = frame.get("kind", "")
            if total == 1 or kind in keep_kinds:
                kept.append(frame)
            elif kind in {"host_search_requested", "host_action_requested", "candidates_ingested", "ai_search_decided"} and kind not in first_seen:
                first_seen.add(kind)
                kept.append(frame)
            if kind in {"ai_search_decided", "action_selected"}:
                if kind == "action_selected" and frame.get("routing_decision", {}).get("alternatives"):
                    last_by_kind["action_selected_alt"] = frame
                last_by_kind[kind] = frame
    finally:
        store.close()
    if not kept and last_frame is None:
        return None
    seen_seqs = {f.get("seq") for f in kept}
    for extra in list(last_by_kind.values()) + ([last_frame] if last_frame else []):
        if extra and extra.get("seq") not in seen_seqs:
            kept.append(extra)
            seen_seqs.add(extra.get("seq"))
    kept.sort(key=lambda f: f.get("seq", 0))
    if len(kept) > max_frames:
        stride = max(1, (len(kept) - 2) // (max_frames - 2))
        trimmed = [kept[0]] + kept[1:-1:stride] + [kept[-1]]
        kept = trimmed
    summary_path = directory / "summary.json"
    run_id = json.loads(summary_path.read_text(encoding="utf-8")).get("run_id", directory.name) if summary_path.is_file() else directory.name
    return {"run_id": run_id, "total_events": total, "sampled_replay": True, "frames": kept}


def replay_trace(directory):
    path = directory / "trace.json"
    cache_key = str(path.resolve())
    signature = (cache_key, path.stat().st_mtime_ns, path.stat().st_size)
    with REPLAY_LOCK:
        cached = REPLAY_CACHE.get(cache_key)
        if cached and cached.get("signature") == signature:
            REPLAY_CACHE.move_to_end(cache_key)
            return cached["trace"]
    compact_gz = directory / ".replay_compact.json.gz"
    if compact_gz.is_file() and compact_gz.stat().st_mtime_ns >= path.stat().st_mtime_ns:
        result = json.loads(gzip.decompress(compact_gz.read_bytes()).decode("utf-8"))
        with REPLAY_LOCK:
            REPLAY_CACHE[cache_key] = {"signature": signature, "trace": result}
            REPLAY_CACHE.move_to_end(cache_key)
        return result
    if path.stat().st_size > 50_000_000:
        trace = _sample_sqlite_frames(directory) or json.loads(path.read_text(encoding="utf-8"))
    else:
        trace = json.loads(path.read_text(encoding="utf-8"))
    fields = ("nodes", "edges", "agents", "regions", "workflow", "traversal",
              "pheromone", "pheromone_routes", "providers", "bridge_links")
    sections = {field: [] for field in fields}
    indices = {field: {} for field in fields}
    frames = []
    for frame in trace.get("frames", []):
        compact = {key: value for key, value in frame.items() if key not in sections}
        references = {}
        for field in fields:
            if field not in frame:
                continue
            value = frame[field]
            identity = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            index = indices[field].get(identity)
            if index is None:
                index = len(sections[field])
                indices[field][identity] = index
                sections[field].append(value)
            references[field] = index
        frames.append({**compact, "_refs": references})
    result = {**trace, "frames": frames, "encoding": "shared-sections-v1", "sections": sections}
    if path.stat().st_size > 50_000_000:
        try:
            compact_gz.write_bytes(gzip.compress(json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), compresslevel=3))
        except OSError:
            pass
    with REPLAY_LOCK:
        REPLAY_CACHE[cache_key] = {"signature": signature, "trace": result}
        REPLAY_CACHE.move_to_end(cache_key)
        while len(REPLAY_CACHE) > MAX_REPLAY_CACHE:
            REPLAY_CACHE.popitem(last=False)
    return result


def campaign_directory(run_id: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,120}", run_id):
        raise ValueError("invalid campaign ID")
    path = (ARTIFACTS / run_id).resolve()
    if ARTIFACTS.resolve() not in path.parents or not (path / "campaign.json").is_file():
        raise ValueError("campaign not found")
    return path


def campaign_index() -> list:
    rows = []
    for path in ARTIFACTS.glob("*/summary.json"):
        if not (path.parent / "campaign.json").exists():
            continue
        value = json.loads(path.read_text(encoding="utf-8"))
        rows.append({**{key: value.get(key) for key in ("run_id", "goal", "source_mode", "stop_reason", "requests_used", "source_urls")},
                     "updated_at": path.stat().st_mtime})
    return sorted(rows, key=lambda row: row["updated_at"], reverse=True)


class Hub:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.frames: list[dict[str, Any]] = []
        self.clients: list[Queue[dict[str, Any]]] = []
        self.run_id = "RUN-DEMO-07"
        self.running = False

    def reset(self, run_id: str) -> None:
        with self.lock:
            self.frames = []
            self.run_id = run_id
            self.running = True

    def publish(self, frame: dict[str, Any]) -> None:
        with self.lock:
            frame.setdefault("run_id", self.run_id)
            self.frames.append(frame)
            for q in list(self.clients):
                q.put(frame)

    def subscribe(self) -> Queue[dict[str, Any]]:
        q: Queue[dict[str, Any]] = Queue()
        with self.lock:
            self.clients.append(q)
        return q

    def unsubscribe(self, q: Queue[dict[str, Any]]) -> None:
        with self.lock:
            if q in self.clients:
                self.clients.remove(q)


HUB = Hub()


def demo_frames(config: dict[str, Any]):
    rng = random.Random(17)
    agent_count = max(2, min(18, int(config.get("agents", 6))))
    rounds = max(2, min(24, int(config.get("rounds", 12))))
    roles = ["scout", "bridge", "auditor", "forager"]
    agents = []
    for i in range(agent_count):
        agents.append({"agent_id": f"{roles[i % 4]}-{i+1:02d}", "role": roles[i % 4], "position": {"x": .14 + rng.random()*.13, "y": .74 + rng.random()*.13}, "energy": .98, "status": "idle", "visits": 0, "discoveries": 0, "local_memory_count": 0, "path": []})
    regions = [
        {"id":"research","label":"Research / 研究域","center":{"x":.20,"y":.25},"label_position":{"x":.10,"y":.12},"polygon":[{"x":.06,"y":.10},{"x":.33,"y":.07},{"x":.40,"y":.28},{"x":.29,"y":.42},{"x":.08,"y":.37}],"vector":{"evidence":.34,"novelty":.90},"unknown_boundary":.78},
        {"id":"evidence","label":"Evidence / 证据域","center":{"x":.53,"y":.23},"label_position":{"x":.46,"y":.10},"polygon":[{"x":.39,"y":.08},{"x":.66,"y":.07},{"x":.75,"y":.26},{"x":.63,"y":.40},{"x":.43,"y":.36}],"vector":{"evidence":.88,"novelty":.58},"unknown_boundary":.48},
        {"id":"validation","label":"Validation / 验证域","center":{"x":.81,"y":.27},"label_position":{"x":.72,"y":.12},"polygon":[{"x":.73,"y":.10},{"x":.95,"y":.13},{"x":.95,"y":.40},{"x":.77,"y":.45},{"x":.68,"y":.28}],"vector":{"evidence":.96,"novelty":.30},"unknown_boundary":.32},
        {"id":"implementation","label":"Implementation / 实现域","center":{"x":.68,"y":.70},"label_position":{"x":.60,"y":.58},"polygon":[{"x":.51,"y":.49},{"x":.77,"y":.45},{"x":.93,"y":.61},{"x":.86,"y":.89},{"x":.59,"y":.91},{"x":.45,"y":.70}],"vector":{"evidence":.72,"novelty":.46},"unknown_boundary":.28},
        {"id":"frontier","label":"Frontier / 未知边界","center":{"x":.24,"y":.69},"label_position":{"x":.10,"y":.56},"polygon":[{"x":.08,"y":.49},{"x":.40,"y":.44},{"x":.54,"y":.65},{"x":.43,"y":.88},{"x":.12,"y":.86}],"vector":{"evidence":.22,"novelty":.98},"unknown_boundary":.92},
    ]
    nodes = []
    for i in range(30):
        region = regions[i % len(regions)]
        cx, cy = region["center"]["x"], region["center"]["y"]
        angle = i * 2.399 + .4
        radius = .025 + (i % 4) * .020 + rng.random()*.012
        nodes.append({"id": f"node-{i:02d}", "region_id": region["id"], "x": max(.05, min(.95, cx + math.cos(angle)*radius)), "y": max(.08, min(.92, cy + math.sin(angle)*radius)), "kind": "frontier" if i % 3 else "verified", "title": f"{region['label'].split(' / ')[0]} candidate {i+1:02d}", "action": "scan unknown boundary" if i % 3 else "verify evidence chain", "content": "读取候选来源，提取可验证事实，并把结果写回共享记忆。" if i % 3 else "复核来源独立性与义务覆盖，决定是否沉淀为 verified 节点。", "source": f"provider://{region['id']}/page-{i+1:02d}", "status": "frontier" if i % 3 else "verified", "evidence_strength": .42 if i % 3 else .78})
    pheromone: dict[str, float] = {}
    edges: list[dict[str, Any]] = []
    proposals: list[dict[str, Any]] = []
    seq = 0
    for round_id in range(1, rounds + 1):
        for agent in agents:
            seq += 1
            target = nodes[(seq * 3 + round_id) % len(nodes)]
            # Pull entities toward meaningful regions while retaining an exploratory wobble.
            old = agent["position"]
            toward = .20 + rng.random()*.12
            agent["position"] = {"x": max(.04, min(.96, old["x"] + (target["x"]-old["x"])*toward + (rng.random()-.5)*.055)), "y": max(.06, min(.94, old["y"] + (target["y"]-old["y"])*toward + (rng.random()-.5)*.055))}
            agent["status"] = "moving" if seq % 5 else "reviewing"
            agent["energy"] = max(.24, agent["energy"] - (.012 + rng.random()*.018))
            agent["visits"] += 1; agent["local_memory_count"] += 1
            if seq % 4 == 0: agent["discoveries"] += 1
            agent["path"] = (agent.get("path") or [])[-8:] + [target["id"]]
            pheromone[target["id"]] = round(pheromone.get(target["id"], 0) * float(config.get("pheromone_decay", .92)) + .35 + rng.random()*.55, 3)
            for node in nodes:
                if node["id"] != target["id"] and node["id"] in pheromone:
                    pheromone[node["id"]] = round(pheromone[node["id"]] * float(config.get("pheromone_decay", .92)), 3)
            status = "verified" if seq % 7 in (0, 1) else ("rejected" if seq % 13 == 0 else "frontier")
            kind = "bridge" if round_id in (4, 8) and agent["role"] == "bridge" and seq % 3 == 0 else ("proposal" if seq % 11 == 0 else "search")
            target["status"] = status; target["last_agent"] = agent["agent_id"]; target["visits"] = target.get("visits", 0) + 1; target["evidence_strength"] = round(.52 + rng.random()*.42, 2)
            reason = {"verified": "证据阈值达标，路径写入共享记忆", "rejected": "独立性不足，路径保留为负证据", "frontier": "沿未知边界扩展搜索"}[status]
            if kind == "bridge":
                from_id, to_id = f"node-{(seq*2)%len(nodes):02d}", target["id"]
                edges.append({"from": from_id, "to": to_id, "kind": "bridge"})
                proposals.append({"id": f"bridge-{seq}", "status": "committed", "title": "跨域桥接已建立"})
                reason = "桥接证据通过复核，跨域连边已提交"
            elif kind == "proposal":
                proposals.append({"id": f"proposal-{seq}", "status": "reviewing", "title": "新前沿候选等待独立复核"})
                reason = "新前沿进入提案队列，等待独立复核"
            bridge_links = [
                {"from":"research","to":"evidence","status":"committed" if round_id >= 4 else "reviewing"},
                {"from":"evidence","to":"validation","status":"committed" if round_id >= 8 else "reviewing"},
                {"from":"evidence","to":"implementation","status":"committed" if round_id >= 10 else "reviewing"},
            ]
            route_nodes = [n["id"] for n in nodes if n["region_id"] == target["region_id"]][-4:]
            yield {"seq": seq, "round": round_id, "step": seq, "kind": kind, "status": status, "agent_id": agent["agent_id"], "active_position": dict(agent["position"]), "evidence_strength": round(.52 + rng.random()*.42, 2), "coverage": min(.98, .10 + seq/(rounds*agent_count)*.86), "reason": reason, "frontier": max(4, 31 - seq//3), "bridges": len([e for e in edges if e["kind"] == "bridge"]), "unknown_boundary": max(.08, .88 - seq/(rounds*agent_count)*.71), "agents": [dict(a) for a in agents], "nodes": list(nodes), "edges": list(edges), "regions": list(regions), "search_boundary":{"label":"ACTIVE SEARCH BOUNDARY / 0–1 VECTOR SPACE","polygon":[{"x":.035,"y":.045},{"x":.965,"y":.045},{"x":.965,"y":.955},{"x":.035,"y":.955}]}, "bridge_links": bridge_links, "pheromone_routes": [{"nodes": route_nodes, "strength": max(1, len(route_nodes))}] if len(route_nodes) > 1 else [], "vector_axes":{"x":"证据强度","y":"新颖度"}, "pheromone": dict(pheromone), "proposals": list(proposals), "goal": config.get("goal", "")}


def stream_demo(config: dict[str, Any]) -> None:
    HUB.reset(f"DEMO-{int(time.time()) % 10000:04d}")
    for frame in demo_frames(config):
        frame["source_mode"] = "demo"
        HUB.publish(frame)
        time.sleep(.12)
    with HUB.lock:
        HUB.running = False


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, fmt: str, *args: Any) -> None: return

    def handle(self) -> None:
        try:
            super().handle()
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            pass

    def send_json(self, payload: Any, status: int = 200, *, compress=False) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode()
        compressed = compress and "gzip" in self.headers.get("Accept-Encoding", "")
        if compressed:
            body = gzip.compress(body, compresslevel=3)
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", "*")
            if compressed:
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Vary", "Accept-Encoding")
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            pass

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/api/campaigns":
            return self.send_json({"campaigns": campaign_index()})
        if path in ("/api/campaign", "/api/report", "/api/export"):
            try:
                directory = campaign_directory(parse_qs(urlparse(self.path).query).get("id", [""])[0])
                if path == "/api/report":
                    data = (directory / "report.md").read_bytes()
                    self.send_response(200); self.send_header("Content-Type", "text/plain; charset=utf-8"); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
                    return
                def read(name, default):
                    p = directory / name
                    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default
                if path == "/api/export":
                    trace = read("trace.json", {"frames": []})
                    return self.send_json({**trace, "summary": read("summary.json", {}),
                        "sources": read("sources.json", []), "actions": read("actions.json", []),
                        "report": (directory / "report.md").read_text(encoding="utf-8")})
                compact = parse_qs(urlparse(self.path).query).get("view") == ["replay"]
                return self.send_json({"summary": read("summary.json", {}), "config": read("campaign.json", {}),
                                       "sources": read("sources.json", []), "actions": read("actions.json", []),
                                       "trace": replay_trace(directory) if compact and (directory / "trace.json").is_file()
                                                else read("trace.json", {"frames": []})}, compress=compact)
            except (ValueError, OSError) as exc:
                return self.send_json({"error": str(exc)}, 404)
        if path == "/api/health": return self.send_json({"ok": True, "run_id": HUB.run_id, "running": HUB.running})
        if path == "/api/session":
            with HUB.lock: frames = HUB.frames[-120:]
            return self.send_json({"run_id": HUB.run_id, "running": HUB.running, "frames": frames})
        if path == "/api/events": return self.stream_events()
        if path in ("/", "/visualizer", "/visualizer/"): path = "/visualizer/index.html"
        if path.startswith("/visualizer/"):
            file_path = (STATIC / path.removeprefix("/visualizer/")).resolve()
            if STATIC.resolve() not in file_path.parents and file_path != STATIC.resolve(): return self.send_error(403)
            if file_path.exists() and file_path.is_file():
                data = file_path.read_bytes(); mime = "text/html" if file_path.suffix == ".html" else "text/css" if file_path.suffix == ".css" else "application/javascript"
                self.send_response(200); self.send_header("Content-Type", f"{mime}; charset=utf-8"); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data); return
        self.send_error(404)

    def stream_events(self) -> None:
        q = HUB.subscribe(); self.send_response(200); self.send_header("Content-Type", "text/event-stream; charset=utf-8"); self.send_header("Cache-Control", "no-cache"); self.send_header("Connection", "keep-alive"); self.send_header("Access-Control-Allow-Origin", "*"); self.end_headers()
        try:
            with HUB.lock: backlog = list(HUB.frames[-30:])
            for frame in backlog: self.wfile.write(f"event: frame\ndata: {json.dumps(frame, ensure_ascii=False)}\n\n".encode()); self.wfile.flush()
            while True:
                try: frame = q.get(timeout=15); payload = f"event: frame\ndata: {json.dumps(frame, ensure_ascii=False)}\n\n".encode()
                except Empty: payload = b": keep-alive\n\n"
                self.wfile.write(payload); self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError): pass
        finally: HUB.unsubscribe(q)

    def do_POST(self) -> None:
        path = urlparse(self.path).path; length = int(self.headers.get("Content-Length", "0")); raw = self.rfile.read(length) if length else b"{}"
        try: payload = json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError: return self.send_json({"error": "invalid JSON"}, 400)
        if not isinstance(payload, dict):
            return self.send_json({"error": "JSON object is required"}, 400)
        if path in ("/api/run", "/api/advance", "/api/control"):
            if not CAMPAIGN_LOCK.acquire(blocking=False):
                return self.send_json({"error": "campaign operation already running"}, 409)
            try:
                from search_domain.campaign import start, advance
                if path == "/api/advance":
                    result = advance(campaign_directory(str(payload.get("run_id", ""))))
                elif path == "/api/control":
                    from search_domain.workflow import control
                    result = control(campaign_directory(str(payload.get("run_id", ""))),
                        paused=payload.get("paused"), budgets=payload.get("budgets"),
                        retry_action_id=payload.get("retry_action_id"), parameters=payload.get("parameters"))
                else:
                    # The browser creates a genuine mailbox run. Only the host
                    # AI can execute its private web-search tool.
                    goal = str(payload.get("goal", "")).strip()
                    if not goal:
                        raise ValueError("goal is required")
                    config = {"mode": "active", "strategy": "traversal", "goal": goal, "agents": int(payload.get("agents", 6)),
                              "epoch_actions": int(payload.get("epoch_actions", 12)), "request_budget": int(payload.get("request_budget", 12)),
                              "read_budget": int(payload.get("read_budget", 24)),
                              "tool_budget": int(payload.get("tool_budget", 32)),
                              "step_size": int(payload.get("step_size", 1)),
                              "density": int(payload.get("density", 3)),
                              "precision": float(payload.get("precision", .5)),
                              "pheromone_strength": float(payload.get("pheromone_strength", 1)),
                              "evaporation": float(payload.get("evaporation", .1)),
                              "max_results": 8, "context_tokens": 4096,
                              "search_context": payload.get("search_context", {}),
                              "routes": [{"id": "host-search", "facet": "topic", "queries": [goal]}]}
                    result = start(ARTIFACTS / ("host_campaign_" + time.strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]), config)
                return self.send_json({"ok": True, "summary": result}, 201 if path == "/api/run" else 200)
            except (ValueError, KeyError, TypeError, OSError) as exc:
                return self.send_json({"error": str(exc)}, 400)
            finally:
                CAMPAIGN_LOCK.release()
        if path == "/api/demo":
            if HUB.running: return self.send_json({"ok": True, "run_id": HUB.run_id, "status": "already_running"})
            threading.Thread(target=stream_demo, args=(payload,), daemon=True).start(); return self.send_json({"ok": True, "status": "started"}, 202)
        if path == "/api/ingest":
            frame = normalize_event(payload, seq=len(HUB.frames)+1); frame.update({k: payload[k] for k in ("round", "step", "active_position", "agents", "nodes", "regions", "search_boundary", "edges", "bridge_links", "pheromone_routes", "pheromone", "frontier", "bridges", "unknown_boundary") if k in payload}); HUB.publish(frame); return self.send_json({"ok": True, "seq": frame["seq"]}, 202)
        if path == "/api/reset": HUB.reset("RUN-RESET"); return self.send_json({"ok": True})
        self.send_error(404)


def main() -> None:
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"Swarm Observatory: http://127.0.0.1:{args.port}/visualizer/")
    server.serve_forever()


if __name__ == "__main__": main()
