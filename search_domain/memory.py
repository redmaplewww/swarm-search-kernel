"""Shared search history, receipt-backed reuse, and contextual strategy feedback.

Campaign checkpoints own execution state. This database can be rebuilt from
them, while its receipt archive makes reuse independent of the original run.
UKB receives immutable, explicitly unreviewed knowledge snapshots through a
durable outbox. Search statistics never confer scientific approval.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .actions import encoded, run_lock
from .evidence import EvidenceLedger, canonicalize_reference


def digest(value):
    return hashlib.sha256(encoded(value).encode("utf-8")).hexdigest()


def memory_settings(config, directory):
    value = config.get("memory", False)
    if value is False:
        return None
    if not isinstance(value, dict):
        raise ValueError("memory must be false or an object")
    allowed = {"root", "max_age_seconds", "lease_seconds"}
    if set(value) - allowed:
        raise ValueError("unknown memory settings")
    root = value.get("root", str(Path(directory).resolve().parent / "_search_memory"))
    if not isinstance(root, str) or not root.strip():
        raise ValueError("memory.root must be a non-empty path")
    result = {"root": str(Path(root).resolve()), "max_age_seconds": 86400, "lease_seconds": 3600, **value}
    result["root"] = str(Path(root).resolve())
    for key, minimum in (("max_age_seconds", 0), ("lease_seconds", 1)):
        if type(result[key]) is not int or result[key] < minimum:
            raise ValueError(f"memory.{key} must be an integer >= {minimum}")
    return result


SCHEMA = """
CREATE TABLE IF NOT EXISTS memory_meta (version INTEGER PRIMARY KEY);
INSERT OR IGNORE INTO memory_meta VALUES (1);
CREATE TABLE IF NOT EXISTS runs (
 run_id TEXT PRIMARY KEY, path TEXT NOT NULL, scope_id TEXT NOT NULL,
 goal TEXT NOT NULL, source_mode TEXT NOT NULL, config TEXT NOT NULL, updated_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS spaces (
 id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(run_id),
 scope_id TEXT NOT NULL, region_id TEXT NOT NULL, version INTEGER NOT NULL,
 label TEXT NOT NULL, data TEXT NOT NULL, UNIQUE(run_id, region_id, version));
CREATE INDEX IF NOT EXISTS space_scope ON spaces(scope_id, region_id, version);
CREATE TABLE IF NOT EXISTS attempts (
 id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(run_id), action_id TEXT NOT NULL,
 seq INTEGER NOT NULL, scope_id TEXT NOT NULL, request_key TEXT, comparison_key TEXT,
 kind TEXT NOT NULL, status TEXT NOT NULL, provider_id TEXT NOT NULL, strategy_id TEXT NOT NULL,
 strategy_version TEXT NOT NULL, region_id TEXT NOT NULL, query TEXT NOT NULL,
 external INTEGER NOT NULL, tool_calls INTEGER, tokens INTEGER, response_blob TEXT,
 result_hash TEXT, error TEXT, data TEXT NOT NULL, updated_at REAL NOT NULL,
 UNIQUE(run_id, action_id));
CREATE INDEX IF NOT EXISTS attempt_comparison ON attempts(scope_id, comparison_key, kind, status);
CREATE INDEX IF NOT EXISTS attempt_run ON attempts(run_id, seq);
CREATE TABLE IF NOT EXISTS attempt_receipts (
 attempt_id TEXT NOT NULL REFERENCES attempts(id), role TEXT NOT NULL,
 original_ref TEXT NOT NULL, sha256 TEXT NOT NULL, PRIMARY KEY(attempt_id, role));
CREATE TABLE IF NOT EXISTS sources (
 id TEXT PRIMARY KEY, scope_id TEXT NOT NULL, uri TEXT NOT NULL, title TEXT NOT NULL,
 independence_key TEXT NOT NULL, first_attempt TEXT REFERENCES attempts(id), data TEXT NOT NULL,
 UNIQUE(scope_id, uri));
CREATE TABLE IF NOT EXISTS hits (
 id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(run_id),
 attempt_id TEXT REFERENCES attempts(id), source_id TEXT NOT NULL REFERENCES sources(id), data TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS hit_attempt ON hits(attempt_id, source_id);
CREATE TABLE IF NOT EXISTS observations (
 id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(run_id),
 source_id TEXT NOT NULL REFERENCES sources(id), status TEXT NOT NULL,
 active INTEGER NOT NULL, data TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS observation_source ON observations(source_id, active, status);
CREATE TABLE IF NOT EXISTS relations (
 id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(run_id), scope_id TEXT NOT NULL,
 kind TEXT NOT NULL, source TEXT NOT NULL, target TEXT NOT NULL, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS proposals (
 id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(run_id), scope_id TEXT NOT NULL,
 proposal_id TEXT NOT NULL, status TEXT NOT NULL, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS walkers (
 id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(run_id), scope_id TEXT NOT NULL,
 agent_id TEXT NOT NULL, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS leases (
 request_key TEXT PRIMARY KEY, owner TEXT NOT NULL, expires_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS cache (
 request_key TEXT PRIMARY KEY, attempt_id TEXT NOT NULL REFERENCES attempts(id),
 response_blob TEXT NOT NULL, attachments TEXT NOT NULL, completed_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS lessons (
 id TEXT PRIMARY KEY, scope_id TEXT NOT NULL, run_id TEXT NOT NULL REFERENCES runs(run_id),
 data TEXT NOT NULL, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS ukb_outbox (
 id TEXT PRIMARY KEY, type_id TEXT NOT NULL, title TEXT NOT NULL, fields TEXT NOT NULL,
 entry_id TEXT, task_id TEXT, error TEXT);
"""


class SearchMemory:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.receipts = self.root / "receipts"
        self.receipts.mkdir(exist_ok=True)
        self.conn = sqlite3.connect(self.root / "memory.sqlite3", isolation_level=None, timeout=15)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=FULL")
        metadata = self.conn.execute("SELECT 1 FROM sqlite_master WHERE name='memory_meta'").fetchone()
        if metadata is None and self.conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' LIMIT 1").fetchone():
            self.close()
            raise ValueError("the selected file is not a search memory database")
        if metadata and [row[0] for row in self.conn.execute("SELECT version FROM memory_meta")] != [1]:
            self.close()
            raise ValueError("unsupported search memory schema")
        self.conn.executescript(SCHEMA)

    def close(self):
        self.conn.close()

    @contextmanager
    def transaction(self):
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise
        else:
            self.conn.execute("COMMIT")

    @staticmethod
    def run_id(directory):
        return digest(str(Path(directory).resolve()))[:24]

    @staticmethod
    def scope(config):
        return digest({"goal": config["goal"].strip(),
            "facets": sorted({route["facet"] for route in config["routes"]}),
            "source_mode": config.get("source_mode", "real"),
            "strategy": config.get("strategy", "research"),
            "search_context": config.get("search_context", {})})

    @staticmethod
    def identity(config, action, coordinator, runtime=None):
        payload = action["payload"]
        version = payload.get("grammar_version", 1)
        grammar_state = coordinator.get("grammar") or {}
        grammar = next((item for item in grammar_state.get("history", [])
                        if item["version"] == version), grammar_state.get("current", {}))
        region = coordinator.get("regions", {}).get(payload.get("region_id", "root"), {})
        direction = {key: region.get(key) for key in
                     ("region_id", "label", "parent_id", "aliases", "obligations", "semantic_vector")}
        route = next((route for route in config["routes"] if route["id"] == payload.get("provider_id")), {})
        provider = {key: value for key, value in route.items() if key != "queries"}
        # Dynamic Provider definitions are part of the cache identity too.
        definitions = [proposal.get("payload", {}) for proposal in coordinator.get("proposals", {}).values()
                       if proposal.get("status") == "committed"
                       and proposal.get("payload", {}).get("provider_id") == payload.get("provider_id")]
        comparison = {"scope": SearchMemory.scope(config), "direction": direction, "grammar": grammar,
            "max_results": config.get("max_results", 8), "context_tokens": config.get("context_tokens", 4096),
            "response_contract": "ssk-v4.1"}
        if config.get("strategy") == "traversal":
            graph = (runtime or {}).get("traversal", {})
            node = graph.get("nodes", {}).get(payload.get("node_id"), {})
            comparison["traversal"] = {"parameters": {key: config.get(key, default) for key, default in
                (("step_size", 1), ("density", 3), ("precision", .5), ("pheromone_strength", 1), ("evaporation", .1))},
                "node": {key: node.get(key) for key in ("id", "kind", "title", "query", "url", "depth", "branch")}}
            if config.get("ai_search_decisions"):
                comparison["search_decision_version"] = 1
        request = {**comparison, "kind": action["kind"], "provider_id": payload.get("provider_id"),
            "provider": provider, "definitions": definitions, "query": payload.get("query"),
            "url": canonicalize_reference(payload["url"]) if payload.get("url") else None,
            "continuation": payload.get("continuation")}
        return {"request_key": digest(request), "comparison_key": digest(comparison),
            "context": comparison,
            "strategy_id": route.get("strategy_id", payload.get("provider_id", action["kind"])),
            "strategy_version": digest({"provider": provider, "definitions": definitions, "grammar": grammar})}

    def archive(self, data):
        sha = hashlib.sha256(data).hexdigest()
        path = self.receipts / sha
        if not path.exists():
            # Concurrent writers have identical bytes and no partially visible files.
            import uuid
            temp = self.receipts / f".{sha}.{uuid.uuid4().hex}.tmp"
            temp.write_bytes(data)
            temp.replace(path)
        elif hashlib.sha256(path.read_bytes()).hexdigest() != sha:
            raise ValueError(f"archived receipt is damaged: {sha}")
        return sha

    def receipt(self, sha):
        if len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
            raise ValueError("invalid receipt hash")
        data = (self.receipts / sha).read_bytes()
        if hashlib.sha256(data).hexdigest() != sha:
            raise ValueError(f"archived receipt is damaged: {sha}")
        return data

    def lookup(self, key, max_age_seconds):
        row = self.conn.execute("SELECT * FROM cache WHERE request_key=?", (key,)).fetchone()
        if row is None or max_age_seconds == 0 or not 0 <= time.time() - row["completed_at"] <= max_age_seconds:
            return None
        try:
            response = json.loads(self.receipt(row["response_blob"]))
            attachments = json.loads(row["attachments"])
            for sha in attachments.values():
                self.receipt(sha)
        except (OSError, ValueError, TypeError):
            self.conn.execute("DELETE FROM cache WHERE request_key=?", (key,))
            return None
        return {"response": response, "attachments": attachments, "attempt_id": row["attempt_id"],
                "completed_at": row["completed_at"], "response_blob": row["response_blob"]}

    def acquire(self, key, owner, *, max_age_seconds, lease_seconds):
        with self.transaction():
            cached = self.lookup(key, max_age_seconds)
            if cached:
                return {"status": "cached", **cached}
            row = self.conn.execute("SELECT * FROM leases WHERE request_key=?", (key,)).fetchone()
            now = time.time()
            if row and row["owner"] != owner and row["expires_at"] > now:
                return {"status": "waiting", **dict(row)}
            self.conn.execute("INSERT OR REPLACE INTO leases VALUES (?,?,?)", (key, owner, now + lease_seconds))
            return {"status": "acquired"}

    def busy(self, key, owner):
        row = self.conn.execute("SELECT * FROM leases WHERE request_key=? AND expires_at>?",
                                (key, time.time())).fetchone()
        return dict(row) if row and row["owner"] != owner else None

    def renew(self, key, owner, seconds):
        self.conn.execute("UPDATE leases SET expires_at=? WHERE request_key=? AND owner=?",
                          (time.time() + seconds, key, owner))

    def materialize(self, cached, directory):
        response = json.loads(encoded(cached["response"]))
        for field, sha in cached["attachments"].items():
            path = Path(directory) / "memory_receipts" / f"{sha}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(self.receipt(sha))
            if field == "raw_ref":
                response["raw_ref"] = str(path.relative_to(directory)).replace("\\", "/")
            else:
                response["review"]["read_ref"] = str(path.relative_to(directory)).replace("\\", "/")
        response.pop("request_id", None)
        response["usage"] = {"tool_calls": 0, "tokens": 0}
        response["cache_reuse"] = True
        response["memory_origin"] = {key: cached[key] for key in ("attempt_id", "completed_at", "response_blob", "attachments")}
        return response

    def recover_replay(self, response, request_key, directory):
        """Recover a receipt written just before its local SQLite commit."""
        origin = response.get("memory_origin")
        if origin is None:
            return None
        row = self.conn.execute("SELECT request_key,response_blob FROM attempts WHERE id=?", (origin.get("attempt_id"),)).fetchone()
        if row is None or row["request_key"] != request_key or row["response_blob"] != origin.get("response_blob"):
            raise ValueError("memory replay does not match the archived search attempt")
        cached = {**origin, "response": json.loads(self.receipt(origin["response_blob"]))}
        expected = self.materialize(cached, directory)
        expected["request_id"] = response["request_id"]
        if digest(expected) != digest(response):
            raise ValueError("memory replay response changed")
        return origin

    def _attachments(self, response, directory, kind, source_mode):
        refs = {}
        if response.get("raw_ref"):
            refs["raw_ref"] = response["raw_ref"]
        if kind == "read":
            refs["read_ref"] = response.get("review", {}).get("read_ref", "")
        required = kind == "read" or source_mode == "real"
        if required and not refs:
            return None
        result = {}
        for field, ref in refs.items():
            if not isinstance(ref, str):
                return None
            path = (directory / ref).resolve()
            if not ref or directory.resolve() not in path.parents or not path.is_file():
                return None
            result[field] = self.archive(path.read_bytes())
        return result

    def sync_run(self, directory, store):
        """Idempotently project a committed local checkpoint, including old runs."""
        directory = Path(directory).resolve()
        config, runtime, checkpoint = store.get("config"), store.get("runtime"), store.get("checkpoint")
        if not config or not runtime or not checkpoint:
            raise ValueError("a committed active campaign checkpoint is required")
        run_id, scope_id = self.run_id(directory), self.scope(config)
        actions = store.actions()
        identities = runtime.get("memory_identities", {})
        replayed = runtime.get("memory_replays", {})
        existing_attempts = {
            row["action_id"]: row
            for row in self.conn.execute(
                "SELECT action_id, status, response_blob, result_hash, request_key FROM attempts WHERE run_id=?",
                (run_id,),
            )
        }
        existing_spaces = {
            row["region_id"]: row["version"]
            for row in self.conn.execute(
                "SELECT region_id, version FROM spaces WHERE run_id=?",
                (run_id,),
            )
        }
        responses = {}
        for action in actions:
            if action["status"] not in {"completed", "failed"} or action["kind"] == "evaluate":
                continue
            saved = existing_attempts.get(action["action_id"])
            if (saved and saved["status"] == action["status"]
                    and saved["response_blob"] and saved["result_hash"] == action["result_hash"]):
                continue
            path = directory / "host_actions/responses" / f"{action['action_id']}.json"
            if saved and saved["response_blob"] and saved["result_hash"] == action["result_hash"]:
                responses[action["action_id"]] = (json.loads(self.receipt(saved["response_blob"])), saved["response_blob"])
                continue
            if path.is_file():
                raw = path.read_bytes()
                response = json.loads(raw)
                # Never publish a changed receipt as a successful cache entry.
                if digest(response) != action["result_hash"]:
                    raise ValueError(f"action receipt changed: {action['action_id']}")
                responses[action["action_id"]] = (response, self.archive(raw))
        with self.transaction():
            self.conn.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?) ON CONFLICT(run_id) DO UPDATE SET "
                "config=excluded.config,updated_at=excluded.updated_at",
                (run_id, str(directory), scope_id, config["goal"], config.get("source_mode", "real"), encoded(config), time.time()))
            for region in checkpoint["coordinator"].get("regions", {}).values():
                record_id = digest([run_id, region["region_id"], region.get("version", 1)])
                self.conn.execute("INSERT INTO spaces VALUES (?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data",
                    (record_id, run_id, scope_id, region["region_id"], region.get("version", 1), region["label"], encoded(region)))
                self._queue("search_space", region["label"], {"record_id": record_id, "scope_id": scope_id,
                    "region_id": region["region_id"], "label": region["label"], "version": region.get("version", 1),
                    "snapshot": encoded(region)})
                if region.get("parent_id"):
                    relation = {"from": region["parent_id"], "to": region["region_id"], "kind": "subdirection"}
                    self.conn.execute("INSERT OR IGNORE INTO relations VALUES (?,?,?,?,?,?,?)",
                        (digest([run_id, relation]), run_id, scope_id, relation["kind"], relation["from"], relation["to"], encoded(relation)))
            for relation in runtime.get("relations", []):
                self.conn.execute("INSERT OR IGNORE INTO relations VALUES (?,?,?,?,?,?,?)",
                    (digest([run_id, relation]), run_id, scope_id, relation["kind"], relation["from"], relation["to"], encoded(relation)))
            graph = runtime.get("traversal", {})
            for node in graph.get("nodes", {}).values():
                version = node.get("visits", 0) + node.get("expansions", 0) + 1
                region_key = "traversal:" + node["id"]
                if existing_spaces.get(region_key) == version:
                    continue
                record_id = digest([run_id, "traversal", node["id"]])
                self.conn.execute("INSERT INTO spaces VALUES (?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
                    "version=excluded.version,label=excluded.label,data=excluded.data",
                    (record_id, run_id, scope_id, region_key, version, node["title"], encoded(node)))
                self._queue("search_space", node["title"], {"record_id": record_id, "scope_id": scope_id,
                    "region_id": region_key, "label": node["title"], "version": version, "snapshot": encoded(node)})
            for edge in graph.get("edges", []):
                self.conn.execute("INSERT OR IGNORE INTO relations VALUES (?,?,?,?,?,?,?)",
                    (digest([run_id, "traversal", edge]), run_id, scope_id, edge["kind"], edge["from"], edge["to"], encoded(edge)))
            for agent_id, walker in graph.get("workers", {}).items():
                self.conn.execute("INSERT INTO walkers VALUES (?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data",
                    (digest([run_id, agent_id]), run_id, scope_id, agent_id, encoded(walker)))
            for proposal in checkpoint["coordinator"].get("proposals", {}).values():
                self.conn.execute("INSERT OR IGNORE INTO proposals VALUES (?,?,?,?,?,?)",
                    (digest([run_id, proposal]), run_id, scope_id, proposal["proposal_id"], proposal["status"], encoded(proposal)))
            for action in actions:
                saved = existing_attempts.get(action["action_id"])
                if saved and saved["status"] == action["status"]:
                    if action["status"] in {"completed", "failed"} and (
                        action["kind"] == "evaluate"
                        or (saved["response_blob"] and saved["result_hash"] == action["result_hash"])
                    ):
                        continue
                    if (action["status"] not in {"completed", "failed"}
                            and action["action_id"] in identities
                            and saved["request_key"] == identities[action["action_id"]].get("request_key")):
                        continue
                identity = identities.get(action["action_id"]) or self.identity(config, action, checkpoint["coordinator"], runtime)
                response_file = directory / "host_actions/responses" / f"{action['action_id']}.json"
                recorded_time = response_file.stat().st_mtime if response_file.is_file() else 0
                completed_at = min(time.time(), runtime.get("memory_completed_at", {}).get(action["action_id"], recorded_time))
                self._sync_attempt(run_id, scope_id, action, identity, responses.get(action["action_id"]),
                                   replayed.get(action["action_id"]), directory, config, completed_at)
            self._sync_evidence(run_id, scope_id, checkpoint["ledger"].get("evidence", {}), actions, runtime)
            for lesson in runtime.get("search_lessons", []):
                self.conn.execute("INSERT OR IGNORE INTO lessons VALUES (?,?,?,?,?)",
                    (lesson["id"], scope_id, run_id, encoded(lesson), time.time()))
                self._queue("search_lesson", lesson["recommendation"], {"record_id": lesson["id"],
                    "scope_id": scope_id, **{key: lesson[key] for key in
                    ("condition", "recommendation", "rationale", "attempt_ids", "counterexamples", "invalidation", "confidence")}})
            for experience in self.compare(scope_id):
                fields = {key: experience[key] for key in ("strategy_id", "strategy_version", "attempts", "tool_calls",
                    "new_sources", "relevant_groups", "failure_rate", "duplicate_rate", "attempt_ids", "estimated_cost_attempts")}
                fields["context"] = encoded(experience["context"])
                fields.update(record_id=digest([scope_id, experience["comparison_key"], fields]), scope_id=scope_id)
                self._queue("search_experience", experience["strategy_id"], fields)

    def _sync_attempt(self, run_id, scope_id, action, identity, received, replay, directory, config, completed_at):
        payload = action["payload"]
        attempt_id = digest([run_id, action["action_id"]])
        previous = self.conn.execute("SELECT * FROM attempts WHERE id=?", (attempt_id,)).fetchone()
        response, blob = received or ({}, None)
        usage = response.get("usage", {})
        if not isinstance(usage, dict):
            usage = {}
        calls = usage.get("tool_calls", 0 if action["kind"] == "evaluate" or replay else 2 if action["kind"] == "challenge" else 1)
        if type(calls) is not int or calls < 0:
            calls = None
        tokens = usage.get("tokens")
        if type(tokens) is not int or tokens < 0:
            tokens = None
        external = not replay and action["kind"] != "evaluate"
        self.conn.execute("""INSERT INTO attempts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET status=excluded.status, external=excluded.external,
            request_key=excluded.request_key,comparison_key=excluded.comparison_key,
            strategy_id=excluded.strategy_id,strategy_version=excluded.strategy_version,
            tool_calls=excluded.tool_calls,tokens=excluded.tokens,response_blob=excluded.response_blob,
            result_hash=excluded.result_hash,error=excluded.error,data=excluded.data,updated_at=excluded.updated_at""",
            (attempt_id, run_id, action["action_id"], action["seq"], scope_id,
             identity["request_key"], identity["comparison_key"], action["kind"], action["status"],
             payload.get("provider_id", ""), identity["strategy_id"], identity["strategy_version"],
             payload.get("region_id", "root"), payload.get("query", payload.get("url", "")),
             int(external), calls if received else None, tokens, blob, action["result_hash"],
             action["error"], encoded({**action, "memory_origin": replay,
                 "search_context": identity.get("context", {}),
                 "tool_calls_estimated": received is not None and "tool_calls" not in usage}), time.time()))
        if received and (not previous or previous["status"] not in {"completed", "failed"}):
            refs = {"raw_ref": response.get("raw_ref"), "read_ref": response.get("review", {}).get("read_ref")}
            request_file = directory / "host_actions/requests" / f"{action['action_id']}.json"
            if request_file.is_file():
                refs["request"] = str(request_file.relative_to(directory))
            refs.update({f"read_refs/{index}": ref for index, ref in enumerate(response.get("read_refs", []))})
            for role, ref in refs.items():
                if not isinstance(ref, str) or not ref:
                    continue
                path = (directory / ref).resolve()
                if directory.resolve() in path.parents and path.is_file():
                    self.conn.execute("INSERT OR IGNORE INTO attempt_receipts VALUES (?,?,?,?)",
                                      (attempt_id, role, ref, self.archive(path.read_bytes())))
        if action["kind"] == "search" and action["status"] == "completed":
            for rank, row in enumerate(response.get("results", []), 1):
                uri = canonicalize_reference(str(row.get("url", "")))
                if urlsplit(uri).scheme not in {"http", "https"} or not urlsplit(uri).hostname:
                    continue
                source_id = digest([scope_id, uri])
                self.conn.execute("INSERT OR IGNORE INTO sources VALUES (?,?,?,?,?,?,?)",
                    (source_id, scope_id, uri, str(row.get("title") or uri), uri, attempt_id, encoded(row)))
                self.conn.execute("INSERT OR IGNORE INTO hits VALUES (?,?,?,?,?)",
                    (digest([attempt_id, rank, uri]), run_id, attempt_id, source_id,
                     encoded({"rank": rank, "query": payload["query"], "row": row, "response_blob": blob})))
        if action["status"] in {"completed", "failed"}:
            self.conn.execute("DELETE FROM leases WHERE request_key=? AND owner=?",
                (identity["request_key"], f"{run_id}/{action['action_id']}"))
            fields = {"record_id": attempt_id, "scope_id": scope_id, "kind": action["kind"],
                "query": payload.get("query", payload.get("url", action["kind"])), "status": action["status"],
                "cache_reuse": bool(replay), "snapshot": encoded({"action": action, "response_blob": blob, "origin": replay,
                    "receipts": [dict(row) for row in self.conn.execute("SELECT role,original_ref,sha256 FROM attempt_receipts WHERE attempt_id=? ORDER BY role", (attempt_id,))]})}
            self._queue("search_attempt", fields["query"], fields)
        if (not previous or previous["status"] not in {"completed", "failed"}) and action["status"] == "completed" and external and action["kind"] in {"search", "read"} and blob:
            attachments = self._attachments(response, directory, action["kind"], config.get("source_mode", "real"))
            # Access-blocked observations stay in history and can be retried.
            blocked = (response.get("review", {}).get("access_state") == "blocked"
                       or response.get("review", {}).get("evidence_level") == "access_blocked")
            if attachments is not None and not blocked:
                self.conn.execute("INSERT OR REPLACE INTO cache VALUES (?,?,?,?,?)",
                    (identity["request_key"], attempt_id, blob, encoded(attachments), completed_at))

    def _sync_evidence(self, run_id, scope_id, evidence, actions, runtime):
        source_map = {}
        ledger = EvidenceLedger.from_dict(evidence)
        for local_id, source in evidence.get("sources", {}).items():
            uri = source["canonical_uri"]
            source_id = digest([scope_id, uri])
            source_map[local_id] = source_id
            review = runtime["reviews"].get(uri, {})
            group = review.get("work_id") or ledger._source_independence_group(local_id)
            self.conn.execute("INSERT INTO sources VALUES (?,?,?,?,?,NULL,?) ON CONFLICT(id) DO UPDATE SET "
                "title=excluded.title,independence_key=excluded.independence_key,data=excluded.data",
                (source_id, scope_id, uri, source.get("title") or uri, group, encoded(source)))
        for local_id, hit in evidence.get("hits", {}).items():
            response_id = Path(hit.get("raw_response_ref") or "").stem
            attempt_id = digest([run_id, response_id])
            existing = self.conn.execute("SELECT id,data FROM hits WHERE attempt_id=? AND source_id=? LIMIT 1",
                (attempt_id, source_map[hit["source_id"]])).fetchone()
            if existing:
                data = {**json.loads(existing["data"]), "ledger_hit": hit}
                self.conn.execute("UPDATE hits SET data=? WHERE id=?", (encoded(data), existing["id"]))
                continue
            self.conn.execute("INSERT OR IGNORE INTO hits VALUES (?,?,NULL,?,?)",
                (digest([run_id, "ledger", local_id]), run_id, source_map[hit["source_id"]], encoded(hit)))
        for local_id, observation in evidence.get("observations", {}).items():
            for local_source in observation["source_ids"]:
                observation_id = digest([run_id, local_id, local_source])
                previous = self.conn.execute("SELECT data FROM observations WHERE id=?", (observation_id,)).fetchone()
                uri = evidence["sources"][local_source]["canonical_uri"]
                review = runtime["reviews"].get(uri, {})
                if observation.get("superseded_by"):
                    review = json.loads(previous["data"]).get("review", {}) if previous else {}
                self.conn.execute("INSERT INTO observations VALUES (?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
                    "status=excluded.status,active=excluded.active,data=excluded.data",
                    (observation_id, run_id, source_map[local_source], observation["status"],
                     int(not observation.get("superseded_by")), encoded({**observation, "review": review})))

    def _queue(self, type_id, title, fields):
        record_id = digest([type_id, fields])
        self.conn.execute("INSERT OR IGNORE INTO ukb_outbox(id,type_id,title,fields) VALUES (?,?,?,?)",
                          (record_id, type_id, title[:120] or type_id, encoded(fields)))

    def add_lesson(self, config, run_id, value):
        if not isinstance(value, dict):
            raise ValueError("lesson must be an object")
        required = {"condition", "recommendation", "rationale", "invalidation"}
        if any(not isinstance(value.get(key), str) or not value[key].strip() for key in required):
            raise ValueError("lesson needs condition, recommendation, rationale and invalidation")
        ids = value.get("attempt_ids")
        if not isinstance(ids, list) or not ids or not all(isinstance(item, str) for item in ids):
            raise ValueError("lesson needs supporting attempt_ids")
        basis = []
        scope_id = self.scope(config)
        for ref in ids:
            row = self.conn.execute("SELECT id,status,scope_id FROM attempts WHERE id=? OR (run_id=? AND action_id=?)",
                                    (ref, run_id, ref)).fetchone()
            if row is None or row["scope_id"] != scope_id or row["status"] not in {"completed", "failed"}:
                raise ValueError("lesson attempt must be a completed or failed attempt in this scope")
            basis.append(row["id"])
        confidence = value.get("confidence", .5)
        if type(confidence) not in {int, float} or not math.isfinite(confidence) or not 0 <= confidence <= 1:
            raise ValueError("lesson confidence must be between 0 and 1")
        counterexamples = value.get("counterexamples", [])
        if not isinstance(counterexamples, list) or not all(isinstance(item, str) for item in counterexamples):
            raise ValueError("lesson counterexamples must be a list of strings")
        result = {key: value[key] for key in required}
        result.update(attempt_ids=sorted(set(basis)), confidence=confidence, counterexamples=counterexamples,
                      approval_status="candidate")
        return {"id": digest([scope_id, result]), **result}

    def compare(self, scope_id, comparison_key=None):
        query = "SELECT * FROM attempts WHERE scope_id=? AND kind='search' AND external=1 AND status IN ('completed','failed')"
        params = [scope_id]
        if comparison_key:
            query += " AND comparison_key=?"
            params.append(comparison_key)
        groups = {}
        for row in self.conn.execute(query + " ORDER BY id", params):
            key = (row["comparison_key"], row["strategy_id"], row["strategy_version"])
            groups.setdefault(key, []).append(row)
        result = []
        for (context, strategy, version), rows in groups.items():
            ids = [row["id"] for row in rows]
            placeholders = ",".join("?" for _ in ids)
            found = self.conn.execute(f"SELECT COUNT(DISTINCT source_id) FROM hits WHERE attempt_id IN ({placeholders})", ids).fetchone()[0]
            novel = self.conn.execute(f"SELECT COUNT(*) FROM sources WHERE first_attempt IN ({placeholders})", ids).fetchone()[0]
            relevant = self.conn.execute(f"SELECT COUNT(DISTINCT s.independence_key) FROM sources s WHERE s.first_attempt IN ({placeholders}) "
                "AND EXISTS (SELECT 1 FROM observations o WHERE o.source_id=s.id AND o.active=1 AND o.status='verified')", ids).fetchone()[0]
            total_hits = self.conn.execute(f"SELECT COUNT(*) FROM hits WHERE attempt_id IN ({placeholders})", ids).fetchone()[0]
            known_calls = [row["tool_calls"] for row in rows if row["tool_calls"] is not None]
            calls = sum(known_calls)
            success_rate = sum(row["status"] == "completed" for row in rows) / len(rows)
            gain = (novel + relevant) / max(calls, 1)
            factor = 1.0 if len(rows) < 2 else .75 + .5 * success_rate * gain / (1 + gain)
            result.append({"comparison_key": context, "strategy_id": strategy, "strategy_version": version,
                "context": json.loads(rows[0]["data"]).get("search_context", {}),
                "query_sample": list(dict.fromkeys(row["query"] for row in rows))[:12],
                "unique_queries": len({row["query"] for row in rows}),
                "attempts": len(rows), "tool_calls": calls, "unknown_cost_attempts": len(rows) - len(known_calls),
                "estimated_cost_attempts": sum(json.loads(row["data"]).get("tool_calls_estimated", False) for row in rows),
                "unique_sources": found, "new_sources": novel, "relevant_groups": relevant,
                "failure_rate": 1 - success_rate, "duplicate_rate": 1 - novel / max(total_hits, 1) if total_hits else 0.0,
                "priority_factor": factor, "attempt_ids": ids,
                "interpretation": "observational results within this scope and context; allocation and order affect novelty"})
        return result

    def context(self, scope_id, limit=12):
        recent = {}
        for table in ("spaces", "attempts", "lessons", "proposals", "relations"):
            rows = self.conn.execute(f"SELECT rowid AS cursor,* FROM {table} WHERE scope_id=? ORDER BY rowid DESC LIMIT ?",
                                     (scope_id, limit))
            recent[table] = [{**dict(row), "data": json.loads(row["data"])} for row in rows]
        comparisons = []
        for item in self.compare(scope_id)[-limit:]:
            comparisons.append({**item, "attempt_ids": item["attempt_ids"][-limit:],
                                "basis_total": len(item["attempt_ids"]), "basis_shown": min(limit, len(item["attempt_ids"]))})
        return {"scope_id": scope_id, "spaces": recent["spaces"], "recent_attempts": recent["attempts"],
            "comparisons": comparisons, "lessons": recent["lessons"],
            "proposals": recent["proposals"], "relations": recent["relations"]}

    def list_records(self, table, scope_id=None, *, after=0, limit=50):
        if table not in {"runs", "spaces", "attempts", "attempt_receipts", "sources", "hits", "observations", "lessons", "relations", "proposals", "walkers", "ukb_outbox"}:
            raise ValueError("unknown memory record collection")
        if type(after) is not int or after < 0 or type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError("after must be non-negative and limit must be 1..1000")
        clauses, params = ["rowid>?"], [after]
        if scope_id:
            if table in {"hits", "observations"}:
                clauses.append("run_id IN (SELECT run_id FROM runs WHERE scope_id=?)")
            elif table == "ukb_outbox":
                clauses.append("json_extract(fields,'$.scope_id')=?")
            elif table == "attempt_receipts":
                clauses.append("attempt_id IN (SELECT id FROM attempts WHERE scope_id=?)")
            else:
                clauses.append("scope_id=?")
            params.append(scope_id)
        rows = list(self.conn.execute(f"SELECT rowid AS cursor,* FROM {table} WHERE {' AND '.join(clauses)} ORDER BY rowid LIMIT ?",
                                      [*params, limit + 1]))
        items = []
        for row in rows[:limit]:
            item = dict(row)
            for key in ("data", "fields", "config"):
                if key in item:
                    item[key] = json.loads(item[key])
            items.append(item)
        return {"items": items, "next_cursor": items[-1]["cursor"] if len(rows) > limit else None}

    def status(self):
        tables = ("runs", "spaces", "attempts", "sources", "hits", "observations", "lessons", "relations", "proposals", "walkers")
        return {"root": str(self.root), "schema_version": 1,
            **{table: self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in tables},
            "ukb_pending": self.conn.execute("SELECT COUNT(*) FROM ukb_outbox WHERE entry_id IS NULL").fetchone()[0],
            "ukb_errors": [dict(row) for row in self.conn.execute("SELECT id,error FROM ukb_outbox WHERE error IS NOT NULL LIMIT 10")]}

    def sync_ukb(self, limit=100):
        from .ukb_memory import sync_ukb
        return sync_ukb(self, limit)


def import_campaign(directory, root=None, *, attach=False, max_age_seconds=86400, lease_seconds=3600):
    """Import committed history without executing or answering a host action."""
    from .actions import ActionStore
    directory = Path(directory).resolve()
    if not (directory / "workflow.sqlite3").is_file():
        raise ValueError("import requires an active campaign with workflow.sqlite3; activate a legacy copy first")
    settings = memory_settings({"memory": {"root": str(root or directory.parent / "_search_memory"),
        "max_age_seconds": max_age_seconds, "lease_seconds": lease_seconds}}, directory)
    with run_lock(directory):
        store = ActionStore(directory)
        memory = SearchMemory(settings["root"])
        try:
            if attach:
                with store.transaction():
                    config = store.get("config")
                    config["memory"] = settings
                    store.put("config", config)
                from .host_provider import _write_json
                _write_json(directory / "campaign.json", config)
            memory.sync_run(directory, store)
            delivery = memory.sync_ukb()
            return {**memory.status(), "scope_id": memory.scope(store.get("config")),
                    "attached": attach, "ukb_sync": delivery}
        finally:
            memory.close()
            store.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status")
    listing = sub.add_parser("list")
    listing.add_argument("collection", choices=("runs", "spaces", "attempts", "attempt_receipts", "sources", "hits", "observations", "lessons", "relations", "proposals", "walkers", "ukb_outbox"))
    listing.add_argument("--scope")
    listing.add_argument("--after", type=int, default=0)
    listing.add_argument("--limit", type=int, default=50)
    compare = sub.add_parser("compare")
    compare.add_argument("--scope", required=True)
    sync = sub.add_parser("sync")
    sync.add_argument("--limit", type=int, default=100)
    for command in ("attach", "import"):
        item = sub.add_parser(command)
        item.add_argument("directory", type=Path)
        item.add_argument("--max-age-seconds", type=int, default=86400)
        item.add_argument("--lease-seconds", type=int, default=3600)
    args = parser.parse_args()
    if args.command in {"attach", "import"}:
        result = import_campaign(args.directory, args.root, attach=args.command == "attach",
            max_age_seconds=args.max_age_seconds, lease_seconds=args.lease_seconds)
    else:
        if args.root is None:
            parser.error("--root is required for this command")
        memory = SearchMemory(args.root)
        try:
            if args.command == "status":
                result = memory.status()
            elif args.command == "list":
                result = memory.list_records(args.collection, args.scope, after=args.after, limit=args.limit)
            elif args.command == "compare":
                result = memory.compare(args.scope)
            else:
                result = memory.sync_ukb(args.limit)
        finally:
            memory.close()
    print(json.dumps(result, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
