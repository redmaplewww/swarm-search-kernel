"""Active, resumable host search with evidence-driven expansion and review."""
from __future__ import annotations

import hashlib
import json
import math
import shutil
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

from .actions import ActionStore, encoded, run_lock
from .bootstrap import SearchRequest, SearchSession, initialize_search
from .evidence import canonicalize_reference
from .grammar import CapabilityDescriptor
from .host_provider import HostSearchMailbox, HostSearchPending, HostSearchProvider
from .models import Observation, Option
from .memory import SearchMemory, memory_settings
from .epistemic import (
    SCORE_KEYS, STRUCTURAL_LINK_TYPES, count_distinct_non_function_tokens,
    cosine_idf, is_structural_witness, normalize_link_type, outcome_blocked,
    review_access_state, review_mechanism_exposed, structural_tokens,
)
from .swarm import SearchCursor, ExpansionStats
from .telemetry import snapshot
from .traversal import HORIZON_MIN_RELEVANCE, action_budget, harvest_state, query_identity
from .zones import ALL_ZONES, FENCED_ZONES, HARVEST_ZONES, SEALED_ZONES


KINDS = ("search", "read", "expand", "plan", "challenge", "review_proposal", "evaluate", "verify_bridge")
PROPOSAL_KINDS = {"new_domain", "new_strategy_grammar", "new_dimension", "new_operator",
                  "new_candidate_provider", "new_evaluator", "new_bridge"}
GOLDEN_ROLE_WEIGHTS = (("forager", 3), ("scout", 2), ("auditor", 2), ("bridge", 1))


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    with temp.open("w", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
    temp.replace(path)


def observation_for(review, goal):
    relevant = review["decision"] == "relevant"
    facts = [f"evidence:{facet}" for facet in review.get("facets", [])] if relevant else []
    return Observation(relevant, facts, .85 if relevant else 0,
        notes=review["rationale"], evidence_refs=[review["url"]],
        obligation_evidence={fact: [review["url"]] for fact in facts},
        independent_group=review.get("work_id") or review["url"])


def resolve_agent_roles(agent_count, configured_roles=None):
    """Explicit role quotas win; otherwise the golden forager/scout/auditor/bridge ratio.

    ``agents == 8`` must produce exactly ``3 forager + 2 scout + 2 auditor + 1
    bridge``.  With ``agents >= 4`` every role gets at least one seat and the
    remainder is apportioned by largest remainder over weights 3/8, 2/8, 2/8, 1/8.
    Below four agents the leading roles are taken in golden order.
    """
    try:
        count = int(agent_count)
    except (TypeError, ValueError):
        count = 0
    if count <= 0:
        return ()
    configured = [str(role).strip() for role in (configured_roles or ()) if str(role).strip()]
    if configured:
        return tuple(configured[index % len(configured)] for index in range(count))
    if count < len(GOLDEN_ROLE_WEIGHTS):
        return tuple(role for role, _ in GOLDEN_ROLE_WEIGHTS[:count])
    total_weight = sum(weight for _, weight in GOLDEN_ROLE_WEIGHTS)
    remaining = count - len(GOLDEN_ROLE_WEIGHTS)
    exact = {role: remaining * weight / total_weight for role, weight in GOLDEN_ROLE_WEIGHTS}
    floors = {role: int(math.floor(value)) for role, value in exact.items()}
    ranked = sorted(enumerate(GOLDEN_ROLE_WEIGHTS),
                    key=lambda pair: (-(exact[pair[1][0]] - floors[pair[1][0]]), pair[0]))
    for _, (role, _) in ranked[:remaining - sum(floors.values())]:
        floors[role] += 1
    counts = {role: 1 + floors[role] for role, _ in GOLDEN_ROLE_WEIGHTS}
    roles = []
    for role, _ in GOLDEN_ROLE_WEIGHTS:
        roles.extend([role] * counts[role])
    return tuple(roles)


class ActiveWorkflow:
    def __init__(self, directory, config=None):
        self.directory = Path(directory)
        self.store = ActionStore(self.directory)
        saved = self.store.get("config")
        self.config = saved or dict(config or {})
        if not self.config:
            raise ValueError("active workflow configuration is missing")
        if not saved and self.config.get("strategy") == "traversal":
            self.config.setdefault("ai_search_decisions", True)
        from .campaign import registry_for
        self.registry = registry_for(self.config)
        self.state = self.store.get("runtime", {
            "epoch": 1, "epoch_actions": 0, "actions_used": 0, "tool_calls_used": 0,
            "usage": {}, "sources": {}, "reviews": {}, "review_history": [],
            "claims": {}, "relations": [], "effects": {}, "plateau_count": 0,
            "paused": False, "stop_reason": "ready", "tokens": None})
        self.mailbox = HostSearchMailbox(self.directory / "host_actions")
        self._install_capabilities()
        previous = self.store.get("checkpoint")
        if previous:
            self._project_checkpoint(previous)
            resume_overrides = {"request_budget": self.config.get("request_budget", 12)}
            if "review_budget" in self.config:
                resume_overrides["review_budget"] = self.config["review_budget"]
            self.session = SearchSession.resume(self.directory, registry=self.registry,
                executor=lambda *args: Observation(False), event_sink=self.emit,
                overrides=resume_overrides)
        else:
            request = SearchRequest(self.config["goal"],
                obligations=tuple(dict.fromkeys(f"evidence:{route['facet']}" for route in self.config["routes"])),
                provider_ids=tuple(route["id"] for route in self.config["routes"]),
                checkpoint_dir=str(self.directory), expansion_only=False,
                agent_count=self.config.get("agents", 6),
                agent_roles=resolve_agent_roles(self.config.get("agents", 6),
                                               self.config.get("agent_roles")),
                review_budget=self.config.get("review_budget", 8),
                request_budget=self.config.get("request_budget", 12),
                metadata={"host_max_results": self.config.get("max_results", 8),
                          "host_max_context_tokens": self.config.get("context_tokens", 4096)})
            self.session = initialize_search(request, registry=self.registry,
                executor=lambda *args: Observation(False), event_sink=self.emit)
        self.coordinator = self.session.coordinator
        self.ledger = self.session.ledger
        self.traversal = None
        if self.config.get("strategy") == "traversal":
            from .traversal import Traversal
            self.traversal = Traversal(self)
        self.started = time.monotonic()
        self.memory_options = memory_settings(self.config, self.directory)
        self.memory = SearchMemory(self.memory_options["root"]) if self.memory_options else None
        self._memory_run_id = self.memory.run_id(self.directory) if self.memory else None
        self._identity_memo = {}
        self.memory_summary = None
        if not saved:
            with self.store.transaction():
                self.store.put("config", self.config)
                for route in self.config["routes"]:
                    for query in route["queries"]:
                        self.search(query, route["id"], "root", parent=None)
                self.emit({"kind": "workflow_started", "reason": "active object and expansion loops initialized"})
                self.commit()

    def close(self):
        if self.memory:
            self.memory.close()
        self.store.close()

    def _sync_memory(self):
        if self.memory:
            self.memory.sync_run(self.directory, self.store)
            delivery = self.memory.sync_ukb()
            self.memory_summary = {**self.memory.status(), "ukb_sync": delivery}

    def _memory_identity(self, action, coordinator_dict=None):
        identities = self.state.setdefault("memory_identities", {})
        dispatched = self.mailbox._path("requests", action["action_id"]).is_file()
        if action["action_id"] in identities and dispatched:
            return identities[action["action_id"]]
        if coordinator_dict is None:
            coordinator_dict = self.coordinator.to_dict()
        memo_key = None
        if self.traversal:
            node_id = action["payload"].get("node_id")
            node = (self.state.get("traversal", {}).get("nodes", {}) or {}).get(node_id, {})
            memo_key = (
                action["action_id"],
                action["payload"].get("grammar_version", 1),
                len(coordinator_dict.get("proposals", {})),
                tuple(self.config.get(k) for k in (
                    "step_size", "density", "precision", "pheromone_strength",
                    "evaporation", "max_results", "context_tokens", "ai_search_decisions")),
                (node.get("title"), node.get("query"), node.get("url"),
                 node.get("depth"), node.get("branch")),
            )
            cached_id = self._identity_memo.get(memo_key)
            if cached_id is not None:
                identities[action["action_id"]] = cached_id
                return cached_id
        computed = self.memory.identity(self.config, action, coordinator_dict, self.state)
        identities[action["action_id"]] = computed
        if memo_key is not None:
            self._identity_memo[memo_key] = computed
        return computed

    def _memory_owner(self, action):
        run_id = self._memory_run_id or self.memory.run_id(self.directory)
        return f"{run_id}/{action['action_id']}"

    def _reuse_memory(self, action, cached):
        request = self.request(action)
        try:
            self.mailbox.prepare(request)
        except HostSearchPending:
            pass
        response = self.memory.materialize(cached, self.directory)
        self.mailbox.submit(action["action_id"], response)
        self.state.setdefault("memory_replays", {})[action["action_id"]] = response["memory_origin"]
        self.state.setdefault("memory_waiting", {}).pop(action["action_id"], None)

    def _memory_ready(self, action, coordinator_dict=None):
        identity = self._memory_identity(action, coordinator_dict)
        cached = self.memory.lookup(identity["request_key"], self.memory_options["max_age_seconds"])
        if cached:
            self._reuse_memory(action, cached)
            return "cached"
        waiting = self.memory.busy(identity["request_key"], self._memory_owner(action))
        if waiting:
            self.state.setdefault("memory_waiting", {})[action["action_id"]] = waiting
            return "waiting"
        self.state.setdefault("memory_waiting", {}).pop(action["action_id"], None)
        return "ready"

    def _install_capabilities(self):
        def provider_factory(grammar, payload):
            queries = payload.get("queries", [])
            if not queries or any(not isinstance(query, str) or not query.strip() for query in queries):
                raise ValueError("query-template capability requires non-empty queries")
            terms = [str(value) for dimension in grammar.dimensions for value in dimension.values]
            terms.extend(operator.name for operator in grammar.operators)
            suffix = " ".join(dict.fromkeys(terms))
            queries = [query.replace("{grammar_terms}", suffix) if "{grammar_terms}" in query
                       else " ".join(filter(None, (query, suffix))) for query in queries]
            request = SimpleNamespace(statement=self.config["goal"],
                checkpoint_dir=str(self.directory / payload["provider_id"]),
                metadata={"query_variants": queries, "host_max_results": self.config.get("max_results", 8)})
            return HostSearchProvider(SimpleNamespace(request=request), provider_id=payload["provider_id"])

        def evaluator_factory(grammar, payload):
            allowed_states = payload.get("access_states")
            if allowed_states is None:
                levels = payload.get("evidence_levels", ["abstract", "full_text", "technical_document"])
                allowed_states = ["blocked" if level == "access_blocked"
                                  else "complete" if level in {"full_text", "technical_document"}
                                  else "partial" for level in levels]
            terms = payload.get("required_terms", [])
            if not isinstance(terms, list) or any(not isinstance(term, str) for term in terms):
                raise ValueError("evaluator required_terms must be strings")

            def evaluate(option, goal):
                reviews = self.store.get("candidate_reviews", {})
                review = reviews.get(option.option_id)
                if review is None:
                    return Observation(False, [], 0, "readable content is required")
                base = observation_for(review, goal)
                content = " ".join([review["rationale"], *review.get("claims", [])]).lower()
                if review_access_state(review) not in allowed_states or any(term.lower() not in content for term in terms):
                    return Observation(False, [], 0, "declared evaluator requirements are not met",
                                       evidence_refs=[review["url"]])
                return base
            return evaluate

        self.registry.capabilities.register_provider_factory("host-query-template", provider_factory,
            descriptor=CapabilityDescriptor("host-query-template", max_calls=10000,
                max_seconds=60, witness="host-tool-evidence"))
        self.registry.capabilities.register_evaluator_factory("content-policy", evaluator_factory,
            descriptor=CapabilityDescriptor("content-policy", kind="evaluator", max_calls=10000,
                max_seconds=5, witness="host-tool-evidence"))

    def _project_checkpoint(self, checkpoint):
        for name in ("plan", "ledger", "coordinator"):
            write(self.directory / f"{name}.json", checkpoint[name])

    def commit(self):
        self.store.put("runtime", self.state)
        self.store.put("checkpoint", {"plan": self.session.plan.to_dict(),
            "ledger": self.ledger.to_dict(), "coordinator": self.coordinator.to_dict()})

    def emit(self, event):
        # Initialization emits only after the session has been attached.
        if not hasattr(self, "session"):
            return
        if self.config.get("lightweight_events") and event.get("kind") != "workflow_checkpoint":
            return
        frame = snapshot(self.session.coordinator, self.session.ledger,
                         sources=self.state["sources"], reviews=self.state["reviews"])
        if getattr(self, "traversal", None):
            self.traversal.snapshot(frame)
        frame.update(event)
        frame.update({"epoch": self.state["epoch"], "step": self.state["actions_used"],
            "run_id": self.directory.name, "source_mode": self.config.get("source_mode", "real"),
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "workflow": self.status()})
        frame["source_relations"] = list(self.state["relations"])
        self.store.event(frame)

    def search(self, query, provider_id, region_id, *, parent, proposal_id=None, continuation=None):
        if self.traversal:
            return self.traversal.search(query, provider_id, region_id, parent=parent, continuation=continuation)
        if provider_id not in self.session.coordinator.providers:
            raise ValueError(f"unknown provider: {provider_id}")
        if region_id not in self.session.coordinator.regions:
            raise ValueError(f"unknown region: {region_id}")
        if not isinstance(query, str) or not query.strip():
            raise ValueError("search query must be non-empty")
        grammar = self.session.coordinator.grammar_registry.current.version
        payload = {"query": query.strip(), "provider_id": provider_id, "region_id": region_id,
                   "parent": parent, "proposal_id": proposal_id, "continuation": continuation,
                   "grammar_version": grammar}
        identity = [query.strip(), provider_id, region_id, grammar, continuation]
        return self.store.enqueue("search", payload, identity=identity)

    def limits(self):
        limits = {"search": self.config.get("request_budget", 12),
                "read": self.config.get("read_budget", 24),
                "plan": self.config.get("plan_budget", 4),
                "challenge": self.config.get("challenge_budget", 4),
                "review_proposal": self.config.get("review_budget", 8), "evaluate": 10000,
                "verify_bridge": self.config.get("review_budget", 8),
                "expand": self.config.get("expansion_budget", 12)}
        if self.config.get("continuous_traversal"):
            limits.update(search=None, read=None, expand=None,
                          verify_bridge=None, review_proposal=None)
        return limits

    def status(self):
        from .traversal_boundary import boundary_status
        return {"epoch": self.state["epoch"], "actions_used": self.state["actions_used"],
            "usage": self.state["usage"], "limits": self.limits(),
            "tool_calls_used": self.state["tool_calls_used"],
            "tool_budget": self.config.get("tool_budget", 64), "tokens": self.state["tokens"],
            "queue": self.store.counts(), "paused": self.state["paused"],
            "stop_reason": self.state["stop_reason"],
            "finalized": self.state.get("finalized"),
            "claims": list(self.state["claims"].values()),
            "relations": self.state["relations"][-200:], "effects": self.state["effects"],
            "incumbent": self.state.get("incumbent"), "challenger": self.state.get("challenger"),
            "imported_usage": self.state.get("imported_usage", {}),
            "query_feedback": self.state.get("query_feedback", []),
            "host_execution": self.state.get("host_execution"),
            "boundary": boundary_status(self) if self.config.get("continuous_traversal") else None,
            "traversal": self.traversal.status() if self.traversal else None,
            "memory": self.memory_summary,
            "memory_reused": len(self.state.get("memory_replays", {})),
            "memory_waiting": self.state.get("memory_waiting", {}),
            "usage_warnings": self.state.get("usage_warnings", [])}

    def request(self, action):
        payload = action["payload"]
        request = {"request_id": action["action_id"], "protocol": "host-action-v1",
            "action_type": action["kind"], "goal": self.config["goal"],
            **{key: value for key, value in payload.items() if key != "routing_decision"},
            "max_results": self.config.get("max_results", 8),
            "max_context_tokens": self.config.get("context_tokens", 4096),
            "search_context": self.config.get("search_context", {}),
            "max_tool_calls": 2 if action["kind"] == "challenge" else 1}
        if self.traversal:
            node = self.traversal.nodes[payload["node_id"]]
            zone = node.get("zone", "core")
            bridged_territory = zone == "bridged_domain"
            territory = {}
            if bridged_territory:
                territory = (self.traversal.data.get("territories") or {}).get(node.get("territory_id")) or {}
                request["bridged_territory"] = True
                request["territory_id"] = node.get("territory_id")
                request["territory_scope"] = self.traversal.territory_scope(territory)
                request["bridge_hypothesis"] = node.get("bridge_hypothesis") or territory.get("bridge_hypothesis")
            if self.memory:
                memory = self.memory.context(self.memory.scope(self.config))
                request["search_memory"] = {"scope_id": memory["scope_id"],
                    "recent_attempts": [{key: item[key] for key in
                        ("id", "kind", "status", "query", "tool_calls", "error")}
                        for item in memory["recent_attempts"]],
                    "lessons": [{key: item["data"].get(key) for key in
                        ("condition", "recommendation", "rationale", "invalidation")}
                        for item in memory["lessons"][:3]]}
            request.update({"strategy": "traversal", "max_results": self.config.get("density", 3),
                "neighbor_count": self.config.get("density", 3), "precision": self.config.get("precision", .5),
                "origin": self.config["goal"], "node": node,
                "parent_node": self.traversal.nodes[self.traversal.data["tasks"].get(payload.get("parent"), "origin")],
                "known_neighbors": [self.traversal.nodes[edge["to"]]["title"]
                                    for edge in self.traversal.data["edges"] if edge["from"] == node["id"]]})
            request["known_neighbor_count"] = len(request["known_neighbors"])
            request["known_neighbors"] = request["known_neighbors"][-48:]
            if action["kind"] == "verify_bridge":
                request["bridge_scope"] = payload.get("bridge_scope") or "original"
                request["horizon_root"] = payload.get("horizon_root")
                request["bridge_hypothesis"] = payload.get("bridge_hypothesis")
                request["core_candidates"] = payload.get("core_candidates")
                request["core_evidence"] = payload.get("core_evidence")
                request["horizon_evidence"] = payload.get("horizon_evidence")
                link_contract = "|".join(STRUCTURAL_LINK_TYPES)
                score_contract = "{" + ",".join(f"{key}(0..1)" for key in SCORE_KEYS) + "}"
                if request["bridge_scope"] == "lateral":
                    request["left_node_id"] = payload.get("left_node_id")
                    request["right_node_id"] = payload.get("right_node_id")
                    request["response_contract"] = (
                        f"selected_core_index(0), verified(boolean), intrinsic_link_type({link_contract}), "
                        f"scores{score_contract}, failure_mode(none|unsupported|refuted), refutation_span, "
                        "rationale comparing both mechanisms, evidence_refs[left_url, right_url], "
                        "read_refs[left_read_ref, right_read_ref]. "
                        "This is a LATERAL cross-domain audit between two already-verified territories: connect them only "
                        "when the two verbatim-read works share a genuine four-dimensional intrinsic link. If the overlap "
                        "is merely topical, return verified=false with intrinsic_link_type=none.")
                    return request
                request["response_contract"] = (
                    f"selected_core_index(1..{len(payload.get('core_candidates') or []) or 1}), "
                    f"verified(boolean), intrinsic_link_type({link_contract}), scores{score_contract}, "
                    "failure_mode(none|unsupported|refuted), refutation_span, "
                    "rationale comparing both mechanisms, evidence_refs[selected_core_url, horizon_url], "
                    "read_refs[selected_core_read_ref, horizon_read_ref]. Select exactly one supplied core candidate "
                    "and verify a genuine four-dimensional intrinsic link with the quarantined external work.")
                return request
            if action["kind"] == "expand":
                request["response_contract"] = "rationale, neighbors[{title,query,relation,relevance(0..1)}], has_more(boolean), optional lessons[{condition,recommendation,rationale,attempt_ids,counterexamples,invalidation,confidence}]. Generate nearby unvisited topics from this point, excluding known neighbors."
                if payload.get("expansion_mode") == "deanchored_leap":
                    request["bridge_hypothesis"] = payload.get("bridge_hypothesis")
                    request["forbidden_anchors"] = payload.get("forbidden_anchors")
                    request["negative_bridges"] = payload.get("negative_bridges")
                    request["response_contract"] = (
                        "rationale, neighbors[{title,query,relation,relevance(0..1)}], has_more(boolean). "
                        "This node is locally depleted: propose at most two external research topics from a genuinely "
                        "different field whose structural mechanism could transfer to the current bottleneck. "
                        "Every proposed query MUST NOT contain any forbidden_anchors term (case-insensitive substring) and "
                        "must not repeat a negative_bridges query. Reuse no core-domain vocabulary.")
                    return request
                if payload.get("expansion_mode") == "outward":
                    request["known_queries"] = [value[0] for value in self.traversal.data["queries"].values()]
                    request["known_queries"] = [self.traversal.nodes[key].get("query", "") for key in request["known_queries"][-24:]]
                    request["response_contract"] = (
                        "rationale, neighbors[{title,query,relation,relevance(0..1),move{axis,from,to}}], has_more(boolean), optional lessons[]. "
                        "Explore unvisited orthogonal axes of the ORIGINAL goal and configured scope: vary the object, "
                        "mechanism, structure or operating conditions that the goal itself exposes. "
                        "State the connection in rationale and move. Preserve the original constraints in each query. "
                        "Relevance measures adherence to the ORIGINAL goal and scope together with connection to the current point. Local detail is collected through reads. Exclude known queries and neighbors. "
                        "If no distinct connected move is available, return an empty neighbors list. A move is a host-proposed direction pending real search.")
                if self.config.get("search_context", {}).get("scope"):
                    request["response_contract"] += " Every neighbor requires in_scope(boolean), with scope_reason for exclusions, assessed against search_context.scope."
                return request
        if action["kind"] == "plan":
            request["context"] = {"regions": [region.to_dict() for region in self.coordinator.regions.values()],
                "facets": [route["facet"] for route in self.config["routes"]],
                "sources": [{"url": url, "title": source["title"],
                             "decision": self.state["reviews"].get(url, {}).get("decision", "pending"),
                             "evaluation_status": self.state["reviews"].get(url, {}).get("evaluation_status", "pending")}
                            for url, source in list(self.state["sources"].items())[-24:]],
                "claims": list(self.state["claims"].values())[-12:],
                "queue": self.store.counts(), "query_feedback": self.state.get("query_feedback", []),
                "usage": self.state["usage"], "limits": self.limits()}
            if self.memory:
                request["context"]["search_memory"] = self.memory.context(self.memory.scope(self.config))
        request["response_contract"] = {
            "search": "results[{title,url,snippet}], additional_queries[], next_token, raw_ref",
            "read": "review{decision,mechanism_exposed,excerpt_id,facets,rationale,relevance,in_scope,scope_reason}, links[{url,title,relation}], discoveries[]",
            "plan": "rationale, queries[{query,provider_id,region_id}], proposals[{kind,title,region_id,payload,evidence_refs,confidence}], prioritize[{url,priority,reason}], lessons[{condition,recommendation,rationale,attempt_ids,counterexamples,invalidation,confidence}], exhausted_reason",
            "challenge": "source{url,title}, review{decision,mechanism_exposed,excerpt_id,facets,rationale,in_scope,scope_reason}, stance=support|oppose|inconclusive",
            "review_proposal": "approve(boolean), rationale, evidence_refs[], read_refs[] with saved open evidence independent of proposal sources",
            "verify_bridge": "verified(boolean), rationale, evidence_refs[] with at least two reviewed independent works, read_refs[]"}[action["kind"]]
        if self.traversal and action["kind"] == "read":
            request["paper"] = self.traversal.data.get("papers", {}).get(request["node"].get("work_id"))
            request["response_contract"] = "review{decision,mechanism_exposed,excerpt_id,facets,rationale,relevance(0..1),in_scope,scope_reason,work_id}, links[{url,title,relation}], neighbors[{title,query,relation,relevance(0..1)}], optional lessons[{condition,recommendation,rationale,attempt_ids,counterexamples,invalidation,confidence}]. Select one supplied excerpt window as evidence and state whether it exposes a concrete mechanism. Extract nearby topics and relevant citations or links for outward traversal."
            request["response_contract"] += " Relevance measures adherence to the original goal and configured scope together with connection to parent_node."
            if request["paper"]:
                request["response_contract"] += " Reuse paper.work_id as the reviewed work_id."
        if self.traversal and self.config.get("search_context", {}).get("scope"):
            request["response_contract"] += (
                " Assess every result, neighbor, link and review against search_context.scope using in_scope(boolean) and scope_reason. "
                "Scope is anchored to the original research target at every step. Return additional_queries as an empty list; use neighbors with scope assessments for new queries.")
        if self.traversal and action["kind"] == "search" and (
                payload.get("search_decision_version") == 1 or
                (self.config.get("ai_search_decisions") and not self.mailbox._path("requests", action["action_id"]).exists())):
            from .search_decisions import CONTRACT
            request["search_decision_version"] = 1
            request["response_contract"] = CONTRACT
            request["known_papers"] = list(self.traversal.data.get("papers", {}).values())[-12:]
            request["known_paper_count"] = len(self.traversal.data.get("papers", {}))
            request["paper_catalog_file"] = str(self.directory.resolve() / "traversal.json")
            request["source_catalog_file"] = str(self.directory.resolve() / "sources.json")
            request["recent_query_feedback"] = self.state.get("query_feedback", [])[-4:]
            request["known_queries"] = [self.traversal.nodes[value[0]].get("executed_query",
                self.traversal.nodes[value[0]].get("query", "")) for value in self.traversal.data["queries"].values()][-24:]
        if self.traversal and bridged_territory:
            request["response_contract"] += (
                " This request belongs to an independent bridged TERRITORY: assess in_scope honestly against the "
                "original search_context, but outside-scope candidates may stay selection 'read' (or review decision "
                "'relevant') when their relevance to territory_scope is >= 0.40; never force them to 'exclude' or "
                "'irrelevant'. Reading density is the full configured density and neighbors/links stay live inside "
                "the territory.")
        if self.traversal and action["kind"] == "search" and node.get("zone") == "speculative_horizon":
            from .search_decisions import CONTRACT
            from .traversal import extract_forbidden_anchors
            request["horizon_probe"] = True
            request["zero_hop3_escape"] = True
            request["bridge_hypothesis"] = node.get("bridge_hypothesis")
            request["forbidden_anchors"] = extract_forbidden_anchors(self.config)
            request["response_contract"] = CONTRACT + (
                " This request is a de-anchored HORIZON PROBE inside a quarantine sandbox: judge structural "
                "relevance to the supplied bridge_hypothesis. External candidates outside the original domain may keep "
                "selection 'read' with relevance >= 0.40 and in_scope false; do not force them to 'exclude'. "
                "Select at most two works for reading. Never reintroduce forbidden_anchors vocabulary into executed_query. "
                "Returned neighbors are frozen and will not be searched before dual-anchor verification.")
        return request

    def _eligible(self, host_available=False):
        eligible = []
        waiting = self.store.actions(("waiting_external",))
        coord_dict = self.coordinator.to_dict() if self.memory else None
        # Fast-path: when already-dispatched actions have responses on disk, advance()
        # immediately narrows eligible down to answered responses anyway, so avoid
        # scanning thousands of pending queue items on every settled response.
        answered_waiting = []
        for action in waiting:
            response = self.mailbox._path("responses", action["action_id"])
            if response.exists():
                kind = action["kind"]
                if self.memory and kind in {"search", "read"}:
                    receipt = json.loads(response.read_text(encoding="utf-8"))
                    origin = self.memory.recover_replay(
                        receipt, self._memory_identity(action, coord_dict)["request_key"], self.directory)
                    if origin:
                        self.state.setdefault("memory_replays", {})[action["action_id"]] = origin
                answered_waiting.append(action)
        if answered_waiting:
            return answered_waiting
        scope_id = self.memory.scope(self.config) if self.memory else None
        compare_cache = {}
        limits = self.limits()
        reserved_by_kind = Counter(item["kind"] for item in waiting)
        reserved_calls = sum(2 if item["kind"] == "challenge" else 1 for item in waiting)
        reserved_by_territory = (
            Counter(self.traversal.action_territory(item) for item in waiting)
            if self.traversal else Counter()
        )
        for action in self.store.actions(("pending", "waiting_external", "deferred")):
            kind = action["kind"]
            used = self.state["usage"].get(kind, 0)
            reserved = 0 if kind == "evaluate" else 2 if kind == "challenge" else 1
            response = self.mailbox._path("responses", action["action_id"])
            # Already dispatched calls retain their reservation and must be
            # accounted even after a user lowers a budget.
            if response.exists():
                if self.memory and kind in {"search", "read"}:
                    receipt = json.loads(response.read_text(encoding="utf-8"))
                    origin = self.memory.recover_replay(
                        receipt, self._memory_identity(action, coord_dict)["request_key"], self.directory)
                    if origin:
                        self.state.setdefault("memory_replays", {})[action["action_id"]] = origin
                eligible.append(action)
                continue
            if action["status"] == "waiting_external":
                if self.memory and kind in {"search", "read"}:
                    key = self._memory_identity(action, coord_dict)["request_key"]
                    self.memory.renew(key, self._memory_owner(action), self.memory_options["lease_seconds"])
                if host_available:
                    eligible.append(action)
                continue
            if self.memory and kind in {"search", "read"}:
                ready = self._memory_ready(action, coord_dict)
                if ready == "cached":
                    eligible.append(action)
                    continue
                if ready == "waiting":
                    continue
            territory_id = None
            if self.traversal:
                territory_id = self.traversal.action_territory(action)
            if territory_id:
                record = (self.traversal.data.get("territories") or {}).get(territory_id)
                if record is not None:
                    mode = record.get("mode", "autonomous")
                    if mode == "reference_only":
                        # A reference-only territory never runs new work; any
                        # stray action is superseded instead of resurrecting it.
                        self.store.update(action["action_id"], "superseded")
                        continue
                    reserved_in_territory = reserved_by_territory[territory_id]
                    if (record.get("status") == "budget_exhausted"
                            or int(record.get("actions_used") or 0) + reserved_in_territory
                            >= action_budget(record)):
                        record["status"] = "budget_exhausted"
                        self.store.update(action["action_id"], "deferred")
                        continue
                # An independent territory is gated by its own ledger only: the
                # core action counters and the shared tool budget never freeze it.
            else:
                reserved_kind = reserved_by_kind[kind]
                limit = limits[kind]
                tool_limited = (not self.config.get("continuous_traversal") and
                                self.state["tool_calls_used"] + reserved_calls + reserved > self.config.get("tool_budget", 64))
                if (limit is not None and used + reserved_kind >= limit) or tool_limited:
                    self.store.update(action["action_id"], "deferred")
                    continue
            if kind == "read" and not self.traversal:
                from .campaign import review_option
                option = review_option(self.directory, self.session, action["payload"]["url"])
                if option:
                    agent = next(iter(self.coordinator.agents.values()))
                    action["priority"] += self.coordinator._score(agent, option)
            if self.memory and kind == "search":
                identity = self._memory_identity(action, coord_dict)
                ckey = identity["comparison_key"]
                comparisons = compare_cache.get(ckey)
                if comparisons is None:
                    comparisons = self.memory.compare(scope_id, ckey)
                    compare_cache[ckey] = comparisons
                feedback = next((item for item in comparisons
                    if item["strategy_id"] == identity["strategy_id"] and item["strategy_version"] == identity["strategy_version"]), None)
                if feedback:
                    factor = feedback["priority_factor"]
                    action["priority"] += abs(action["priority"]) * (factor - 1)
                    action["memory_feedback"] = {"factor": factor, "attempts": feedback["attempts"],
                                                 "comparison_key": feedback["comparison_key"]}
            eligible.append(action)
        return eligible

    def _host_pending_available(self, unanswered=None):
        """Core ``max_pending`` plus every active territory's own concurrency quota."""
        if unanswered is None:
            unanswered = [item for item in self.store.actions(("waiting_external",))
                          if not self.mailbox._path("responses", item["action_id"]).exists()]
        max_pending = int(self.config.get("max_pending", 4))
        if not self.traversal:
            return len(unanswered) < max_pending
        core = [action for action in unanswered if not self.traversal.action_territory(action)]
        if len(core) < max_pending:
            return True
        waiting_by_territory = Counter(self.traversal.action_territory(action)
                                       for action in unanswered
                                       if self.traversal.action_territory(action))
        for territory_id, record in (self.traversal.data.get("territories") or {}).items():
            if record.get("status") != "active":
                continue
            quota = len(record.get("agents") or [])
            if waiting_by_territory[territory_id] < quota:
                return True
        return False

    def advance(self, host=None, *, export=True):
        if self.state.get("finalized"):
            return self.export() if export else {"stop_reason": self.state.get("stop_reason")}
        if self.config.get("continuous_traversal") and self.state.get("boundary", {}).get("audit"):
            return self.export() if export else {"stop_reason": "boundary_yield_verified"}
        self._sync_memory()
        self.started = time.monotonic()
        with self.store.transaction():
            if self.traversal:
                # Idempotent seam for resumed step-N checkpoints: rebuild
                # territories/sub-agents and settle dangling empty pods before
                # any new dispatch decision is made.
                self.traversal.reconcile_resumed_state()
            self.emit({"kind": "workflow_resumed", "reason": "durable tasks and cumulative budgets restored"})
            self.commit()
        while not self.state["paused"]:
            if time.monotonic() - self.started >= self.config.get("advance_seconds", 30):
                self.state["stop_reason"] = "time_slice_exhausted"
                break
            with self.store.transaction():
                if self.state["epoch_actions"] >= self.config.get("epoch_actions", 12):
                    self.state["epoch"] += 1
                    self.state["epoch_actions"] = 0
                    self.coordinator.evaporate_pheromone()
                    self.emit({"kind": "epoch_started", "reason": "next epoch preserves all pending work"})
                eligible = self._eligible(host_available=host is not None)
                answered = [action for action in eligible
                    if self.mailbox._path("responses", action["action_id"]).exists()]
                if answered:
                    eligible = answered
                if not eligible:
                    waiting = self.store.actions(("waiting_external",))
                    pending = self.store.actions(("pending", "deferred"))
                    if self.traversal:
                        if waiting:
                            self.state["stop_reason"] = "host_actions_pending"
                        elif self.state.get("memory_waiting"):
                            self.state["stop_reason"] = "shared_search_pending"
                        elif self.traversal.refine():
                            self.commit()
                            continue
                        else:
                            if self.config.get("continuous_traversal"):
                                self.state["stop_reason"] = ("boundary_audit_pending" if self.state.get("boundary", {}).get("audit_start")
                                                             else "frontier_review_required")
                            else:
                                self.state["stop_reason"] = "traversal_budget_exhausted" if pending else "sampled_boundary"
                        self.commit()
                        break
                    if waiting:
                        self.state["stop_reason"] = "host_actions_pending"
                    elif self.state.get("memory_waiting"):
                        self.state["stop_reason"] = "shared_search_pending"
                    elif self.state["plateau_count"] >= self.config.get("plateau_patience", 2):
                        self.state["stop_reason"] = "action_budget_exhausted" if pending else "plateau_under_current_capabilities"
                    elif (self.state["usage"].get("plan", 0) < self.limits()["plan"]
                          and self.state["tool_calls_used"] < self.config.get("tool_budget", 64)
                          and not any(item["kind"] == "plan" for item in pending)):
                        self.store.enqueue("plan", {"epoch": self.state["epoch"],
                            "generation": self.state["actions_used"], "reason": "current action frontier is empty"})
                        self.emit({"kind": "meta_planning_requested", "reason": "object frontier requires new directions"})
                        continue
                    elif pending:
                        self.state["stop_reason"] = "action_budget_exhausted"
                    else:
                        self.state["stop_reason"] = "planning_budget_exhausted"
                    self.commit()
                    break
                action, reason = self.traversal.choose(eligible) if self.traversal else self.store.choose(eligible)
                if action is None:
                    if not self.store.counts().get("waiting_external") and self.traversal.refine():
                        self.commit()
                        continue
                    self.state["stop_reason"] = ("host_actions_pending" if self.store.counts().get("waiting_external")
                                                 else "frontier_review_required" if self.config.get("continuous_traversal")
                                                 else "precision_boundary")
                    self.commit()
                    break
                request = None if action["kind"] == "evaluate" else self.request(action)
                self.emit({"kind": "action_selected", "action_id": action["action_id"],
                           "action_type": action["kind"], "reason": reason,
                           "priority": action["priority"],
                           "memory_feedback": action.get("memory_feedback"),
                           "planning_reason": self.state.get("action_rationales", {}).get(action["action_id"]),
                           **action["payload"]})
                self.commit()
            if self.memory and action["kind"] in {"search", "read"} and not self.mailbox._path("responses", action["action_id"]).exists():
                identity = self._memory_identity(action)
                reservation = self.memory.acquire(identity["request_key"], self._memory_owner(action),
                    max_age_seconds=self.memory_options["max_age_seconds"], lease_seconds=self.memory_options["lease_seconds"])
                if reservation["status"] == "waiting":
                    with self.store.transaction():
                        self.state.setdefault("memory_waiting", {})[action["action_id"]] = reservation
                        self.commit()
                    continue
                if reservation["status"] == "cached":
                    with self.store.transaction():
                        self._reuse_memory(action, reservation)
                        self.commit()
            try:
                if request is not None:
                    self.mailbox.prepare(request)
            except HostSearchPending:
                if host is None:
                    with self.store.transaction():
                        self.store.update(action["action_id"], "waiting_external")
                        self.emit({"kind": "host_action_requested", "action_id": action["action_id"],
                                   "action_type": action["kind"], "request": request})
                        self.commit()
                    unanswered = [item for item in self.store.actions(("waiting_external",))
                        if not self.mailbox._path("responses", item["action_id"]).exists()]
                    if not self._host_pending_available(unanswered):
                        self.state["stop_reason"] = "host_actions_pending"
                        break
                    continue
                try:
                    response = host(request)
                    if not isinstance(response, dict):
                        raise ValueError("host callback must return a response object")
                except Exception as exc:
                    response = {"error": f"host callback failed: {type(exc).__name__}: {exc}"}
                self.mailbox.submit(action["action_id"], response)
            response = self.mailbox(request) if request is not None else {"usage": {"tool_calls": 0, "tokens": 0}}
            try:
                with self.store.transaction():
                    self._consume(action, response)
                    if response.get("error"):
                        raise ValueError(str(response["error"]))
                    self._process(action, response)
                    if self.traversal:
                        self.traversal.finish(action)
                    self.store.completed(action, response)
                    if self.traversal and action["kind"] == "read":
                        self._sweep_unverified_pods()
                    if self.traversal and self.config.get("continuous_traversal"):
                        # Bridge cadence is measured in completed actions, so it
                        # must be checked on the live queue, not only by refine().
                        self.traversal._bridge_cadence_leap()
                    if self.memory:
                        self.state.setdefault("memory_completed_at", {})[action["action_id"]] = time.time()
                    self.emit({"kind": "action_completed", "action_id": action["action_id"],
                               "action_type": action["kind"], "reason": action["payload"].get("query", action["kind"])})
                    self.commit()
            except (ValueError, KeyError, TypeError, RuntimeError, TimeoutError) as exc:
                # Roll back all partial graph/ledger/task changes by restoring
                # the last database checkpoint before recording the failed attempt.
                self._restore_memory()
                with self.store.transaction():
                    self._consume(action, response)
                    self.store.update(action["action_id"], "failed", result=response, error=str(exc))
                    if self.traversal:
                        self.traversal.finish(action, failed=True)
                        node = self.traversal.nodes.get(action["payload"].get("node_id"))
                        if node and node.get("zone") == "speculative_horizon":
                            # A rejected/failed probe must not leave a zombie pod.
                            self._settle_empty_horizon_pod(
                                node.get("horizon_root") or node["id"],
                                exclude_action=action["action_id"])
                    self.emit({"kind": "action_failed", "action_id": action["action_id"],
                               "action_type": action["kind"], "reason": str(exc)})
                    self.commit()
                if self.memory and action["action_id"] in self.state.get("memory_replays", {}):
                    key = self._memory_identity(action)["request_key"]
                    self.memory.conn.execute("DELETE FROM cache WHERE request_key=?", (key,))
            if host is not None:
                self._sync_memory()
        with self.store.transaction():
            if self.state["paused"]:
                self.state["stop_reason"] = "paused_by_user"
            self.emit({"kind": "workflow_checkpoint", "stop_reason": self.state["stop_reason"]})
            self.commit()
        self._sync_memory()
        return self.export() if export else {"stop_reason": self.state["stop_reason"]}

    def _restore_memory(self):
        self.state = self.store.get("runtime")
        self._project_checkpoint(self.store.get("checkpoint"))
        resume_overrides = {"request_budget": self.config.get("request_budget", 12)}
        if "review_budget" in self.config:
            resume_overrides["review_budget"] = self.config["review_budget"]
        self.session = SearchSession.resume(self.directory, registry=self.registry,
            executor=lambda *args: Observation(False), event_sink=self.emit,
            overrides=resume_overrides)
        self.coordinator, self.ledger = self.session.coordinator, self.session.ledger
        if self.traversal:
            from .traversal import Traversal
            self.traversal = Traversal(self)

    def _consume(self, action, response):
        kind = action["kind"]
        reused = action["action_id"] in self.state.get("memory_replays", {})
        if not reused:
            self.state["usage"][kind] = self.state["usage"].get(kind, 0) + 1
        self.state["actions_used"] += 1
        self.state["epoch_actions"] += 1
        if self.traversal:
            territory_id = self.traversal.action_territory(action)
            if territory_id:
                territory = (self.traversal.data.get("territories") or {}).get(territory_id)
                if territory is not None:
                    territory["actions_used"] = int(territory.get("actions_used") or 0) + 1
        usage = response.get("usage", {})
        calls = usage.get("tool_calls", 2 if kind == "challenge" else 1)
        if type(calls) is not int or calls < 0:
            calls = 2 if kind == "challenge" else 1
        self.state["tool_calls_used"] += calls
        if calls > (2 if kind == "challenge" else 0 if kind == "evaluate" else 1):
            self.state.setdefault("usage_warnings", []).append({"action_id": action["action_id"],
                "reason": "host reported more tool calls than requested", "reported": calls})
        if self.state["tool_calls_used"] > self.config.get("tool_budget", 64):
            self.state.setdefault("usage_warnings", []).append({"action_id": action["action_id"],
                "reason": "reported cumulative tool calls exceed the configured budget"})
        if type(usage.get("tokens")) is int and usage["tokens"] >= 0:
            self.state["reported_tokens"] = self.state.get("reported_tokens", 0) + usage["tokens"]
        else:
            self.state["unknown_token_actions"] = self.state.get("unknown_token_actions", 0) + 1
        self.state["tokens"] = None if self.state.get("unknown_token_actions", 0) else self.state.get("reported_tokens", 0)

    def _process(self, action, response):
        kind = action["kind"]
        if kind == "search":
            self._search_result(action, response)
        elif kind == "read":
            self._read_result(action, response)
        elif kind == "expand":
            self.traversal.expanded(action, response)
        elif kind == "plan":
            self._plan_result(action, response)
        elif kind == "challenge":
            self._challenge_result(action, response)
        elif kind == "evaluate":
            self._reevaluate(action)
        elif kind == "verify_bridge":
            self._verify_bridge(action, response)
        else:
            self._proposal_review(action, response)
        lessons = response.get("lessons", [])
        if not isinstance(lessons, list):
            raise ValueError("lessons must be a list")
        for lesson in lessons:
            if self.memory is None:
                raise ValueError("search lessons require configured memory")
            value = self.memory.add_lesson(self.config, self.memory.run_id(self.directory), lesson)
            saved = self.state.setdefault("search_lessons", [])
            if all(item["id"] != value["id"] for item in saved):
                saved.append(value)

    def _search_result(self, action, response):
        considered_count = len(response["results"])
        assessment = None
        traversal_node = self.traversal.nodes[action["payload"]["node_id"]] if self.traversal else None
        zone = traversal_node.get("zone", "core") if traversal_node else "core"
        horizon_root = traversal_node.get("horizon_root") if zone in FENCED_ZONES else None
        bridged_territory = zone == "bridged_domain"
        search_depth = traversal_node["depth"] if traversal_node else None
        known_ids = set(self.traversal.data.get("papers", {})) if self.config.get("continuous_traversal") else set()
        known_work_count = len(self.traversal.data.get("papers", {})) if self.traversal else 0
        known_keys = set()
        if self.traversal:
            for paper in self.traversal.data.get("papers", {}).values():
                known_keys.update(filter(None, [paper.get("work_id"), *(paper.get("urls") or [])]))
            known_keys.update(node.get("url") for node in self.traversal.nodes.values()
                              if node["kind"] == "source" and node.get("url"))
        if self.traversal and action["payload"].get("search_decision_version") == 1:
            if horizon_root:
                from .search_decisions import apply_horizon_search_decision
                assessment = apply_horizon_search_decision(self, action, response)
            elif bridged_territory:
                from .search_decisions import apply_bridged_search_decision
                assessment = apply_bridged_search_decision(self, action, response)
            else:
                from .search_decisions import apply_search_decision
                assessment = apply_search_decision(self, action, response)
        if self.traversal and (self.config.get("search_context", {}).get("scope") or assessment):
            if response.get("additional_queries") and not (horizon_root or bridged_territory):
                raise ValueError("scoped queries must use neighbors with in_scope assessments")
            if not (horizon_root or bridged_territory):
                # A territory is its own research space: honest out-of-scope rows
                # are admitted by its structural-relevance floor, not the core scope.
                response = {**response, "results": [row for row in response["results"] if self.traversal.allows(row)]}
        scope_count = len(response["results"])
        if assessment:
            response = {**response, "results": [row for row in response["results"] if row["selection"] != "exclude"]}
        payload = {**action["payload"]}
        if assessment:
            payload["query"] = assessment["executed_query"]
        provider = self.coordinator.providers[payload["provider_id"]]
        if not isinstance(provider, HostSearchProvider):
            raise ValueError("active host searches require a host-native provider")
        cursor = SearchCursor(provider.provider_id, metadata={"queries": [payload["query"]], "query_index": 0},
                              token=payload.get("continuation"))
        callback = provider.search
        provider.search = lambda request: response
        try:
            batch = provider(self.coordinator.regions[payload["region_id"]], cursor,
                             next(iter(self.coordinator.agents.values())), self.coordinator)
        finally:
            provider.search = callback
        key = f"{payload['region_id']}::{provider.provider_id}"
        stats = self.coordinator.provider_stats.setdefault(key, ExpansionStats())
        stats.attempts += 1
        reused = action["action_id"] in self.state.get("memory_replays", {})
        stats.requests += int(not reused)
        stats.examined += batch.examined
        stats.produced += len(batch.options)
        if not reused:
            if self.config.get("continuous_traversal"):
                self.coordinator.budget.requests_used += 1
            else:
                self.coordinator.budget.consume_request()
        self.coordinator.provider_cursors[key] = batch.cursor
        prior_options = set(self.ledger.options)
        for option in batch.options:
            option.grammar_version = payload["grammar_version"]
            self.ledger.record_source_hit(option, provider_id=provider.provider_id,
                region_id=option.component_id, query_text=payload["query"],
                raw_response_ref=f"host_actions/responses/{action['action_id']}.json")
            added = self.ledger.add_option(option)
            stats.novel += int(added)
            stats.duplicates += int(not added)
        for row in response["results"]:
            raw_url = str(row.get("url", ""))
            if urlsplit(raw_url).scheme not in {"http", "https"}:
                continue
            uri = canonicalize_reference(raw_url)
            source = self.state["sources"].setdefault(uri, {**row, "url": uri,
                "queries": [], "providers": [], "query": payload["query"]})
            if payload["query"] not in source["queries"]:
                source["queries"].append(payload["query"])
            if provider.provider_id not in source["providers"]:
                source["providers"].append(provider.provider_id)
        if self.traversal:
            with self.traversal.batch_mutation():
                if horizon_root:
                    self.traversal.horizon_sources(action, response, horizon_root)
                else:
                    for row in response["results"]:
                        if urlsplit(str(row.get("url", ""))).scheme in {"http", "https"}:
                            self.traversal.source(row["url"], row.get("title") or row["url"], action["action_id"],
                                relevance=row.get("relevance"), selection=row.get("selection", "read"))
                if horizon_root:
                    # Every derived candidate is frozen: no third hop may be dispatched.
                    self.traversal.freeze_horizon(horizon_root, neighbors=response.get("neighbors") or [],
                                                  queries=list(response.get("additional_queries") or []))
                else:
                    self.traversal.expand(payload["node_id"], action["action_id"])
                    self.traversal.neighbors(action, response)
        else:
            for option in batch.options:
                uri = option.evidence_refs[0]
                self.store.enqueue("read", {"url": uri, "option_id": option.option_id,
                    "region_id": option.component_id, "parent": action["action_id"]},
                    priority=option.expected_gain, identity=[uri, "initial-content"])
        if horizon_root:
            # Host-proposed extra queries are new topics: they can only be a third
            # hop and therefore stay frozen until the bridge is verified.
            self.traversal.freeze_horizon(horizon_root,
                                          queries=list(response.get("additional_queries") or []))
        else:
            for query in response.get("additional_queries", []):
                self.search(query, provider.provider_id, payload["region_id"], parent=action["action_id"])
        if response.get("next_token"):
            # Pagination of the same query keeps the current hop; the read quota
            # still bounds the pod's second hop.
            self.search(payload["query"], provider.provider_id, payload["region_id"],
                        parent=action["action_id"], continuation=response["next_token"])
        self.state.setdefault("query_feedback", []).append({"action_id": action["action_id"],
            "query": payload["query"], "provider_id": provider.provider_id,
            "region_id": payload["region_id"], "grammar_version": payload["grammar_version"],
            "traversal_depth": search_depth,
            "returned_rows": len(response["results"]),
            "considered_rows": considered_count, "scope_allowed_rows": scope_count,
            "selected_papers": len({row["work_id"] for row in response["results"] if row.get("selection") == "read"}) if assessment else None,
            "new_papers": len(self.traversal.data.get("papers", {})) - known_work_count if assessment else None,
            "proposed_query": action["payload"]["query"],
            "query_reason": assessment["query_reason"] if assessment else None,
            "shortfall_reason": assessment.get("shortfall_reason") if assessment else None,
            "new_candidates": len(set(self.ledger.options) - prior_options),
            "coverage_lane": action["payload"].get("routing_decision", {}).get("coverage_lane"),
            "cache_reuse": reused or bool(response.get("cache_reuse"))})
        if self.config.get("continuous_traversal") and assessment:
            from .traversal_boundary import record_search
            if not reused:
                self.traversal.nodes[payload["node_id"]]["search_completed"] = True
                self.traversal.data["max_executed_search_depth"] = max(
                    search_depth, self.traversal.data.get("max_executed_search_depth", 0))
            useful = {row["work_id"] for row in response["results"]
                      if row.get("work_id") and row.get("relevance", 0) >= self.config.get("precision", .5)
                      and row["work_id"] not in known_ids}
            if useful:
                self.traversal.deposit_reward(payload["node_id"], min(1.5, 0.35 * len(useful)))
            record_search(self, action, self.state["query_feedback"][-1], useful)
        if self.traversal and zone in HARVEST_ZONES:
            rows = response["results"]
            def row_key(row):
                return str(row.get("work_id") or canonicalize_reference(str(row.get("url") or "")))
            duplicate_or_known = sum(1 for row in rows if row_key(row) in known_keys)
            novel_selected = len({row_key(row) for row in rows
                                  if row.get("selection", "read") == "read" and row_key(row) not in known_keys})
            self.traversal.record_branch_yield(action, total_results=max(len(rows), considered_count),
                                               duplicate_or_known=duplicate_or_known,
                                               novel_selected=novel_selected)
        self.state["query_feedback"] = self.state["query_feedback"][-24:]
        proposal_id = payload.get("proposal_id")
        if proposal_id in self.state["effects"]:
            effect = self.state["effects"][proposal_id]
            new_ids = [option.option_id for option in batch.options
                       if option.option_id not in effect["before_options"]
                       and option.option_id not in prior_options and option.option_id in self.ledger.options]
            effect["new_candidates"] = list(dict.fromkeys([*effect.get("new_candidates", []), *new_ids]))
            outstanding = [pending for pending in self.store.actions(("pending", "waiting_external", "deferred"))
                           if pending["action_id"] != action["action_id"]
                           and pending["payload"].get("proposal_id") == proposal_id]
            effect["status"] = "effective" if effect["new_candidates"] else "awaiting_result" if outstanding else "accepted_no_effect"
            self.emit({"kind": "capability_effect_checked", "proposal_id": proposal_id, **effect})
        self.emit({"kind": "candidates_ingested", "provider_id": provider.provider_id,
                   "query": payload["query"], "option_ids": [option.option_id for option in batch.options]})
        if self.traversal and traversal_node and traversal_node.get("zone") == "speculative_horizon":
            # REQ-01: a completed first hop that produced zero readable external
            # sources gets one bounded in-pod retry, otherwise the pod is sealed.
            self._settle_empty_horizon_pod(
                traversal_node.get("horizon_root") or traversal_node["id"],
                exclude_action=action["action_id"])

    def _validated_review(self, uri, review):
        from .campaign import validate_reviews
        value = {**review, "url": canonicalize_reference(uri)}
        # Active revisions are append-only records held in SQLite. Validate
        # content grounding without imposing the legacy input-file immutability rule.
        validate_reviews(self.directory, self.session, {value["url"]: value}, allow_revisions=True)
        value["read_hash"] = hashlib.sha256((self.directory / value["read_ref"]).read_bytes()).hexdigest()
        return value

    def _read_result(self, action, response):
        uri = canonicalize_reference(action["payload"]["url"])
        review = self._validated_review(uri, response["review"])
        paper = self.traversal.paper_for_url(uri) if self.traversal else None
        traversal_node = self.traversal.nodes[action["payload"]["node_id"]] if self.traversal else None
        zone = traversal_node.get("zone", "core") if traversal_node else "core"
        horizon_root = traversal_node.get("horizon_root") if zone in FENCED_ZONES else None
        bridged_territory = zone == "bridged_domain"
        territory_id = traversal_node.get("territory_id") if bridged_territory else None
        dispatched = json.loads(self.mailbox._path("requests", action["action_id"]).read_text(encoding="utf-8"))
        expected_paper = dispatched.get("paper")
        if expected_paper and review.get("work_id") != expected_paper["work_id"]:
            raise ValueError("reading work_id must reuse the declared paper identity")
        if horizon_root:
            # Sandbox reads are exempt from the narrow core scope: an external
            # work may stay 'relevant' as a bridge hypothesis witness.
            in_scope = True
        elif bridged_territory:
            # A verified territory is its own research space.  The AI may answer
            # ``in_scope=false`` relative to the original narrow scope, but the
            # work stays relevant when its territory relevance clears the floor.
            declared_scope = self.traversal.allows(review) if self.traversal else True
            relevance = review.get("relevance", 1 if review["decision"] == "relevant" else 0)
            if review["decision"] != "irrelevant" and not declared_scope:
                if type(relevance) not in {int, float} or relevance < HORIZON_MIN_RELEVANCE:
                    raise ValueError(
                        "out-of-scope territory content requires relevance >= 0.40 to stay relevant")
            in_scope = True
        else:
            in_scope = self.traversal.allows(review) if self.traversal else True
        if not in_scope and review["decision"] != "irrelevant":
            raise ValueError("out-of-scope content must be marked irrelevant")
        from .campaign import review_option
        option = review_option(self.directory, self.session, uri)
        if uri not in option.evidence_refs:
            option.evidence_refs.append(uri)
        agent = self.coordinator.agents.get(action["payload"].get("agent_id"))
        if agent is None:
            agent = next((agent for agent in self.coordinator.agents.values() if agent.role == "auditor"),
                         next(iter(self.coordinator.agents.values())))
        self.coordinator.move(agent.agent_id, option)
        candidates = self.store.get("candidate_reviews", {})
        candidates[option.option_id] = review
        self.store.put("candidate_reviews", candidates)
        base = observation_for(review, self.ledger.goal)
        observed = self.coordinator.evaluate(option, self.ledger.goal, lambda *args: base)
        self._replace_observation(option, observed, agent.agent_id)
        self.coordinator.observe(agent.agent_id, observed)
        previous = self.state["reviews"].get(uri)
        if (self.config.get("continuous_traversal") and review["decision"] == "relevant"
                and zone in HARVEST_ZONES and not any(
                self.state["reviews"].get(key, {}).get("decision") == "relevant"
                for key in (paper["urls"] if paper else [uri]))):
            from .traversal_boundary import record_evidence
            record_evidence(
                self,
                node_id=action["payload"].get("node_id") if self.traversal else None,
                work_id=review.get("work_id") or uri,
            )
        if previous:
            self.state["review_history"].append(previous)
        review["evaluation_status"] = self.ledger.status[option.option_id]
        if self.traversal:
            # Immutable node pointer: the review never owns a mutable zone copy.
            review["node_id"] = action["payload"]["node_id"]
        self.state["reviews"][uri] = review
        if self.traversal:
            relevance = review.get("relevance", 1 if review["decision"] == "relevant" else 0)
            if type(relevance) not in {int, float} or not 0 <= relevance <= 1:
                raise ValueError("read relevance must be between 0 and 1")
            node = self.traversal.nodes[action["payload"]["node_id"]]
            node["relevance"] = relevance if in_scope else 0
            node["blocked"] = review_access_state(review) == "blocked"
            if in_scope and review["decision"] == "relevant":
                self.traversal.deposit_reward(node["id"], max(0.25, float(relevance)))
            elif review["decision"] == "irrelevant" or node["blocked"]:
                node["pheromone"] = self.traversal.local_trail(node) + 0.5
                node["marked_at"] = self.traversal.data["tick"]
            if paper:
                self.traversal.suppress_paper_tasks(paper)
        else:
            self._update_claims(uri, review if observed.success else {**review, "decision": "uncertain"})
        if self.traversal and zone in FENCED_ZONES:
            # Second-hop endpoint: every citation and neighbour is frozen; no
            # third-hop action may ever be dispatched before verification.
            self.traversal.freeze_horizon(
                horizon_root or action["payload"]["node_id"],
                neighbors=response.get("neighbors") or [],
                links=response.get("links") or [],
                queries=list(response.get("additional_queries") or []))
        else:
            for link in response.get("links", []):
                if self.traversal and (not in_scope or not self.traversal.admits(traversal_node, link)):
                    continue
                self._link(uri, link, action["action_id"], option.component_id)
            if self.traversal:
                self.traversal.neighbors(action, response)
            else:
                for discovery in response.get("discoveries", []):
                    self._propose(discovery, parent=action["action_id"])
            if response.get("additional_queries"):
                if self.traversal and self.config.get("search_context", {}).get("scope"):
                    raise ValueError("scoped queries must use neighbors with in_scope assessments")
                provider_id = self.config["routes"][0]["id"]
                for query in response["additional_queries"]:
                    self.search(query, provider_id, option.component_id, parent=action["action_id"])
        if horizon_root:
            self._maybe_queue_bridge(horizon_root)
        elif bridged_territory and territory_id and review.get("decision") == "relevant":
            # REQ-05 stage one: a fresh territory reading may open a lateral
            # candidate audit with another established domain.
            self._screen_lateral_candidates(territory_id)
        self.emit({"kind": "content_reviewed", "source": uri, "decision": review["decision"],
                   "option_id": option.option_id, "reason": review["rationale"]})

    def _replace_observation(self, option, observed, agent_id):
        # Revisions retain historical ObservationRecords and recompute current
        # obligation support for this candidate.
        for obligation, references in self.ledger.obligation_evidence.items():
            self.ledger.obligation_evidence[obligation] = [reference for reference in references
                if reference != option.option_id and not reference.startswith(option.option_id + ":")]
        revision_id = hashlib.sha256(encoded([option.option_id, observed.__dict__,
            self.coordinator.domain_version]).encode()).hexdigest()[:24]
        self.ledger.record(option, observed, self.session.engine.verifier,
                           agent_id=agent_id, executor_id="active-host-content", observation_id=revision_id)
        for record in self.ledger.evidence.observations.values():
            if record.option_id == option.option_id:
                record.superseded_by = revision_id if record.observation_id != revision_id else None

    def _update_claims(self, uri, review):
        for claim in self.state["claims"].values():
            for stance in ("supports", "opposes"):
                claim[stance] = [item for item in claim[stance] if item["url"] != uri
                    or (item.get("read_ref") and review["decision"] == "relevant"
                        and item["read_ref"] == review["read_ref"]
                        and item.get("read_hash", review["read_hash"]) == review["read_hash"])]
        if review["decision"] == "relevant":
            for statement in review.get("claims", []):
                claim_id = hashlib.sha256(statement.strip().lower().encode()).hexdigest()[:20]
                claim = self.state["claims"].setdefault(claim_id, {"id": claim_id,
                    "statement": statement, "supports": [], "opposes": [], "status": "unconfirmed"})
                claim["supports"].append({"url": uri, "group": review.get("work_id") or uri})
                self.store.enqueue("challenge", {"claim_id": claim_id, "statement": statement,
                    "source_url": uri, "exclude_groups": [item["group"] for item in claim["supports"]]},
                    priority=1.1, identity=claim_id)
        self._claim_status()

    def _claim_status(self):
        for claim in self.state["claims"].values():
            claim["independent_support"] = len({item["group"] for item in claim["supports"]})
            claim["status"] = "contested" if claim["supports"] and claim["opposes"] else (
                "supported" if claim["supports"] else "opposed" if claim["opposes"] else "unconfirmed")
        ranked = sorted(self.state["claims"].values(), key=lambda item: (
            item["status"] == "supported", item["independent_support"]), reverse=True)
        self.state["incumbent"] = ranked[0]["id"] if ranked else None
        challenged = [item for item in ranked if item["opposes"]]
        self.state["challenger"] = challenged[0]["id"] if challenged else None

    def _link(self, source, link, parent, region_id):
        uri = canonicalize_reference(str(link.get("url", "")))
        parsed = urlsplit(uri)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("link must use an HTTP URL")
        relation = {"from": source, "to": uri, "kind": link.get("relation", "link"), "parent": parent}
        if relation not in self.state["relations"]:
            self.state["relations"].append(relation)
        if uri not in self.state["sources"]:
            from .campaign import review_option
            parent_opt = review_option(self.directory, self.session, source)
            option = Option("web-" + hashlib.sha1(uri.encode()).hexdigest()[:20], region_id,
                            link.get("title") or uri, parent_id=parent_opt.option_id if parent_opt else None,
                            actions=["read", "extract", "verify"], evidence_refs=[uri])
            if not self.ledger.add_option(option):
                existing = self.ledger.options.get(self.ledger.signatures.get(option.signature))
                if existing and uri not in existing.evidence_refs:
                    existing.evidence_refs.append(uri)
            self.ledger.record_source_hit(option, provider_id="host-links", region_id=region_id,
                                         raw_response_ref=parent)
            self.state["sources"][uri] = {"url": uri, "title": option.title, "queries": [],
                                           "providers": ["host-links"], "parent": source}
            if not self.traversal:
                self.store.enqueue("read", {"url": uri, "region_id": region_id, "parent": parent},
                                   identity=[uri, "initial-content"])
        if self.traversal:
            self.traversal.source(uri, link.get("title") or uri, parent, relation["kind"])
        self.emit({**relation, "kind": "source_relation_added", "relation": relation["kind"]})

    def _plan_result(self, action, response):
        before = len(self.store.actions())
        if not response.get("rationale"):
            raise ValueError("planning requires an explicit rationale")
        for query in response.get("queries", []):
            self.search(query["query"], query.get("provider_id", self.config["routes"][0]["id"]),
                query.get("region_id", "root"), parent=action["action_id"])
        for proposal in response.get("proposals", []):
            self._propose(proposal, parent=action["action_id"])
        for instruction in response.get("prioritize", []):
            priority = instruction.get("priority")
            if type(priority) not in {int, float} or not -100 <= priority <= 100 or not instruction.get("reason"):
                raise ValueError("prioritize requires a bounded priority and reason")
            uri = canonicalize_reference(instruction["url"])
            for pending in self.store.actions(("pending", "waiting_external", "deferred")):
                if pending["payload"].get("url") == uri:
                    self.store.db.execute("UPDATE actions SET priority=? WHERE action_id=?", (priority, pending["action_id"]))
                    self.state.setdefault("action_rationales", {})[pending["action_id"]] = instruction["reason"]
        self.state["plateau_count"] = self.state["plateau_count"] + 1 if before == len(self.store.actions()) else 0
        self.state["last_plan"] = response["rationale"]
        self.emit({"kind": "meta_plan_applied", "reason": response["rationale"],
                   "new_tasks": len(self.store.actions()) - before})

    def _propose(self, discovery, *, parent):
        if discovery.get("kind") not in PROPOSAL_KINDS:
            raise ValueError("unsupported active proposal kind")
        if not discovery.get("evidence_refs"):
            raise ValueError("proposal must cite discovered content evidence")
        for reference in discovery["evidence_refs"]:
            if canonicalize_reference(reference) not in self.state["reviews"]:
                raise ValueError("proposal evidence has not been content-reviewed")
        proposer = next(iter(self.coordinator.agents.values()))
        proposal = self.coordinator.submit_discovery(proposer.agent_id, discovery)
        self.store.enqueue("review_proposal", {"proposal_id": proposal.proposal_id,
            "proposal": proposal.to_dict(), "parent": parent}, identity=proposal.proposal_id, priority=1.2)

    def _proposal_review(self, action, response):
        proposal = self.coordinator.proposals[action["payload"]["proposal_id"]]
        if type(response.get("approve")) is not bool:
            raise ValueError("proposal approve must be boolean")
        if not response.get("rationale"):
            raise ValueError("proposal review requires rationale")
        references = response.get("evidence_refs", [])
        read_refs = response.get("read_refs", [])
        if not references or len(references) != len(read_refs):
            raise ValueError("proposal review needs saved independent open evidence")
        proposal_groups = {self.state["reviews"][canonicalize_reference(uri)].get("work_id") or canonicalize_reference(uri)
                           for uri in proposal.evidence_refs}
        from .campaign import strings, normalize_text
        for uri, path in zip(references, read_refs):
            uri = canonicalize_reference(uri)
            group = self.state["reviews"].get(uri, {}).get("work_id") or uri
            if group in proposal_groups:
                raise ValueError("proposal review shares the same source independence group")
            saved = (self.directory / path).resolve()
            if self.directory.resolve() not in saved.parents or not saved.is_file():
                raise ValueError("proposal read_ref must be inside the campaign")
            raw = " ".join(strings(json.loads(saved.read_text(encoding="utf-8"))))
            if "Source: open(" not in raw or uri.rstrip("/") not in raw:
                raise ValueError("independent review needs a matching saved open response")
        reviewer = next(agent for agent in self.coordinator.agents.values() if agent.agent_id != proposal.source_agent)
        before = list(self.ledger.options)
        prior_queries = {provider_id: tuple(provider.initial_queries)
                         for provider_id, provider in self.coordinator.providers.items()
                         if isinstance(provider, HostSearchProvider)}
        self.coordinator.review_proposal(proposal.proposal_id, reviewer.agent_id,
            approve=response["approve"], evidence_strength=.9,
            note=response["rationale"], evidence_refs=references)
        if proposal.status != "committed":
            self.emit({"kind": "proposal_challenged", "proposal_id": proposal.proposal_id,
                       "reason": response["rationale"]})
            return
        self.state["effects"][proposal.proposal_id] = {"status": "awaiting_result", "before_options": before}
        payload = proposal.payload
        if proposal.kind == "new_bridge":
            bridge = next(option for option in self.ledger.options.values()
                          if option.kind == "bridge" and option.option_id not in before)
            self.store.enqueue("verify_bridge", {"option_id": bridge.option_id,
                "proposal_id": proposal.proposal_id, "left": bridge.component_id, "right": bridge.bridge_to,
                "evidence_refs": bridge.evidence_refs}, identity=proposal.proposal_id)
            return
        if proposal.kind == "new_evaluator":
            self.state["effects"][proposal.proposal_id]["status"] = "registered_awaiting_evaluation"
            for uri in self.state["reviews"]:
                self.store.enqueue("evaluate", {"url": uri, "proposal_id": proposal.proposal_id, "parent": action["action_id"]},
                                   identity=[uri, "evaluator", self.coordinator.domain_version])
            return
        if proposal.kind in {"new_dimension", "new_operator", "new_strategy_grammar"}:
            for provider_id, provider in self.coordinator.providers.items():
                if (isinstance(provider, HostSearchProvider)
                        and tuple(provider.initial_queries) != prior_queries.get(provider_id)):
                    for region_id, provider_ids in self.coordinator.region_providers.items():
                        if provider_id in provider_ids:
                            for query in provider.initial_queries:
                                self.search(query, provider_id, region_id, parent=action["action_id"], proposal_id=proposal.proposal_id)
        region_id = str(payload.get("component_id") or payload.get("region_id") or proposal.region_id)
        if region_id not in self.coordinator.regions:
            region_id = proposal.region_id
        provider_id = payload.get("provider_id", self.config["routes"][0]["id"])
        if proposal.kind == "new_candidate_provider":
            queries = list(self.coordinator.providers[provider_id].initial_queries)
        else:
            queries = payload.get("queries") or [f"{self.config['goal']} {proposal.title}"]
        for query in queries:
            self.search(query, provider_id, region_id, parent=action["action_id"], proposal_id=proposal.proposal_id)
        self.emit({"kind": "expansion_activated", "proposal_id": proposal.proposal_id,
                   "region_id": region_id, "provider_id": provider_id, "queries": queries})

    def _reevaluate(self, action):
        from .campaign import review_option
        uri = action["payload"]["url"]
        option = review_option(self.directory, self.session, uri)
        review = self.state["reviews"][uri]
        base = observation_for(review, self.ledger.goal)
        previous = self.ledger.status[option.option_id]
        observed = self.coordinator.evaluate(option, self.ledger.goal, lambda *args: base)
        agent = next(iter(self.coordinator.agents.values()))
        self._replace_observation(option, observed, agent.agent_id)
        review["evaluation_status"] = self.ledger.status[option.option_id]
        self._update_claims(uri, review if observed.success else {**review, "decision": "uncertain"})
        effect = self.state["effects"][action["payload"]["proposal_id"]]
        effect["evaluations"] = effect.get("evaluations", 0) + 1
        effect["status"] = "effective" if previous != review["evaluation_status"] or effect["status"] == "effective" else "accepted_no_effect"
        self.emit({"kind": "evaluator_effect_checked", "source": uri,
                   **effect, "previous_status": previous, "status": review["evaluation_status"],
                   "effect_status": effect["status"]})

    # ---- Horizon sandbox lifecycle: quarantine -> bridged / falsified ----

    def _agent_by_role(self, role):
        return next((agent for agent in self.coordinator.agents.values() if agent.role == role), None)

    def _independent_agent(self, exclude_id=None):
        agents = [agent for agent in self.coordinator.agents.values() if agent.agent_id != exclude_id]
        return next((agent for agent in agents if agent.role == "auditor"), agents[0] if agents else None)

    def _register_region_direct(self, region_id, label, root_component):
        """Structural fallback so the associated domain always exists for real."""
        from .models import DomainComponent
        from .swarm import DomainRegion
        coordinator = self.coordinator
        if region_id not in self.ledger.components:
            self.ledger.add_component(DomainComponent(region_id, label, bounded=False,
                metadata={"bridge_origin": "horizon_sandbox"}))
        coordinator.regions[root_component].add_neighbor(region_id)
        coordinator.regions[region_id] = DomainRegion(
            region_id=region_id, label=label, parent_id=root_component,
            neighbors=[root_component], unknown_boundary=1.0, confidence=.92)
        for provider_id in list(coordinator.region_providers.get(root_component, [])):
            if provider_id in coordinator.providers:
                coordinator.attach_provider(region_id, provider_id)
        coordinator.domain_version += 1
        coordinator.domain_history.append({"version": coordinator.domain_version,
            "regions": {key: value.to_dict() for key, value in coordinator.regions.items()}})

    def _register_bridge_structures(self, region_id, label, option_id, evidence_refs):
        """Register the candidate external domain and bridge option in the real swarm."""
        coordinator = self.coordinator
        root_component = self.ledger.goal.root_component
        references = list(dict.fromkeys(evidence_refs))
        core_ref, horizon_ref = references[0], references[-1]
        proposer = self._agent_by_role("bridge") or next(iter(coordinator.agents.values()))
        reviewer = self._independent_agent(proposer.agent_id)
        if region_id not in coordinator.regions:
            proposal = coordinator.submit_discovery(proposer.agent_id, {
                "kind": "new_domain", "title": label, "confidence": .92,
                "region_id": root_component, "evidence_refs": [core_ref],
                "payload": {"component_id": region_id, "label": label}})
            if reviewer is not None:
                try:
                    coordinator.review_proposal(proposal.proposal_id, reviewer.agent_id, approve=True,
                        evidence_strength=.92, note="cross-domain bridge hypothesis registered",
                        evidence_refs=[horizon_ref])
                except ValueError:
                    pass
        if region_id not in coordinator.regions:
            self._register_region_direct(region_id, label, root_component)
        bridge = coordinator.submit_discovery(proposer.agent_id, {
            "kind": "new_bridge", "title": f"bridge {root_component} -> {region_id}",
            "confidence": .92, "region_id": root_component, "evidence_refs": [core_ref],
            "payload": {"left": root_component, "right": region_id, "option_id": option_id}})
        if reviewer is not None:
            try:
                coordinator.review_proposal(bridge.proposal_id, reviewer.agent_id, approve=True,
                    evidence_strength=.92, note="dual-anchor bridge verification pending",
                    evidence_refs=[horizon_ref])
            except ValueError:
                pass
        if option_id not in self.ledger.options:
            self.ledger.add_option(Option(option_id=option_id, component_id=root_component,
                title=f"verify bridge {root_component} -> {region_id}", bridge_to=region_id,
                kind="bridge", evidence_refs=references, expected_gain=1.0, uncertainty=.8))
            coordinator.novelty[option_id] = 1.0
        return bridge

    def _transition_pod_state(self, horizon_root, target_zone):
        """Supersede open pod work and move every non-harvest pod node to a zone."""
        traversal = self.traversal
        pod = traversal.horizon_pod(horizon_root)
        members = {node["id"]: node for node in pod}
        harvest = {node_id for node_id, node in members.items()
                   if node.get("zone") in HARVEST_ZONES}
        for action in self.store.actions(("pending", "deferred", "waiting_external")):
            node_id = action["payload"].get("node_id")
            if node_id in members and node_id not in harvest:
                self.store.update(action["action_id"], "superseded")
        for node_id, node in members.items():
            if node_id in harvest:
                continue
            node["zone"] = target_zone
            if target_zone in SEALED_ZONES:
                node["horizon_ttl"] = 0
        return [node_id for node_id in members if node_id not in harvest]

    def _seal_horizon_pod(self, horizon_root, *, reason, rationale="", link_type="none",
                          target_zone="unmatched_horizon"):
        """Negative closure: seal the pod and append append-only negative memory."""
        traversal = self.traversal
        root = traversal.nodes.get(horizon_root)
        if not root:
            return None
        if target_zone not in SEALED_ZONES:
            target_zone = "unmatched_horizon"
        root_zone = root.get("zone")
        affected = self._transition_pod_state(horizon_root, target_zone)
        for node in traversal.horizon_pod(horizon_root):
            frozen = node.get("frozen_horizon_candidates")
            if frozen is not None:
                frozen.update({"neighbors": [], "links": [], "queries": [], "sources": [], "locked": True})
        hypothesis = dict(root.get("bridge_hypothesis") or {})
        entry = {"horizon_root": horizon_root, "source_node_id": hypothesis.get("source_node_id"),
                 "external_domain": hypothesis.get("external_domain"),
                 "query": hypothesis.get("isomorphism_claim") or hypothesis.get("external_domain"),
                 "rationale": rationale or reason, "link_type": link_type}
        if target_zone == "falsified_horizon":
            self.state.setdefault("negative_bridges", []).append(entry)
        else:
            fingerprint = f"{root.get('title') or ''} {hypothesis.get('isomorphism_claim') or hypothesis.get('external_domain') or ''}".strip()
            self.state.setdefault("probe_ledger", []).append({"fp": fingerprint})
        self.emit({"kind": ("bridge_falsified_and_sealed" if target_zone == "falsified_horizon"
                            else "bridge_unmatched_and_sealed"),
                   "horizon_root": horizon_root, "reason": reason,
                   "target_zone": target_zone, "nodes": affected})
        if root_zone in FENCED_ZONES:
            self.emit({"kind": "horizon_pod_sealed", "horizon_root": horizon_root,
                       "reason": reason, "target_zone": target_zone, "nodes": affected})
        # The cross-domain cooldown restarts from pod closure, never from the
        # exact step that closed it.
        traversal.data["last_leap_actions"] = int(self.state.get("actions_used", 0))
        return entry

    def _settle_empty_horizon_pod(self, horizon_root, *, exclude_action=None, resumed=False):
        """REQ-01: no first-hop pod may stay dangling once its search has completed.

        One bounded in-pod de-anchored retry is allowed; anything after that seals
        the pod as falsified and records negative memory.  Returns the retry action
        id when one is queued.
        """
        traversal = self.traversal
        root = traversal.nodes.get(horizon_root)
        if not root or root.get("zone") != "speculative_horizon":
            return None
        if traversal.horizon_read_count(horizon_root) > 0:
            return None
        members = {node["id"] for node in traversal.horizon_pod(horizon_root)}
        open_actions = []
        for action in self.store.actions(("pending", "deferred", "waiting_external")):
            if action["action_id"] == exclude_action:
                continue
            node = traversal.nodes.get(action["payload"].get("node_id"))
            if not node or node.get("zone") != "speculative_horizon":
                continue
            if node["id"] in members or node.get("horizon_root") == horizon_root:
                open_actions.append(action)
        if any(action["status"] in {"pending", "deferred", "waiting_external"}
               for action in open_actions):
            # A pod with any unresolved in-pod work is not empty yet.
            return None
        if int(root.get("empty_pod_retries", 0)) < 1:
            query = self._empty_pod_retry_query(root)
            if query:
                root["empty_pod_retries"] = 1
                provider_id = self.config["routes"][0]["id"]
                anchor = f"empty-pod-retry-{root['id']}"
                traversal.data["tasks"][anchor] = root["id"]
                action_id = traversal.search(
                    query, provider_id, "root", parent=anchor, title=query, relation="empty_pod_retry",
                    node_fields={"zone": "speculative_horizon", "horizon_root": horizon_root,
                                 "horizon_ttl": int(self.config.get("quarantine_ttl", 2)),
                                 "bridge_hypothesis": dict(root.get("bridge_hypothesis") or {})})
                self.emit({"kind": "empty_pod_retry_queued", "horizon_root": horizon_root,
                           "action_id": action_id, "query": query})
                return action_id
        return self._seal_horizon_pod(horizon_root, reason="no_relevant_external_evidence",
                                      target_zone="unmatched_horizon")

    def _empty_pod_retry_query(self, root):
        """One de-anchored, non-duplicate query for an empty pod (or ``None``)."""
        from .traversal import contains_forbidden_anchor, extract_forbidden_anchors
        anchors = extract_forbidden_anchors(self.config)
        frozen = root.get("frozen_horizon_candidates") or {}
        candidates = [*(frozen.get("neighbors") or []), *(frozen.get("queries") or [])]
        hypothesis = dict(root.get("bridge_hypothesis") or {})
        title = str(root.get("title") or "")
        for candidate in candidates:
            query = candidate.get("query") if isinstance(candidate, dict) else candidate
            query = str(query or "").strip()
            if not query or contains_forbidden_anchor(query, anchors):
                continue
            if query_identity(query) in self.traversal.data["queries"]:
                continue
            if outcome_blocked(candidate.get("title") if isinstance(candidate, dict) else title,
                               query, self.state):
                continue
            return query
        mechanism = str(hypothesis.get("structural_mechanism") or "").strip()
        domain = str(hypothesis.get("external_domain") or "").strip()
        for parts in ((domain, mechanism), (domain,), (mechanism,), (title,),
                      (hypothesis.get("isomorphism_claim"),)):
            query = " ".join(part for part in parts if part).strip()
            if not query or contains_forbidden_anchor(query, anchors):
                continue
            if query_identity(query) in self.traversal.data["queries"]:
                continue
            if outcome_blocked(title, query, self.state):
                continue
            return query
        return None

    def _promote_horizon_pod(self, horizon_root, link_type, source_node_id):
        """Positive closure: bridge the domain, thaw candidates and let foragers deepen.

        The territory mode is decided statically *before* thawing from the count
        of existing autonomous territories.  A surplus verified domain becomes a
        first-class ``reference_only`` territory: zero budget, no sub-agents, no
        resurrected work on resume.
        """
        from .traversal_boundary import record_bridge_verified
        traversal = self.traversal
        root = traversal.nodes[horizon_root]
        territories = traversal.data.setdefault("territories", {})
        max_territories = int(self.config.get("max_territories", 5))
        autonomous_total = sum(1 for record in territories.values()
                               if (record or {}).get("mode", "autonomous") == "autonomous")
        mode = "autonomous" if autonomous_total < max_territories else "reference_only"
        if mode == "autonomous":
            affected = []
            for node in traversal.horizon_pod(horizon_root):
                node["zone"] = "bridged_domain"
                node["horizon_ttl"] = None
                affected.append(node["id"])
        else:
            affected = self._transition_pod_state(horizon_root, "bridged_domain")
            for node in traversal.horizon_pod(horizon_root):
                if node.get("zone") == "bridged_domain":
                    node["horizon_ttl"] = None
        frozen = root.get("frozen_horizon_candidates") or {"neighbors": [], "links": []}
        thawed = list(frozen.get("neighbors") or [])
        provider_id = self.config["routes"][0]["id"]
        density = int(self.config.get("density", 3))
        thaw_limit = max(density, 5)
        anchor = f"bridge-thaw-{horizon_root}"
        traversal.data["tasks"][anchor] = horizon_root
        seeded = 0
        if mode == "autonomous":
            for neighbor in thawed:
                if seeded >= thaw_limit:
                    break
                query = str((neighbor or {}).get("query") or "").strip()
                if not query or query_identity(query) in traversal.data["queries"]:
                    continue
                traversal.search(query, provider_id, "root", parent=anchor,
                                 title=(neighbor or {}).get("title"), relevance=(neighbor or {}).get("relevance"),
                                 relation="bridged_thaw", node_fields={"zone": "bridged_domain"})
                seeded += 1
        root["frozen_horizon_candidates"] = {"neighbors": [], "links": [], "queries": [], "sources": [],
                                             "locked": False, "thawed": seeded}
        if source_node_id and source_node_id in traversal.nodes:
            edge = {"from": source_node_id, "to": horizon_root, "kind": "verified_bridge",
                    "link_type": link_type}
            if edge not in traversal.data["edges"]:
                traversal.data["edges"].append(edge)
                traversal._topology_sig = None
                traversal._distances()
        region_id = self._territory_region(horizon_root)
        traversal.ensure_territory(
            horizon_root, region_id=region_id,
            label=str((root.get("bridge_hypothesis") or {}).get("external_domain")
                      or root.get("title") or ""),
            link_type=link_type, source_node_id=source_node_id,
            mode=mode,
            action_budget=(int(self.config.get("territory_action_budget", 24))
                           if mode == "autonomous" else 0))
        traversal.deposit_reward(horizon_root, 1.2)
        record_bridge_verified(self, horizon_root)
        self.emit({"kind": "bridge_verified", "horizon_root": horizon_root,
                   "source_node_id": source_node_id, "link_type": link_type,
                   "mode": mode, "nodes": affected, "thawed_queries": seeded})
        self.emit({"kind": "secondary_domain_activated", "horizon_root": horizon_root,
                   "mode": mode, "nodes": affected, "thawed_queries": seeded,
                   "territory_agents": (traversal.data.get("territories", {}).get(horizon_root) or {}).get("agents", [])})
        # The pod closed: start the next cadence cooldown window from here.
        traversal.data["last_leap_actions"] = int(self.state.get("actions_used", 0))
        # The pod may already hold relevant read evidence: screen it for lateral links.
        self._screen_lateral_candidates(horizon_root)
        return seeded

    def _territory_region(self, horizon_root):
        slug = hashlib.sha256(("bridge:" + horizon_root).encode()).hexdigest()[:10]
        region_id = f"bridged-{slug}"
        return region_id if region_id in self.coordinator.regions else None

    def _maybe_queue_bridge(self, horizon_root):
        """After the pod finishes reading, queue one K<=3 branch-unique verification."""
        traversal = self.traversal
        root = traversal.nodes.get(horizon_root)
        if not root or root.get("zone") != "speculative_horizon":
            return None
        if not traversal.horizon_pod_complete(horizon_root):
            return None
        if any(item["kind"] == "verify_bridge" and item["payload"].get("horizon_root") == horizon_root
               for item in self.store.actions(("pending", "deferred", "waiting_external", "completed", "failed"))):
            return None
        hypothesis = dict(root.get("bridge_hypothesis") or {})
        horizon = traversal.horizon_evidence(horizon_root)
        if not horizon:
            return self._seal_horizon_pod(horizon_root, reason="no_relevant_external_evidence",
                                          target_zone="unmatched_horizon")
        horizon_works = {record["work_id"] for record in horizon}
        horizon = horizon[0]
        launch = hypothesis.get("launch_node") or {}
        launch_node = traversal.nodes.get(launch.get("node_id")) if launch.get("node_id") else None
        launch_branch = (launch_node or {}).get("branch") or launch.get("branch")
        launch_title = (launch_node or {}).get("title") or launch.get("title") or ""
        # Origin pool: territory evidence for a bridged launch, else core witnesses.
        pool = []
        if launch_node is not None and launch_node.get("zone") == "bridged_domain":
            territory_id = launch_node.get("territory_id")
            pool = list(traversal.territory_evidence(territory_id)) if territory_id else []
        else:
            for uri, review in self.state["reviews"].items():
                if not is_structural_witness(review):
                    continue
                if traversal.review_zone(uri, review) != "core":
                    continue
                node = traversal.resolve_review_node(uri, review)
                if node is None:
                    continue
                pool.append(traversal._evidence_record(node, uri, review))
        by_work = {}
        for record in pool:
            work_id = record.get("work_id")
            if not work_id or work_id in horizon_works:
                continue
            previous = by_work.get(work_id)
            if previous is None or float(record.get("relevance") or 0) > float(previous.get("relevance") or 0):
                by_work[work_id] = record
        if not by_work:
            self.emit({"kind": "bridge_source_anchor_missing", "horizon_root": horizon_root,
                       "reason": "a distinct structural-witness origin work with a saved read_ref is required"})
            return None
        core_witness = hypothesis.get("core_witness") or {}
        witness_excerpt = ""
        if core_witness and core_witness.get("url"):
            witness_excerpt = self.state["reviews"].get(core_witness["url"], {}).get("source_excerpt", "")
        query_tokens = structural_tokens(
            f"{launch_title} {witness_excerpt} {hypothesis.get('isomorphism_claim') or ''}")
        idf = traversal.corpus_idf()

        def branch_of(record):
            review = self.state["reviews"].get(record.get("url"), {})
            node = traversal.resolve_review_node(record.get("url"), review)
            return (node or {}).get("branch")

        def base_score(record):
            work_id = record.get("work_id")
            score = 0.0
            if core_witness and work_id == core_witness.get("work_id"):
                score += 0.6
            if branch_of(record) == launch_branch:
                score += 0.3
            score += cosine_idf(
                structural_tokens(f"{record.get('title') or ''} {record.get('excerpt') or ''}"),
                query_tokens, idf.idf)
            score += 0.05 * float(record.get("relevance") or 0.0)
            return score

        ranked = sorted(by_work.values(),
                        key=lambda record: (-base_score(record),
                                            hashlib.sha256(str(record.get("work_id")).encode()).hexdigest()))
        shortlist, used_branches = [], set()
        for record in ranked:
            branch = branch_of(record)
            if branch in used_branches:
                continue
            used_branches.add(branch)
            shortlist.append(record)
            if len(shortlist) == 3:
                break
        if len(shortlist) < 3:
            for record in ranked:
                if record in shortlist:
                    continue
                shortlist.append(record)
                if len(shortlist) == 3:
                    break
        candidate_urls = [record["url"] for record in shortlist]
        slug = hashlib.sha256(("bridge:" + horizon_root).encode()).hexdigest()[:10]
        region_id, option_id = f"bridged-{slug}", f"bridge-{slug}"
        label = str(hypothesis.get("external_domain") or horizon["url"])
        bridge = self._register_bridge_structures(region_id, label, option_id,
                                                 [*candidate_urls, horizon["url"]])
        effect_id = bridge.proposal_id
        self.state["effects"][effect_id] = {"status": "awaiting_result",
                                            "before_options": list(self.ledger.options)}
        payload = {"node_id": horizon_root, "option_id": option_id, "proposal_id": effect_id,
                   "horizon_root": horizon_root, "region_id": region_id,
                   "source_node_id": hypothesis.get("source_node_id"),
                   "launch_node_id": launch.get("node_id"),
                   "bridge_hypothesis": hypothesis,
                   "external_domain": hypothesis.get("external_domain"),
                   "query": hypothesis.get("isomorphism_claim"),
                   "core_candidates": shortlist, "core_evidence": shortlist[0],
                   "horizon_evidence": horizon}
        action_id = self.store.enqueue("verify_bridge", payload, priority=2.0,
                                       identity=[horizon_root, "verify_bridge"])
        traversal.bind(action_id, horizon_root)
        self.emit({"kind": "bridge_verification_queued", "horizon_root": horizon_root,
                   "action_id": action_id, "region_id": region_id,
                   "core_works": [record["work_id"] for record in shortlist],
                   "horizon_work": horizon["work_id"]})
        return action_id

    def _sweep_unverified_pods(self):
        """Re-attempt pod closure after any read: core evidence may have arrived later."""
        if not self.traversal:
            return []
        queued = []
        for node in list(self.traversal.nodes.values()):
            if node.get("zone") == "speculative_horizon" and node.get("horizon_root") == node["id"]:
                action_id = self._maybe_queue_bridge(node["id"])
                if action_id:
                    queued.append(action_id)
        return queued

    @staticmethod
    def _normalized_scores(scores):
        """Validate the four v4.1 score dimensions, normalizing v3 key aliases."""
        if not isinstance(scores, dict):
            raise ValueError("bridge verification requires four-dimensional scores")
        legacy_aliases = {
            "structural_form": "mechanism_correspondence",
            "operator_correspondence": "mechanism_correspondence",
            "invariant_conservation": "invariant_preservation",
            "transferability": "transfer_feasibility",
            "evidence_grounding": "evidence_grounding",
        }
        cleaned = {}
        for key, value in scores.items():
            name = str(key)
            name = name if name in SCORE_KEYS else legacy_aliases.get(name, name)
            if name not in SCORE_KEYS:
                continue
            if type(value) not in {int, float} or not 0 <= value <= 1:
                raise ValueError("bridge scores must be numbers between 0 and 1")
            cleaned[name] = float(value)
        if not cleaned:
            raise ValueError("bridge verification requires four-dimensional scores")
        if not all(key in cleaned for key in SCORE_KEYS):
            # Legacy v3 verdicts carried four differently named dimensions.
            if len(scores) < 4:
                raise ValueError("bridge verification requires four-dimensional scores")
            fallback = sum(cleaned.values()) / len(cleaned)
            for key in SCORE_KEYS:
                cleaned.setdefault(key, fallback)
        return {key: cleaned[key] for key in SCORE_KEYS}

    @staticmethod
    def _refutation_grounded(span, candidates, horizon):
        """A refutation is grounded when its verbatim span occurs in ANY
        supplied candidate excerpt (K=3 judges may quote candidate 2/3) or in
        the horizon excerpt.  A single dict is accepted for legacy callers."""
        from .campaign import normalize_text
        if count_distinct_non_function_tokens(span or "") < 3:
            return False
        normalized = normalize_text(span or "")
        if not normalized:
            return False
        if isinstance(candidates, dict):
            candidates = [candidates]
        excerpts = [normalize_text((horizon or {}).get("excerpt", ""))]
        excerpts.extend(normalize_text((candidate or {}).get("excerpt", ""))
                        for candidate in (candidates or []))
        return any(normalized in excerpt for excerpt in excerpts if excerpt)

    def _verify_legacy_bridge(self, action, response):
        """Legacy research-mode bridge: two grounded independent reviews, no traversal anchors."""
        if type(response.get("verified")) is not bool or not response.get("rationale"):
            raise ValueError("bridge verification requires a verdict and rationale")
        refs = response.get("evidence_refs", [])
        read_refs = response.get("read_refs", [])
        if len(refs) != len(read_refs):
            raise ValueError("bridge references require matching reading receipts")
        groups = set()
        for uri, path in zip(refs, read_refs):
            uri = canonicalize_reference(uri)
            reviewed = self.state["reviews"].get(uri)
            if not reviewed or reviewed["decision"] != "relevant" or reviewed["read_ref"] != path:
                raise ValueError("bridge evidence must have an applied relevant content review")
            self._validated_review(uri, reviewed)
            groups.add(reviewed.get("work_id") or uri)
        if response["verified"] and len(groups) < 2:
            raise ValueError("bridge requires at least two independent work groups")
        option = self.ledger.options[action["payload"]["option_id"]]
        agent = next(iter(self.coordinator.agents.values()))
        self.coordinator.move(agent.agent_id, option)
        observed = Observation(response["verified"], [], .9 if response["verified"] else 0,
            notes=response["rationale"], connected_component=option.bridge_to, evidence_refs=refs)
        self._replace_observation(option, observed, agent.agent_id)
        self.coordinator.observe(agent.agent_id, observed)
        self.state["effects"][action["payload"]["proposal_id"]]["status"] = (
            "effective" if response["verified"] else "accepted_no_effect")
        self.emit({"kind": "bridge_option_settled", "option_id": option.option_id,
                   "status": self.ledger.status[option.option_id], "reason": response["rationale"]})
        return {"selected_core_index": None}

    def _verify_bridge(self, action, response):
        if action["payload"].get("bridge_scope") == "lateral":
            return self._verify_lateral_bridge(action, response)
        payload = action["payload"]
        candidates = list(payload.get("core_candidates") or [])
        if not candidates and payload.get("core_evidence"):
            # Legacy v3 payload loaded from an old checkpoint.
            candidates = [payload["core_evidence"]]
        if self.traversal is None or (not payload.get("horizon_root") and not candidates):
            return self._verify_legacy_bridge(action, response)
        if type(response.get("verified")) is not bool or not response.get("rationale"):
            raise ValueError("bridge verification requires a verdict and rationale")
        horizon = payload.get("horizon_evidence") or {}
        if not candidates or not horizon.get("url") or not horizon.get("read_ref"):
            raise ValueError("bridge verification requires at least one core candidate and a horizon receipt")
        raw_index = response.get("selected_core_index")
        if raw_index is None:
            selected_index = 0
        elif type(raw_index) is not int:
            raise ValueError("selected_core_index must be an integer")
        elif raw_index == 0:
            # 0 is the lateral marker; a domain judge is prompted with 1..K.
            # Keep the first candidate as the tolerant legacy default.
            selected_index = 0
        elif 1 <= raw_index <= len(candidates):
            selected_index = raw_index - 1
        else:
            raise ValueError("selected_core_index is outside the supplied core candidates")
        chosen_core = candidates[selected_index]
        refs = response.get("evidence_refs", [])
        read_refs = response.get("read_refs", [])
        groups = set()
        zones = []
        if len(refs) != len(read_refs):
            raise ValueError("bridge references require matching reading receipts")
        expected_urls = {canonicalize_reference(chosen_core["url"]), canonicalize_reference(horizon["url"])}
        actual_urls = [canonicalize_reference(str(uri)) for uri in refs]
        expected_paths = {str(chosen_core["read_ref"]), str(horizon["read_ref"])}
        if (len(actual_urls) != len(set(actual_urls)) or set(actual_urls) != expected_urls
                or len(read_refs) != len(set(read_refs)) or set(map(str, read_refs)) != expected_paths):
            raise ValueError("bridge evidence_refs/read_refs must match the selected core candidate and horizon")
        for uri, path in zip(refs, read_refs):
            uri = canonicalize_reference(uri)
            reviewed = self.state["reviews"].get(uri)
            if not reviewed or reviewed["decision"] != "relevant" or reviewed["read_ref"] != path:
                raise ValueError("bridge evidence must have an applied relevant content review")
            self._validated_review(uri, reviewed)
            groups.add(reviewed.get("work_id") or uri)
            zones.append((self.traversal.review_zone(uri, reviewed),
                          self.traversal.review_horizon_root(uri, reviewed)))
        if response["verified"] and len(groups) < 2:
            raise ValueError("bridge requires at least two independent work groups")
        horizon_root = payload.get("horizon_root")
        link_type = normalize_link_type(response.get("intrinsic_link_type") or "none")
        scores = self._normalized_scores(response.get("scores"))
        failure_mode = str(response.get("failure_mode") or "none").strip().lower()
        if response["verified"]:
            failure_mode = "none"
        elif failure_mode not in {"none", "unsupported", "refuted"}:
            failure_mode = "unsupported"
        elif failure_mode == "none":
            failure_mode = "unsupported"
        refutation_span = str(response.get("refutation_span") or "")
        if horizon_root and response["verified"]:
            core_refs = [zone for zone, _ in zones if zone in HARVEST_ZONES]
            horizon_refs = [(zone, root) for zone, root in zones
                            if zone in FENCED_ZONES and root == horizon_root]
            if not core_refs or not horizon_refs:
                raise ValueError("bridge verification requires one origin and one quarantined horizon work")
        option = self.ledger.options[payload["option_id"]]
        agent = next(iter(self.coordinator.agents.values()))
        self.coordinator.move(agent.agent_id, option)
        observed = Observation(response["verified"], [], .9 if response["verified"] else 0,
            notes=response["rationale"], connected_component=option.bridge_to, evidence_refs=refs)
        self._replace_observation(option, observed, agent.agent_id)
        self.coordinator.observe(agent.agent_id, observed)
        self.state["effects"][payload["proposal_id"]]["status"] = "effective" if response["verified"] else "accepted_no_effect"
        self.emit({"kind": "bridge_option_settled", "option_id": option.option_id,
                   "status": self.ledger.status[option.option_id], "reason": response["rationale"],
                   "selected_core_index": selected_index, "scores": scores,
                   "failure_mode": failure_mode})
        if horizon_root:
            if response["verified"]:
                self._promote_horizon_pod(horizon_root, link_type, payload.get("source_node_id"))
            else:
                refuted = (failure_mode == "refuted"
                           and self._refutation_grounded(refutation_span, candidates, horizon))
                self._seal_horizon_pod(
                    horizon_root,
                    reason=("verbatim_refutation" if refuted else "unmatched_by_dual_anchor_verification"),
                    rationale=response["rationale"], link_type=link_type,
                    target_zone="falsified_horizon" if refuted else "unmatched_horizon")
        return {"selected_core_index": selected_index, "failure_mode": failure_mode,
                "scores": scores}

    def _lateral_right_candidates(self, territory_id):
        """At most one IDF-cosine territory partner and one non-origin core branch."""
        traversal = self.traversal
        territories = traversal.data.get("territories") or {}
        left_records = traversal.territory_evidence(territory_id)
        if not left_records:
            return []
        idf = traversal.corpus_idf()

        def vector(record):
            return structural_tokens(f"{record.get('title') or ''} {record.get('excerpt') or ''}")

        def best_pair(right_records):
            best = None
            for left in left_records[:5]:
                for right in right_records[:5]:
                    score = cosine_idf(vector(left), vector(right), idf.idf)
                    key = (score, float(left.get("relevance") or 0),
                           float(right.get("relevance") or 0),
                           str(left.get("work_id")), str(right.get("work_id")))
                    if best is None or key > best[0]:
                        best = (key, left, right)
            return best

        territory_options = []
        for other_id in sorted(territories):
            if other_id == territory_id:
                continue
            record = territories.get(other_id) or {}
            if record.get("status") not in {None, "active", "budget_exhausted", "saturated",
                                            "reference_archived"}:
                continue
            right_records = traversal.territory_evidence(other_id)
            pair = best_pair(right_records) if right_records else None
            if pair is not None:
                territory_options.append((pair[0][0], other_id, pair))
        territory_options.sort(reverse=True)
        candidates = []
        if territory_options:
            _, other_id, (_, left, right) = territory_options[0]
            candidates.append({"kind": "territory", "id": other_id,
                               "left": left, "right": right,
                               "left_node_id": left["node_id"],
                               "right_node_id": right["node_id"],
                               "left_side": territory_id, "right_side": other_id})
        origin_branch = (territories.get(territory_id) or {}).get("origin_branch")
        protected = {origin_branch, "origin", "", None}
        branches = {node.get("branch") for node in traversal.nodes.values()
                    if node.get("branch") not in protected and node.get("zone", "core") == "core"}
        branch_options = []
        for branch in branches:
            evidence = traversal.core_branch_evidence(branch, min_relevance=.80)
            pair = best_pair(evidence) if evidence else None
            if pair is not None:
                branch_options.append((pair[0][0], str(branch), pair))
        branch_options.sort(reverse=True)
        if branch_options:
            _, branch, (_, left, right) = branch_options[0]
            candidates.append({"kind": "core_branch", "id": branch,
                               "left": left, "right": right,
                               "left_node_id": left["node_id"],
                               "right_node_id": right["node_id"],
                               "left_side": territory_id, "right_side": branch})
        return candidates

    def _screen_lateral_candidates(self, territory_id):
        """Stage one: enqueue every not-yet-checked Top-1 pair for a real audit."""
        traversal = self.traversal
        if not territory_id or territory_id not in (traversal.data.get("territories") or {}):
            return []
        checked = set(traversal.data.setdefault("checked_lateral_pairs", []))
        enqueued = []
        for candidate in self._lateral_right_candidates(territory_id):
            left, right = candidate["left"], candidate["right"]
            pair_key = "|".join(sorted([f"{left['work_id']}@{left['url']}",
                                        f"{right['work_id']}@{right['url']}"]))
            if pair_key in checked:
                continue
            checked.add(pair_key)
            traversal.data["checked_lateral_pairs"] = sorted(checked)
            overlap = traversal.mechanism_overlap(left, right)
            action_id = self._queue_lateral_bridge(territory_id, candidate, overlap)
            if action_id:
                enqueued.append(action_id)
        return enqueued

    def _queue_lateral_bridge(self, territory_id, candidate, overlap):
        traversal = self.traversal
        max_territories = int(self.config.get("max_territories", 5))
        lateral_limit = 2 * max(1, max_territories)
        used = int(self.state.get("lateral_audits_used", 0))
        if used >= lateral_limit:
            self.emit({"kind": "lateral_audit_budget_reached", "territory_id": territory_id,
                       "lateral_audits_used": used, "lateral_audit_budget": lateral_limit})
            return None
        left, right = candidate["left"], candidate["right"]
        slug = hashlib.sha256(("lateral:" + candidate["kind"] + ":"
                               + candidate["left_side"] + ":" + candidate["right_side"]).encode()).hexdigest()[:10]
        region_id, option_id = f"lateral-{slug}", f"lateral-bridge-{slug}"
        label = f"lateral {candidate['left_side']} <-> {candidate['right_side']}"
        bridge = self._register_bridge_structures(region_id, label, option_id,
                                                 [left["url"], right["url"]])
        effect_id = bridge.proposal_id
        self.state["effects"][effect_id] = {"status": "awaiting_result",
                                            "before_options": list(self.ledger.options)}
        self.state["lateral_audits_used"] = used + 1
        hypothesis = {"left_side": candidate["left_side"], "right_side": candidate["right_side"],
                      "pair_kind": candidate["kind"], "shared_mechanism_words": overlap,
                      "left_title": left.get("title"), "right_title": right.get("title")}
        payload = {"node_id": candidate["left_node_id"], "option_id": option_id,
                   "proposal_id": effect_id, "region_id": region_id,
                   "bridge_scope": "lateral", "pair_kind": candidate["kind"],
                   "lateral_audit": True,
                   "left_side": candidate["left_side"], "right_side": candidate["right_side"],
                   "left_node_id": candidate["left_node_id"], "right_node_id": candidate["right_node_id"],
                   "bridge_hypothesis": hypothesis,
                   "core_candidates": [left], "core_evidence": left,
                   "horizon_evidence": right,
                   "shared_mechanism_words": overlap}
        action_id = self.store.enqueue("verify_bridge", payload, priority=2.0,
                                       identity=["lateral", candidate["kind"],
                                                 candidate["left_side"], candidate["right_side"]])
        traversal.bind(action_id, candidate["left_node_id"])
        self.emit({"kind": "lateral_bridge_queued", "territory_id": territory_id,
                   "partner": candidate["right_side"], "pair_kind": candidate["kind"],
                   "action_id": action_id, "shared_mechanism_words": overlap,
                   "lateral_audits_used": self.state["lateral_audits_used"]})
        return action_id

    def _verify_lateral_bridge(self, action, response):
        """Stage two: honest verdict; never seal an established domain."""
        if type(response.get("verified")) is not bool or not response.get("rationale"):
            raise ValueError("lateral bridge verification requires a verdict and rationale")
        payload = action["payload"]
        left = (payload.get("core_candidates") or [payload.get("core_evidence") or {}])[0]
        right = payload.get("horizon_evidence") or {}
        if response.get("selected_core_index") not in {None, 0}:
            raise ValueError("lateral bridge must select core candidate index 0")
        refs = response.get("evidence_refs", [])
        read_refs = response.get("read_refs", [])
        if len(refs) != len(read_refs):
            raise ValueError("lateral bridge references require matching reading receipts")
        expected_urls = {canonicalize_reference(str(left.get("url"))), canonicalize_reference(str(right.get("url")))}
        actual_urls = [canonicalize_reference(str(uri)) for uri in refs]
        expected_paths = {str(left.get("read_ref")), str(right.get("read_ref"))}
        if (len(actual_urls) != len(set(actual_urls)) or set(actual_urls) != expected_urls
                or len(read_refs) != len(set(read_refs)) or set(map(str, read_refs)) != expected_paths):
            raise ValueError("lateral bridge evidence must match both supplied anchors")
        groups = set()
        for uri, path in zip(refs, read_refs):
            uri = canonicalize_reference(uri)
            reviewed = self.state["reviews"].get(uri)
            if not reviewed or reviewed["decision"] != "relevant" or reviewed["read_ref"] != path:
                raise ValueError("lateral bridge evidence must have an applied relevant content review")
            self._validated_review(uri, reviewed)
            groups.add(reviewed.get("work_id") or uri)
        if response["verified"] and len(groups) < 2:
            raise ValueError("lateral bridge requires at least two independent work groups")
        link_type = normalize_link_type(response.get("intrinsic_link_type") or "none")
        scores = self._normalized_scores(response.get("scores"))
        traversal = self.traversal
        left_id, right_id = payload.get("left_node_id"), payload.get("right_node_id")
        option = self.ledger.options[payload["option_id"]]
        agent = next(iter(self.coordinator.agents.values()))
        self.coordinator.move(agent.agent_id, option)
        observed = Observation(response["verified"], [], .9 if response["verified"] else 0,
            notes=response["rationale"], connected_component=option.bridge_to, evidence_refs=refs)
        self._replace_observation(option, observed, agent.agent_id)
        self.coordinator.observe(agent.agent_id, observed)
        self.state["effects"][payload["proposal_id"]]["status"] = (
            "effective" if response["verified"] else "accepted_no_effect")
        entry = {"left_side": payload.get("left_side"), "right_side": payload.get("right_side"),
                 "pair_kind": payload.get("pair_kind"), "left_node_id": left_id,
                 "right_node_id": right_id, "rationale": response["rationale"],
                 "link_type": link_type, "scores": scores,
                 "shared_mechanism_words": payload.get("shared_mechanism_words") or []}
        if response["verified"]:
            edge = {"from": left_id, "to": right_id, "kind": "verified_lateral_bridge",
                    "link_type": link_type}
            if edge not in traversal.data["edges"]:
                traversal.data["edges"].append(edge)
                traversal._topology_sig = None
                traversal._distances()
            traversal.data.setdefault("lateral_bridges", []).append(entry)
            for node_id in (left_id, right_id):
                if node_id in traversal.nodes:
                    traversal.deposit_reward(node_id, .6)
            self.emit({"kind": "lateral_bridge_verified", "left_node_id": left_id,
                       "right_node_id": right_id, "link_type": link_type,
                       "rationale": response["rationale"]})
        else:
            self.state.setdefault("negative_lateral_bridges", []).append(entry)
            self.emit({"kind": "lateral_bridge_rejected", "left_node_id": left_id,
                       "right_node_id": right_id, "link_type": link_type,
                       "rationale": response["rationale"],
                       "reason": "no intrinsic cross-domain link was proven; both domains stay independent"})
        return {"selected_core_index": 0, "scores": scores}

    def _challenge_result(self, action, response):
        stance = response.get("stance")
        if stance not in {"support", "oppose", "inconclusive"}:
            raise ValueError("challenge stance must be support, oppose or inconclusive")
        if stance == "inconclusive" and not response.get("review"):
            if not response.get("rationale"):
                raise ValueError("inconclusive challenge needs a rationale")
            return
        source = response["source"]
        uri = canonicalize_reference(source["url"])
        self._link(action["payload"]["source_url"], {**source, "relation": "challenge_evidence"}, action["action_id"], "root")
        review = self._validated_review(uri, response["review"])
        group = review.get("work_id") or uri
        if group in action["payload"]["exclude_groups"]:
            raise ValueError("challenge must use independent source evidence")
        claim = self.state["claims"][action["payload"]["claim_id"]]
        if review["decision"] == "relevant" and stance != "inconclusive":
            key = "supports" if stance == "support" else "opposes"
            claim[key].append({"url": uri, "group": group, "read_ref": review["read_ref"],
                               "read_hash": review["read_hash"]})
        self._claim_status()
        self.emit({"kind": "claim_challenged", "claim_id": claim["id"], "stance": stance,
                   "reason": review["rationale"]})

    def _assert_not_finalized(self):
        if self.state.get("finalized"):
            raise ValueError("campaign is finalized; call resume_finalized before further actions")

    def control(self, *, paused=None, budgets=None, retry_action_id=None, parameters=None):
        self._assert_not_finalized()
        with self.store.transaction():
            if paused is not None:
                if type(paused) is not bool:
                    raise ValueError("paused must be boolean")
                self.state["paused"] = bool(paused)
            if budgets:
                from dataclasses import replace
                allowed = {"request_budget", "read_budget", "plan_budget", "challenge_budget", "review_budget", "tool_budget", "expansion_budget"}
                if not set(budgets) <= allowed or any(type(value) is not int or value < 1 for value in budgets.values()):
                    raise ValueError("budgets must be positive integer limits")
                self.config.update(budgets)
                self.store.put("config", self.config)
                self.coordinator.budget.policy = replace(
                    self.coordinator.budget.policy,
                    request_budget=self.config.get("request_budget", self.coordinator.budget.policy.request_budget),
                    review_budget=self.config.get("review_budget", self.coordinator.budget.policy.review_budget),
                )
            if parameters:
                from .traversal import validate_parameters
                allowed = {"step_size", "density", "precision", "pheromone_strength", "evaporation",
                           "ai_search_decisions", "continuous_traversal", "quarantine_ttl",
                           "stagnation_leap_patience", "stagnation_dup_ratio", "lineage_momentum",
                           "branch_hysteresis", "transient_seed_retries"}
                if not self.traversal or not set(parameters) <= allowed:
                    raise ValueError("parameters require a traversal campaign and known traversal keys")
                if "ai_search_decisions" in parameters and type(parameters["ai_search_decisions"]) is not bool:
                    raise ValueError("ai_search_decisions must be boolean")
                validate_parameters({**self.config, **parameters})
                if "evaporation" in parameters:
                    for node in self.traversal.nodes.values():
                        node["pheromone"] = self.traversal.local_trail(node)
                        node["marked_at"] = self.traversal.data["tick"]
                        node["reward_trail"] = self.traversal.local_reward_trail(node)
                        node["reward_marked_at"] = self.traversal.data["tick"]
                self.config.update(parameters)
                if parameters.get("continuous_traversal") and not self.traversal.data.get("search_completed_migrated"):
                    for action in self.store.actions(("completed",)):
                        node = self.traversal.nodes.get(action["payload"].get("node_id"))
                        if action["kind"] == "search" and node and action["action_id"] not in self.state.get("memory_replays", {}):
                            node["search_completed"] = True
                    self.traversal.data["search_completed_migrated"] = True
                if parameters.get("ai_search_decisions"):
                    for uri, review in self.state["reviews"].items():
                        if review.get("decision") == "relevant" and review.get("work_id") and not self.traversal.paper_for_url(uri):
                            self.traversal.group_paper({"work_id": review["work_id"], "urls": [uri],
                                "preferred_url": uri, "reason": "Reuse the paper identity from the saved AI reading judgment"})
                self.store.put("config", self.config)
            if retry_action_id:
                failed = next((action for action in self.store.actions(("failed",))
                               if action["action_id"] == retry_action_id), None)
                if failed is None:
                    raise ValueError("retry requires a failed action ID")
                active = [action for action in self.store.actions(("pending", "waiting_external", "deferred"))
                          if action["payload"].get("retry_of") == retry_action_id]
                if not active:
                    root_id = failed["payload"].get("retry_root", retry_action_id)
                    retries = [item for item in self.store.actions()
                               if item["payload"].get("retry_root", item["payload"].get("retry_of")) == root_id]
                    attempt = len(retries) + 1
                    if attempt > self.config.get("retry_limit", 3):
                        raise ValueError("retry limit reached")
                    payload = {**failed["payload"], "retry_of": retry_action_id, "retry_root": root_id}
                    self.store.enqueue(failed["kind"], payload, identity=[retry_action_id, "retry", attempt])
                    self.store.db.execute("UPDATE actions SET attempts=? WHERE action_id=?", (attempt, retry_action_id))
            self.emit({"kind": "workflow_control_changed", "paused": self.state["paused"], "budgets": budgets,
                       "parameters": parameters})
            self.commit()
        return self.export()

    def export(self, *, include_trace: bool = True):
        if self.memory and self.memory_summary is None:
            self.memory_summary = self.memory.status()
        self._project_checkpoint(self.store.get("checkpoint"))
        write(self.directory / "campaign.json", self.config)
        write(self.directory / "reviews.json", self.state["reviews"])
        if include_trace:
            frames = self.store.frames(self.config.get("trace_limit", 1000))
            trace = {"schema_version": "3", "run_id": self.directory.name,
                "source_mode": self.config.get("source_mode", "real"), "frames": frames,
                "first_seq": frames[0]["seq"] if frames else None,
                "history_store": "workflow.sqlite3"}
            write(self.directory / "trace.json", trace)
        sources = [{**source, "review": self.state["reviews"].get(uri)}
                   for uri, source in self.state["sources"].items()]
        write(self.directory / "sources.json", sources)
        pending = []
        for action in self.store.actions(("waiting_external",)):
            request_file = self.mailbox._path("requests", action["action_id"])
            request = json.loads(request_file.read_text(encoding="utf-8")) if request_file.is_file() else self.request(action)
            pending.append({**request, "request_file": str(request_file),
                "response_file": str(self.mailbox._path("responses", action["action_id"]))})
        harvest_reviews = {}
        harvest_states = {}
        for uri, review in self.state["reviews"].items():
            if self.traversal:
                zone = self.traversal.review_zone(uri, review)
                mode = self.traversal.review_territory_mode(uri, review)
            else:
                zone, mode = review.get("zone", "core"), None
            state_label = harvest_state(review, zone, mode)
            harvest_states[uri] = state_label
            if zone in HARVEST_ZONES:
                harvest_reviews[uri] = review
        summary = {"run_id": self.directory.name, "goal": self.config["goal"],
            "mode": "active", "source_mode": self.config.get("source_mode", "real"),
            "strategy": self.config.get("strategy", "research"),
            "stop_reason": self.state["stop_reason"], "pending_requests": pending,
            "requests_used": self.state["usage"].get("search", 0),
            "budget": self.coordinator.budget.to_dict(), "source_urls": len(sources),
            "source_hits": len(self.ledger.evidence.hits), "content_reviews": len(self.state["reviews"]),
            "relevant_reviews": sum(review["decision"] == "relevant" for review in harvest_reviews.values()),
            "bridged_reviews": sum(review["decision"] == "relevant"
                                   and harvest_states.get(uri) in {"harvested_territory", "verified_reference"}
                                   for uri, review in self.state["reviews"].items()),
            "quarantined_reviews": sum(label in {"quarantined_witness", "unmatched_witness", "falsified_witness"}
                                       for label in harvest_states.values()),
            "evaluation_counts": dict(Counter(review.get("evaluation_status", "not_evaluated")
                                               for review in self.state["reviews"].values())),
            "relevant_entities": len({review.get("work_id") or uri for uri, review in harvest_reviews.items()
                                      if review["decision"] == "relevant"}),
            "tokens": self.state["tokens"], "workflow": self.status(),
            "cost_note": "宿主未报告的费用与 token 保持未知。动作预算与宿主工具调用分别登记。",
            "query_history": [{**action["payload"], "action_id": action["action_id"], "status": action["status"]}
                              for action in self.store.actions() if action["kind"] == "search"],
            "report": {"coverage": len(self.ledger.covered_obligations()) / len(self.ledger.goal.obligations),
                       "evidence_stats": self.ledger.evidence.stats(),
                       "domain_version": self.coordinator.domain_version,
                       "grammar_version": self.coordinator.grammar_registry.current.version}}
        if self.traversal:
            graph = summary["workflow"]["traversal"]
            summary["report"].update({"coverage": graph["visited"] / graph["discovered"],
                "coverage_label": "已发现图的访问比例",
                "zone_counts": graph["zone_counts"],
                "horizon_pods": graph["horizon_pods"],
                "negative_bridges": len(self.state.get("negative_bridges", [])),
                "core_bridged_evidence": {
                    zone: sum(1 for uri, review in self.state["reviews"].items()
                              if self.traversal.review_zone(uri, review) == zone
                              and review["decision"] == "relevant")
                    for zone in ("core", "bridged_domain")}})
        write(self.directory / "summary.json", summary)
        write(self.directory / "actions.json", self.store.actions())
        if self.traversal:
            write(self.directory / "traversal.json", {**self.traversal.data, "metrics": self.traversal.status()})
            (self.directory / "report.md").write_text(self.traversal.report(sources), encoding="utf-8")
            return summary
        label = "真实搜索" if self.config.get("source_mode", "real") == "real" else "离线夹具"
        lines = [f"# {self.directory.name} {label}与主动工作流", "", self.config["goal"], "",
            f"当前停止状态为 {summary['stop_reason']}。运行到第 {self.state['epoch']} 个 epoch。",
            f"已执行 {self.state['actions_used']} 个动作，来源 {len(sources)} 个，内容判定 {summary['content_reviews']} 个。",
            f"动作分布为 {encoded(self.state['usage'])}。", summary["cost_note"], "",
            f"已报告宿主工具调用 {self.state['tool_calls_used']} 次，累计上限 {self.config.get('tool_budget', 64)} 次。",
            f"当前来源评估状态为 {encoded(summary['evaluation_counts'])}。",
            f"导入的历史用量为 {encoded(self.state.get('imported_usage', {}))}。", "",
            "## 主动扩域与决策", "",
            f"域版本 {self.coordinator.domain_version}，语法版本 {self.coordinator.grammar_registry.current.version}。",
            f"待办状态为 {encoded(self.store.counts())}。", ""]
        for proposal_id, effect in self.state["effects"].items():
            lines.append(f"- 提案 {proposal_id} 的效果状态为 {effect['status']}，新增候选 {len(effect.get('new_candidates', []))} 个，重新评估 {effect.get('evaluations', 0)} 次。")
        for proposal in self.coordinator.proposals.values():
            lines.append(f"- {proposal.title} 的提案状态为 {proposal.status}，标识 {proposal.proposal_id}。")
        lines += ["", "## 调度与失败回执", "",
                  "每四次选择保留一次最早合格任务服务，其他选择兼顾工作类型与候选评分。",
                  "等待宿主的动作预占额度。失败保留独立回执，重试使用新动作标识。", ""]
        for action in self.store.actions():
            payload = action["payload"]
            lines.append(f"- {action['action_id']} / {action['kind']} / {action['status']} / {payload.get('query') or payload.get('url') or payload.get('proposal_id') or payload.get('reason', '')}")
            if action["error"]:
                lines.append(f"  - 错误为 {action['error']}。")
        for warning in self.state.get("usage_warnings", []):
            lines.append(f"- 计量告警 {encoded(warning)}。")
        lines += ["", "## 来源关系", ""]
        for relation in self.state["relations"]:
            lines.append(f"- {relation['kind']}，起点 {relation['from']}，终点 {relation['to']}。")
        lines += ["", "## 当前结论", "",
                  f"当前主结论标识为 {self.state.get('incumbent')}，挑战结论标识为 {self.state.get('challenger')}。"]
        for claim in self.state["claims"].values():
            lines += ["", f"### {claim['statement']}", "",
                      f"判定为 {claim['status']}，独立支持组 {claim['independent_support']}。"]
            for key in ("supports", "opposes"):
                lines.extend(f"- {key} [{item['url']}]({item['url']})" for item in claim[key])
        lines += ["", "## 来源与内容判定", ""]
        for source in sources:
            review = source.get("review")
            lines += [f"### [{source['title']}]({source['url']})", "",
                review["rationale"] if review else "等待宿主阅读。", ""]
            if review:
                lines += [f"证据状态为 {review_access_state(review) or 'pending'}，当前动态评估为 {review.get('evaluation_status', 'not_evaluated')}。", review["source_excerpt"],
                          f"阅读记录保存在 {review['read_ref']}。", ""]
        if self.traversal:
            traversal = self.traversal.status()
            lines += ["## 从原点展开的搜索图", "",
                f"已发现 {traversal['discovered']} 点，已访问 {traversal['visited']} 点。",
                f"当前外扩层 {traversal['wave']}，最深访问层 {traversal['max_visited_depth']}。",
                f"内层未访问 {traversal['inner_gaps']} 点，范围外 {traversal['outside_wave']} 点，低于精度阈值 {traversal['below_precision']} 点。",
                f"重复发现抑制计数 {traversal['duplicates_suppressed']}。",
                f"参数为 {encoded(traversal['parameters'])}。", "",
                "每层记录如下。", ""]
            lines.extend(f"- 第 {shell['depth']} 层发现 {shell['discovered']} 点，访问 {shell['visited']} 点。"
                         for shell in traversal["shells"])
        lines += ["## 运行口径", "",
            "每次 advance 在动作之间检查时间片。同步宿主回调与 evaluator 的用时检查在返回后执行。",
            "review_proposal 与 verify_bridge 分别使用 review_budget 的累计上限。",
            "元层规划和复核由宿主 AI 执行，程序个体记录角色与来源独立组。",
            "content-policy 执行声明式内容条件，相关性分值使用固定启发值 0.85。",
            "本轮停机条件约束有限预算前沿。后续可追加预算并恢复已有任务。", ""]
        (self.directory / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        return summary


def advance(directory, config=None, host=None, *, export=True):
    directory = Path(directory)
    with run_lock(directory):
        workflow = ActiveWorkflow(directory, config)
        try:
            return workflow.advance(host=host, export=export)
        finally:
            workflow.close()


def control(directory, *, paused=None, budgets=None, retry_action_id=None, parameters=None):
    directory = Path(directory)
    with run_lock(directory):
        workflow = ActiveWorkflow(directory)
        try:
            return workflow.control(paused=paused, budgets=budgets, retry_action_id=retry_action_id, parameters=parameters)
        finally:
            workflow.close()


def activate(source, target):
    """Copy a legacy run and adopt its frontier without repeating searches."""
    source, target = Path(source).resolve(), Path(target).resolve()
    if source == target or source in target.parents:
        raise ValueError("activation target must be separate from the original run")
    if target.exists() and any(target.iterdir()):
        raise ValueError("activation target must be empty")
    if (source / "workflow.sqlite3").exists():
        raise ValueError("campaign is already active")
    from .campaign import read_json, catalog, review_option
    config = read_json(source / "campaign.json")
    if not config:
        raise ValueError("legacy campaign.json is required")
    shutil.copytree(source, target, dirs_exist_ok=True)
    trace = target / "trace.json"
    if trace.exists():
        shutil.copy2(trace, target / "legacy_trace.json")
    config = {**config, "mode": "active"}
    with run_lock(target):
        store = ActionStore(target)
        try:
            with store.transaction():
                store.put("config", config)
                store.put("checkpoint", {name: read_json(target / f"{name}.json") for name in ("plan", "ledger", "coordinator")})
        finally:
            store.close()
        workflow = ActiveWorkflow(target)
        try:
            with workflow.store.transaction():
                workflow.state["sources"] = catalog(target)
                reviews = read_json(target / "reviews.json", {})
                for uri, review in reviews.items():
                    value = {**review, "url": uri}
                    ref = target / review["read_ref"]
                    if ref.is_file():
                        value["read_hash"] = hashlib.sha256(ref.read_bytes()).hexdigest()
                    workflow.state["reviews"][uri] = value
                used = workflow.coordinator.budget.requests_used
                workflow.state["usage"] = {"search": used, "read": len(reviews)}
                workflow.state["imported_usage"] = dict(workflow.state["usage"])
                workflow.state["tool_calls_used"] = used + len(reviews)
                workflow.state["imported_from"] = str(source)
                candidate_reviews = {}
                for uri, review in workflow.state["reviews"].items():
                    option = review_option(target, workflow.session, uri)
                    if option:
                        candidate_reviews[option.option_id] = review
                workflow.store.put("candidate_reviews", candidate_reviews)
                for uri in workflow.state["sources"]:
                    if uri not in reviews:
                        workflow.store.enqueue("read", {"url": uri, "region_id": "root", "parent": "legacy-import"},
                                               identity=[uri, "initial-content"])
                workflow.emit({"kind": "legacy_checkpoint_imported", "reason": "existing frontier adopted with original cumulative usage",
                               "original_run": source.name})
                workflow.commit()
            return workflow.export()
        finally:
            workflow.close()


def check(directory, *, include_trace: bool = True):
    directory = Path(directory)
    with run_lock(directory):
        workflow = ActiveWorkflow(directory)
        try:
            errors = []
            if workflow.traversal:
                errors.extend(workflow.traversal.errors())
            if not workflow.store.integrity():
                errors.append("SQLite integrity failed")
            frame_count = 0
            last_frame = None
            discontinuous = False
            for frame in workflow.store.iter_frames():
                frame_count += 1
                if frame["seq"] != frame_count:
                    discontinuous = True
                last_frame = frame
            if discontinuous:
                errors.append("event history is discontinuous")
            summary = workflow.export(include_trace=include_trace)
            if last_frame and last_frame["evidence_stats"] != workflow.ledger.evidence.stats():
                errors.append("final replay differs from evidence ledger")
            for uri, review in workflow.state["reviews"].items():
                try:
                    validated = workflow._validated_review(uri, review)
                    if review.get("read_hash") and validated["read_hash"] != review["read_hash"]:
                        errors.append(f"saved reading changed: {uri}")
                except (ValueError, OSError) as exc:
                    errors.append(f"review grounding invalid: {exc}")
            completed = workflow.store.actions(("completed", "failed"))
            if len(completed) != workflow.state["actions_used"]:
                errors.append("action count differs from cumulative usage")
            for action in completed:
                if action["kind"] == "evaluate":
                    continue
                path = workflow.mailbox._path("responses", action["action_id"])
                if not path.is_file() or hashlib.sha256(encoded(json.loads(path.read_text(encoding="utf-8"))).encode()).hexdigest() != action["result_hash"]:
                    errors.append(f"action response changed: {action['action_id']}")
            result = {"ok": not errors, "errors": errors, "frames": frame_count, "summary": summary}
            write(directory / "audit.json", result)
            return result
        finally:
            workflow.close()
