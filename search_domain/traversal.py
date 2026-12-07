"""Origin-centred graph traversal with shared visit inhibition and separate walkers.

The traversal graph is domain-agnostic.  Every domain-specific label used by the
de-anchoring guard is either read from ``config["anchor_terms"]`` or extracted
from the campaign's own ``goal``/``routes``.  No domain vocabulary is hard-coded
inside this module.
"""
from collections import Counter, deque
from contextlib import contextmanager
import hashlib
import math
import re
import unicodedata
from urllib.parse import urlsplit

from .evidence import canonicalize_reference
from .epistemic import (
    CLOSED_FUNCTION_WORDS, CorpusIDF, cosine_idf, count_distinct_non_function_tokens,
    is_cjk_char, is_structural_witness, non_function_tokens, outcome_blocked,
    review_access_state, review_mechanism_exposed, structural_tokens,
)
from .zones import (
    ALL_ZONES, FENCED_ZONES, HARVEST_ZONES, NON_TREE_EDGE_KINDS,
    QUARANTINE_ZONES, SEALED_ZONES,
)


QUARANTINE_TTL = 2
STAGNATION_LEAP_PATIENCE = 2
STAGNATION_DUP_RATIO = 0.70
LINEAGE_MOMENTUM = 1.10
BRANCH_HYSTERESIS = 1.25
TRANSIENT_SEED_RETRIES = 1
BRIDGE_CADENCE_ACTIONS = 10
# Cross-domain sandbox admission floor.  External topics and their second-hop
# reads only need structural relevance to the bridge hypothesis; the core
# campaign precision must never re-seal a pod that this floor already admitted.
HORIZON_MIN_RELEVANCE = 0.40
# Receipt completeness depth, used only as a tie-break between equally relevant
# reviewed works.
ACCESS_DEPTH = {"complete": 2, "partial": 1}
GOLDEN_ROLE_ORDER = ("forager", "scout", "auditor", "bridge")



def validate_parameters(values):
    if type(values.get("continuous_traversal", False)) is not bool:
        raise ValueError("continuous_traversal must be boolean")
    for key in ("step_size", "density"):
        value = values.get(key, 1 if key == "step_size" else 3)
        if type(value) is not int or not 1 <= value <= 50:
            raise ValueError(f"{key} must be an integer from 1 to 50")
    for key, default, maximum in (("precision", .5, 1), ("pheromone_strength", 1, 100),
                                   ("evaporation", .1, 1)):
        value = values.get(key, default)
        if type(value) not in {int, float} or not math.isfinite(value) or not 0 <= value <= maximum:
            raise ValueError(f"{key} must be between 0 and {maximum}")
    for key, default, low, high in (
            ("quarantine_ttl", QUARANTINE_TTL, 1, 5),
            ("stagnation_leap_patience", STAGNATION_LEAP_PATIENCE, 1, 10),
            ("transient_seed_retries", TRANSIENT_SEED_RETRIES, 0, 3),
            ("territory_action_budget", 24, 4, 200),
            ("territory_agents_per_domain", 2, 1, 4)):
        value = values.get(key, default)
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"{key} must be an integer from {low} to {high}")
    for key, default in (("stagnation_dup_ratio", STAGNATION_DUP_RATIO),
                         ("lineage_momentum", LINEAGE_MOMENTUM),
                         ("branch_hysteresis", BRANCH_HYSTERESIS)):
        value = values.get(key, default)
        maximum = 1 if key == "stagnation_dup_ratio" else 10
        if type(value) not in {int, float} or not math.isfinite(value) or not 0 <= value <= maximum:
            raise ValueError(f"{key} must be between 0 and {maximum}")
    roles = values.get("agent_roles")
    if roles is not None and (not isinstance(roles, (list, tuple))
                              or any(not isinstance(role, str) or not role.strip() for role in roles)):
        raise ValueError("agent_roles must be a list of non-empty role names")


def query_key(query):
    return " ".join(unicodedata.normalize("NFKC", query).casefold().split())


def query_identity(query, continuation=None):
    """Single query identity used by every ``data["queries"]`` read and write.

    The explicit trailing space is part of the canonical form: the historical
    writer stored ``f"{query_key(query)} "`` while several readers compared the
    bare key, so continuation-free dedup silently died.  Both sides now call
    this function.
    """
    return f"{query_key(query)} {continuation or ''}"


def action_budget(record, default=24):
    """Read a territory budget without the legacy ``or 24`` zero-value trap."""
    value = (record or {}).get("action_budget")
    return int(value) if value is not None else int(default)


def harvest_state(review, node_zone=None, territory_mode=None):
    """Pure harvest classification derived from a review and its resolved zone."""
    review = review or {}
    if review_access_state(review) == "blocked":
        return "uncertain_blocked"
    if review.get("decision") == "irrelevant":
        return "excluded_irrelevant"
    if review.get("decision") != "relevant":
        return "uncertain_unverified"
    if node_zone in {None, "core"}:
        return "harvested_core"
    if node_zone == "bridged_domain":
        return "verified_reference" if territory_mode == "reference_only" else "harvested_territory"
    if node_zone == "speculative_horizon":
        return "quarantined_witness"
    if node_zone == "unmatched_horizon":
        return "unmatched_witness"
    if node_zone == "falsified_horizon":
        return "falsified_witness"
    return "harvested_core"


def normalize_anchor_text(text):
    """NFKC + casefold while keeping every Unicode letter/mark/number."""
    folded = unicodedata.normalize("NFKC", str(text or "")).casefold()
    folded = "".join(char if unicodedata.category(char)[0] in "LMN" else " "
                     for char in folded)
    return " ".join(folded.split())


def _split_cjk_phrases(text, minimum=2):
    """Split CJK runs at closed-class particles and punctuation into phrases."""
    phrases = []
    for run in re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]+", text):
        pieces = [run]
        for word in sorted((word for word in CLOSED_FUNCTION_WORDS
                            if any(is_cjk_char(char) for char in word)),
                           key=len, reverse=True):
            expanded = []
            for piece in pieces:
                expanded.extend(piece.split(word))
            pieces = expanded
        phrases.extend(piece for piece in pieces if len(piece) >= minimum)
    return phrases


def extract_forbidden_anchors(config):
    """Domain-neutral core-anchor extraction for de-anchored leaps.

    Explicit ``anchor_terms`` win verbatim.  Otherwise specialised phrases that
    recur in at least half of the configured seed queries (plus all-caps
    abbreviations) become the forbidden vocabulary.  CJK runs are split at
    closed-class particles and punctuation rather than at spaces.
    """
    configured = config.get("anchor_terms")
    if isinstance(configured, (list, tuple)):
        terms = [normalize_anchor_text(term) for term in configured]
        terms = [term for term in dict.fromkeys(terms) if term]
        if terms:
            return terms
    queries = [str(query) for route in (config.get("routes") or [])
               for query in ((route or {}).get("queries") or []) if str(query).strip()]
    goal = str(config.get("goal") or "").strip()
    if goal:
        queries.append(goal)
    if not queries:
        return []
    threshold = max(1, math.ceil(len(queries) * 0.5))
    counts = Counter()
    for query in queries:
        tokens = normalize_anchor_text(query).split()
        for size in (1, 2, 3):
            for index in range(len(tokens) - size + 1):
                phrase = " ".join(tokens[index:index + size])
                if phrase in CLOSED_FUNCTION_WORDS or len(phrase) < 2:
                    continue
                counts[phrase] += 1
        for phrase in _split_cjk_phrases(normalize_anchor_text(query)):
            counts[phrase] += 1
    acronyms = Counter()
    for query in queries:
        for token in re.findall(r"\b[A-Z][A-Z0-9\-]{1,}\b", query):
            acronym = token.casefold()
            if len(acronym) >= 2 and acronym not in CLOSED_FUNCTION_WORDS:
                acronyms[acronym] += 1
    anchors = [phrase for phrase, count in counts.items() if count >= threshold]
    anchors.extend(token for token, count in acronyms.items() if count >= threshold)
    return list(dict.fromkeys(anchors))


def _cjk_anchor_match(query_norm, anchor):
    if len(anchor) < 2:
        return False
    if anchor in query_norm:
        return True
    for run in re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]{4,}", query_norm):
        if run in anchor:
            return True
    return False


def contains_forbidden_anchor(query, anchors):
    """Return the matched core anchor, or ``None`` for a pure external query."""
    query_norm = normalize_anchor_text(query)
    if not query_norm:
        return None
    for anchor in anchors:
        normalized = normalize_anchor_text(anchor)
        if not normalized:
            continue
        if any(is_cjk_char(char) for char in normalized):
            if _cjk_anchor_match(query_norm, normalized):
                return anchor
            continue
        pattern = r"(?<![\w])" + re.escape(normalized) + r"(?![\w])"
        if re.search(pattern, query_norm):
            return anchor
    return None


class Traversal:
    def __init__(self, workflow):
        self.workflow = workflow
        self._batch_depth = 0
        self._dirty_distances = False
        self._topology_sig = None
        self._adjacent_cache = None
        self._parents_cache = None
        self._forward_cache = None
        self.data = workflow.state.setdefault("traversal", {
            "nodes": {}, "edges": [], "tasks": {}, "queries": {}, "workers": {},
            "tick": 0, "wave": workflow.config.get("step_size", 1),
            "duplicates": 0, "empty_expansions": 0})
        if not self.data["nodes"]:
            self.data["nodes"]["origin"] = self._node("origin", workflow.config["goal"], "topic")
        self.data.setdefault("workers", {})
        self.data.setdefault("branch_stats", {})
        self._sync_workers()
        self._distances(force=True)

    def _agent_role(self, agent_id):
        """Resolve a walker role from the live coordinator (legacy saves default to forager)."""
        agent = getattr(self.workflow.coordinator, "agents", {}).get(agent_id)
        role = getattr(agent, "role", None)
        return str(role).strip().lower() if role else "forager"

    def _default_mode(self, role):
        return "DEEPEN" if role == "forager" else "LEAP" if role == "bridge" else "PATROL"

    def _sync_workers(self):
        """Backward-compatible worker persistence: old saves keep their fields."""
        for agent_id in self.workflow.coordinator.agents:
            role = self._agent_role(agent_id)
            worker = self.data["workers"].setdefault(
                agent_id, {"node": "origin", "path": [], "completed": 0})
            worker.setdefault("role", role)
            worker.setdefault("mode", self._default_mode(role))
            worker.setdefault("active_branch", "origin")
            worker.setdefault("branch_stagnation", 0)
            worker.setdefault("pending_anchor_parent", None)

    def worker(self, agent_id):
        self._sync_workers()
        return self.data["workers"][agent_id]


    @contextmanager
    def batch_mutation(self):
        self._batch_depth += 1
        try:
            yield
        finally:
            self._batch_depth = max(0, self._batch_depth - 1)
            if self._batch_depth == 0 and self._dirty_distances:
                self._distances(force=True)

    @property
    def nodes(self):
        return self.data["nodes"]

    def allows(self, item):
        if "in_scope" not in item and not self.workflow.config.get("search_context", {}).get("scope"):
            return True
        if type(item.get("in_scope")) is not bool:
            raise ValueError("scoped campaigns require an explicit in_scope assessment")
        if not item["in_scope"]:
            excluded = {key: item.get(key) for key in ("query", "url", "title", "scope_reason")}
            if excluded not in self.data.setdefault("scope_exclusions", []):
                self.data["scope_exclusions"].append(excluded)
                self.workflow.emit({"kind": "traversal_scope_excluded", "reason": item.get("scope_reason"),
                                    "query": item.get("query"), "source": item.get("url")})
        return item["in_scope"]

    def admits(self, parent, item):
        """Admission for outward candidates from one parent node.

        A verified territory is an independent research space: candidates may be
        honestly out of the original narrow scope, but still enter the territory
        when their structural relevance clears ``HORIZON_MIN_RELEVANCE``.
        """
        if (parent or {}).get("zone") == "bridged_domain" and item.get("in_scope") is False:
            relevance = item.get("relevance")
            if relevance is None:
                # Citations/links carry no relevance assessment; inside a verified
                # territory they stay live, exactly like the horizon freeze path.
                return True
            return type(relevance) in {int, float} and relevance >= HORIZON_MIN_RELEVANCE
        return self.allows(item)

    @staticmethod
    def _node(node_id, title, kind, **fields):
        return {"id": node_id, "title": title, "kind": kind, "depth": 0, "branch": node_id,
            "visits": 0, "pheromone": 0, "marked_at": 0,
            "reward_trail": 0.0, "reward_marked_at": 0, "relevance": None,
            "expansions": 0, "blocked": False, "zone": "core", **fields}

    def _topology(self):
        """Return (adjacent, parents, forward_children).

        ``forward_children`` only keeps the directed generation edges (parent ->
        newly discovered child) so lineage momentum cannot travel through
        deduplicated ``same_query`` cycles.
        """
        sig = (len(self.nodes), len(self.data["edges"]))
        if getattr(self, "_topology_sig", None) != sig:
            adjacent = {key: [] for key in self.nodes}
            parents = {key: [] for key in self.nodes}
            forward = {key: [] for key in self.nodes}
            for edge in self.data["edges"]:
                left, right = edge["from"], edge["to"]
                if left in adjacent and right in adjacent:
                    adjacent[left].append(right)
                    adjacent[right].append(left)
                    if left not in parents[right]:
                        parents[right].append(left)
                    if (edge.get("kind") not in NON_TREE_EDGE_KINDS
                            and right not in forward[left]):
                        forward[left].append(right)
            self._topology_sig = sig
            self._adjacent_cache = adjacent
            self._parents_cache = parents
            self._forward_cache = forward
        return self._adjacent_cache, self._parents_cache, self._forward_cache

    def is_directed_descendant(self, ancestor_id, target_id, max_hops=2):
        """True only for a genuine 1..max_hops forward generation step.

        ``origin`` is never an ancestor: every D1 branch would otherwise look
        like the same downward stream and cross-branch jumps would be rewarded.
        """
        if ancestor_id == "origin" or target_id == "origin" or ancestor_id == target_id:
            return False
        if ancestor_id not in self.nodes or target_id not in self.nodes:
            return False
        if self.nodes[target_id]["depth"] <= self.nodes[ancestor_id]["depth"]:
            return False
        _, _, forward = self._topology()
        frontier, seen = list(forward.get(ancestor_id, [])), {ancestor_id}
        for hop in range(1, max_hops + 1):
            if not frontier:
                return False
            if target_id in frontier:
                return True
            next_frontier = []
            for node_id in frontier:
                if node_id in seen:
                    continue
                seen.add(node_id)
                next_frontier.extend(forward.get(node_id, []))
            frontier = next_frontier
        return False


    def add(self, kind, value, title, parent, relation, relevance=None, **node_fields):
        identity = canonicalize_reference(value) if kind == "source" else query_key(value)
        node_id = kind + "-" + hashlib.sha256(identity.encode()).hexdigest()[:20]
        changed = False
        if node_id not in self.nodes:
            for key, inherited in self._inherited_territory_fields(parent).items():
                node_fields.setdefault(key, inherited)
            self.nodes[node_id] = self._node(node_id, title, kind,
                url=identity if kind == "source" else "", query=value if kind == "topic" else "",
                relevance=relevance, **node_fields)
            changed = True
        else:
            self.data["duplicates"] += 1
        edge = {"from": parent, "to": node_id, "kind": relation}
        if parent != node_id and edge not in self.data["edges"]:
            self.data["edges"].append(edge)
            changed = True
        if changed:
            self._topology_sig = None
            self._work_members_cache = None
            self._distances()
        return node_id

    def _distances(self, *, force=False):
        if getattr(self, "_batch_depth", 0) > 0 and not force:
            self._dirty_distances = True
            return
        self._dirty_distances = False
        self._topology_sig = None
        children = {}
        for edge in self.data["edges"]:
            if edge.get("kind") in NON_TREE_EDGE_KINDS:
                continue
            children.setdefault(edge["from"], []).append(edge["to"])
        queue, seen = deque(["origin"]), {"origin"}
        while queue:
            parent = queue.popleft()
            for child in children.get(parent, []):
                if child in seen:
                    continue
                seen.add(child)
                self.nodes[child]["depth"] = self.nodes[parent]["depth"] + 1
                self.nodes[child]["branch"] = (child if self.nodes[child]["kind"] == "topic" else "origin") if parent == "origin" else self.nodes[parent]["branch"]
                queue.append(child)

    def paths_from(self, start):
        """Connecting paths describe task locality, without visiting intermediate nodes."""
        if getattr(self, "_dirty_distances", False):
            self._distances(force=True)
        adjacent, _, _ = self._topology()
        paths, queue = {start: [start]}, deque([start])
        while queue:
            parent = queue.popleft()
            for child in adjacent[parent]:
                if child not in paths:
                    paths[child] = paths[parent] + [child]
                    queue.append(child)
        return paths

    def bind(self, action_id, node_id):
        self.data["tasks"][action_id] = node_id
        return action_id

    def search(self, query, provider_id, region_id, *, parent, continuation=None,
               title=None, relevance=None, relation="nearby_topic", move=None,
               node_fields=None, **ignored):
        identity = query_identity(query, continuation)
        if identity in self.data["queries"]:
            self.data["duplicates"] += 1
            node_id, action_id = self.data["queries"][identity]
            parent_node = self.data["tasks"].get(parent, "origin")
            parent_zone = self.nodes.get(parent_node, {}).get("zone", "core")
            existing_zone = self.nodes[node_id].get("zone", "core")
            crossing = (parent_zone in FENCED_ZONES) != (existing_zone in FENCED_ZONES)
            if crossing:
                edge = {"from": parent_node, "to": node_id, "kind": "cross_zone_hit"}
                if edge not in self.data["edges"]:
                    self.data["edges"].append(edge)
                    self._topology_sig = None
                    self._distances()
                return action_id
            if relevance is not None:
                previous = self.nodes[node_id]["relevance"]
                self.nodes[node_id]["relevance"] = max(relevance, previous if previous is not None else relevance)
            if parent_node != node_id:
                edge = {"from": parent_node, "to": node_id, "kind": "same_query"}
                if edge not in self.data["edges"]:
                    self.data["edges"].append(edge)
                    self._distances()
            return action_id
        if not self.data["queries"]:
            node_id = "origin"
            self.nodes[node_id]["query"] = query
        else:
            node_id = self.add("topic", query, title or query,
                               self.data["tasks"].get(parent, "origin"), relation, relevance,
                               **(node_fields or {}))
        if move:
            self.nodes[node_id]["move"] = move
            self.nodes[node_id]["move_parent"] = self.data["tasks"].get(parent, "origin")
            self.workflow.emit({"kind": "traversal_outward_discovered", "node_id": node_id,
                "move": move, "query": query, "reason": "new query across a named search dimension"})
        payload = {"query": query, "provider_id": provider_id, "region_id": region_id,
            "parent": parent, "continuation": continuation, "grammar_version": 1, "node_id": node_id}
        action_id = self.workflow.store.enqueue("search", payload, identity=["traversal", identity])
        self.data["queries"][identity] = [node_id, action_id]
        return self.bind(action_id, node_id)

    def paper_for_url(self, url):
        uri = canonicalize_reference(url)
        return next((paper for paper in self.data.get("papers", {}).values() if uri in paper["urls"]), None)

    def group_paper(self, decision):
        """Apply declared identity without erasing old nodes, visits or in-flight leases."""
        papers = self.data.setdefault("papers", {})
        work_id = decision["work_id"]
        previous = papers.get(work_id, {})
        urls = list(dict.fromkeys(previous.get("urls", []) + decision["urls"]))
        for paper_id, paper in papers.items():
            if paper_id != work_id and set(urls).intersection(paper["urls"]):
                raise ValueError("AI paper ID conflicts with an existing identity; reuse the known work_id")
        members = [node for node in self.nodes.values() if node.get("url") in urls]
        primary = previous.get("node_id")
        if primary is None and members:
            primary = max(members, key=lambda node: (node["visits"], -node["depth"]))["id"]
        paper = {**decision, "urls": urls, "node_id": primary}
        papers[work_id] = paper
        for node in members:
            node["work_id"] = work_id
            node["alias_of"] = primary if node["id"] != primary else None
        self._work_members_cache = None
        self.suppress_paper_tasks(paper)
        self.workflow.emit({"kind": "paper_grouped", "work_id": work_id, "urls": urls,
            "node_id": primary, "preferred_url": paper["preferred_url"], "reason": decision["reason"]})

    def suppress_paper_tasks(self, paper):
        active = self.workflow.store.actions(("pending", "deferred", "waiting_external"))
        reads = [action for action in active if action["kind"] == "read"
                 and canonicalize_reference(action["payload"]["url"]) in paper["urls"]]
        waiting = any(action["status"] == "waiting_external" for action in reads)
        visited = any(self.workflow.state["reviews"].get(url, {}).get("decision") == "relevant" for url in paper["urls"])
        kept = False
        for action in reads:
            if action["status"] == "waiting_external":
                continue
            if not visited and not waiting and not kept and action["payload"]["url"] == paper["preferred_url"]:
                kept = True
                if paper["node_id"]:
                    from .actions import encoded
                    action["payload"]["node_id"] = paper["node_id"]
                    self.bind(action["action_id"], paper["node_id"])
                    self.workflow.store.db.execute("UPDATE actions SET payload=? WHERE action_id=?",
                        (encoded(action["payload"]), action["action_id"]))
                continue
            self.workflow.store.update(action["action_id"], "superseded")
            self.workflow.emit({"kind": "paper_alias_task_suppressed", "action_id": action["action_id"],
                "work_id": paper["work_id"], "reason": paper["reason"]})

    def record_executed_query(self, action, query):
        identity = query_identity(query, action["payload"].get("continuation"))
        existing = self.data["queries"].get(identity)
        same_receipt = (existing and action["payload"].get("reprocessed_from") == existing[1]
                        and action["payload"]["node_id"] == existing[0])
        if existing and existing[1] != action["action_id"] and not same_receipt:
            other = next(item for item in self.workflow.store.actions() if item["action_id"] == existing[1])
            if other["status"] == "waiting_external" or other["status"] in {"completed", "failed"}:
                raise ValueError("corrected query duplicates an already dispatched query")
            self.workflow.store.update(existing[1], "superseded")
        self.data["queries"][identity] = [action["payload"]["node_id"], action["action_id"]]
        node = self.nodes[action["payload"]["node_id"]]
        node["executed_query"] = query

    def source(self, url, title, parent_action, relation="search_result", *, relevance=None,
               selection="read", zone=None, horizon_root=None, horizon_ttl=None):
        parent = self.data["tasks"].get(parent_action, "origin")
        paper = self.paper_for_url(url)
        node_id = paper.get("node_id") if paper else None
        fields = {key: value for key, value in
                  (("zone", zone), ("horizon_root", horizon_root), ("horizon_ttl", horizon_ttl))
                  if value is not None}
        if node_id is None:
            node_id = self.add("source", paper["preferred_url"] if paper else url, title,
                               parent, relation, relevance if relevance is not None else self.nodes[parent]["relevance"],
                               **fields)
            if paper:
                paper["node_id"] = node_id
                self.nodes[node_id]["work_id"] = paper["work_id"]
                self._work_members_cache = None
            crossing = False
        else:
            parent_zone = self.nodes.get(parent, {}).get("zone", "core")
            existing_zone = self.nodes[node_id].get("zone", "core")
            crossing = (parent_zone in FENCED_ZONES) != (existing_zone in FENCED_ZONES)
            edge = {"from": parent, "to": node_id,
                    "kind": "cross_zone_hit" if crossing else relation}
            if edge not in self.data["edges"]:
                self.data["edges"].append(edge)
                if crossing:
                    self._topology_sig = None
                self._distances()
        if not crossing:
            if relevance is not None and (selection == "read" or self.nodes[node_id]["relevance"] is None):
                self.nodes[node_id]["relevance"] = relevance
            for key, value in fields.items():
                if self.nodes[node_id].get(key) in {None, "core"}:
                    self.nodes[node_id][key] = value
        if paper:
            self.suppress_paper_tasks(paper)
            active = self.workflow.store.actions(("pending", "deferred", "waiting_external"))
            reviewed = any(self.workflow.state["reviews"].get(uri, {}).get("decision") == "relevant" for uri in paper["urls"])
            if (selection != "read" or reviewed
                    or any(action["kind"] == "read" and action["payload"]["url"] in paper["urls"] for action in active)):
                return node_id
        uri = paper["preferred_url"] if paper else self.nodes[node_id]["url"]
        action_id = self.workflow.store.enqueue("read", {"url": uri, "region_id": "root",
            "parent": parent_action, "node_id": node_id}, identity=[uri, "initial-content"])
        self.bind(action_id, node_id)
        return node_id

    def paper_review(self, node):
        paper = self.data.get("papers", {}).get(node.get("work_id"), {})
        urls = paper.get("urls", [node.get("url")])
        reviews = [self.workflow.state["reviews"][url] for url in urls if url in self.workflow.state["reviews"]]
        return next((review for review in reviews if review.get("decision") == "relevant"), reviews[-1] if reviews else {})

    # ---- Three-zone horizon sandbox (speculative / bridged / falsified) ----

    def zone_of(self, node_id):
        return self.nodes.get(node_id, {}).get("zone", "core")

    def resolve_review_node(self, uri, review):
        """Resolve the immutable graph node behind a review, never raising."""
        review = review or {}
        node = self.nodes.get(review.get("node_id"))
        if node is not None:
            return node
        target = canonicalize_reference(uri)
        for candidate in self.nodes.values():
            if candidate.get("kind") == "source" and candidate.get("url") == target:
                return candidate
        paper = self.data.get("papers", {}).get(review.get("work_id"))
        if paper and paper.get("node_id"):
            return self.nodes.get(paper["node_id"])
        return None

    def review_zone(self, uri, review):
        node = self.resolve_review_node(uri, review)
        return node.get("zone", "core") if node is not None else "core"

    def review_horizon_root(self, uri, review):
        node = self.resolve_review_node(uri, review)
        return node.get("horizon_root") if node is not None else None

    def review_territory(self, uri, review):
        node = self.resolve_review_node(uri, review)
        return node.get("territory_id") if node is not None else None

    def review_territory_mode(self, uri, review):
        territory_id = self.review_territory(uri, review)
        record = (self.data.get("territories") or {}).get(territory_id) or {}
        return record.get("mode", "autonomous")

    def corpus_idf(self):
        reviews = self.workflow.state.get("reviews", {})
        read_hash = None
        if reviews:
            latest = max(reviews.values(),
                         key=lambda review: str((review or {}).get("read_hash") or ""))
            read_hash = latest.get("read_hash")
        if not hasattr(self, "_idf"):
            self._idf = CorpusIDF()
        return self._idf.update(reviews, read_hash)

    def horizon_root_of(self, node_id):
        node = self.nodes.get(node_id, {})
        if node.get("zone") == "speculative_horizon" and node.get("horizon_root"):
            return node["horizon_root"]
        return None

    def horizon_pod(self, root_id):
        root = self.nodes.get(root_id)
        if not root:
            return []
        return [root] + [node for node in self.nodes.values()
                         if node["id"] != root_id and node.get("horizon_root") == root_id]

    def _actions_for_nodes(self, node_ids, statuses=None):
        ids = set(node_ids)
        actions = self.workflow.store.actions(statuses) if statuses else self.workflow.store.actions()
        return [action for action in actions if action["payload"].get("node_id") in ids]

    def horizon_read_actions(self, root_id, statuses=("pending", "deferred", "waiting_external")):
        members = [node["id"] for node in self.horizon_pod(root_id)]
        return [action for action in self._actions_for_nodes(members, statuses) if action["kind"] == "read"]

    def horizon_read_count(self, root_id):
        members = [node["id"] for node in self.horizon_pod(root_id)]
        return sum(1 for action in self._actions_for_nodes(members)
                   if action["kind"] == "read" and action["status"] != "superseded")

    def horizon_pod_complete(self, root_id):
        """True once the pod has read at least one external work and no read is open."""
        if self.horizon_read_actions(root_id):
            return False
        return any(node["kind"] == "source" and node["visits"] > 0
                   for node in self.horizon_pod(root_id))

    def horizon_evidence(self, root_id):
        """Reviewed relevant external works with a saved verbatim reading receipt."""
        evidence = []
        for node in self.horizon_pod(root_id):
            for uri in self.data.get("papers", {}).get(node.get("work_id"), {}).get("urls", [node.get("url")]):
                review = self.workflow.state["reviews"].get(uri)
                if review and is_structural_witness(review) and review.get("read_ref"):
                    record = {"url": uri, "work_id": review.get("work_id") or uri,
                              "read_ref": review["read_ref"], "excerpt": review.get("source_excerpt", "")}
                    if record not in evidence:
                        evidence.append(record)
        return evidence

    # ---- Independent territories for verified bridge domains ----

    def _inherited_territory_fields(self, parent):
        """A child discovered from a bridged node stays inside that territory."""
        parent_node = self.nodes.get(parent)
        if not parent_node or parent_node.get("zone") != "bridged_domain":
            return {}
        territory_id = parent_node.get("territory_id")
        if not territory_id:
            return {}
        record = (self.data.get("territories") or {}).get(territory_id) or {}
        if record.get("mode") == "reference_only":
            # A reference-only territory is a read-only projection: new child
            # actions keep the bridged zone but must not inherit its ledger.
            return {"zone": "bridged_domain"}
        return {"zone": "bridged_domain",
                "territory_id": territory_id,
                "territory_depth": int(parent_node.get("territory_depth") or 0) + 1}

    def _territory_region_id(self, root_id):
        slug = hashlib.sha256(("bridge:" + root_id).encode()).hexdigest()[:10]
        region_id = f"bridged-{slug}"
        return region_id if region_id in self.workflow.coordinator.regions else None

    def _origin_branch(self, root_id, source_node_id=None):
        if source_node_id and source_node_id in self.nodes:
            return self.nodes[source_node_id].get("branch")
        for edge in self.data["edges"]:
            if edge.get("kind") == "verified_bridge" and edge.get("to") == root_id:
                node = self.nodes.get(edge["from"])
                if node:
                    return node.get("branch")
        return None

    def territory_scope(self, territory):
        hypothesis = dict(territory.get("bridge_hypothesis") or {})
        return {"territory_id": territory.get("territory_id"),
                "label": territory.get("label"),
                "external_domain": hypothesis.get("external_domain"),
                "structural_mechanism": hypothesis.get("structural_mechanism"),
                "isomorphism_claim": hypothesis.get("isomorphism_claim")}

    def _assign_territory_members(self, root_id):
        """Propagate ``territory_id`` / ``territory_depth`` across a bridged pod."""
        root = self.nodes.get(root_id)
        if not root:
            return []
        children = {}
        for edge in self.data["edges"]:
            if edge.get("kind") in NON_TREE_EDGE_KINDS:
                continue
            children.setdefault(edge["from"], []).append(edge["to"])
        queue, seen = deque([(root_id, 0)]), {root_id}
        assigned = []
        while queue:
            node_id, depth = queue.popleft()
            node = self.nodes[node_id]
            if node_id != root_id:
                if node.get("zone") != "bridged_domain":
                    continue
                if node.get("territory_id") not in {None, "", root_id}:
                    continue
            node["zone"] = "bridged_domain"
            node["territory_id"] = root_id
            node["territory_depth"] = depth
            assigned.append(node_id)
            for child in children.get(node_id, []):
                if child not in seen:
                    seen.add(child)
                    queue.append((child, depth + 1))
        return assigned

    def ensure_territory(self, root_id, *, region_id=None, label=None, link_type=None,
                         source_node_id=None, mode=None, action_budget=None):
        """Idempotently register a verified domain as an independent territory.

        Creates the territory record, derives its dedicated sub-agents, binds the
        pod members and marks the root at territory depth 0.  Re-running after a
        checkpoint restore only repairs missing fields/agents; budgets, waves and
        action counters are never reset.  ``mode="reference_only"`` registers a
        read-only projection with zero budget and no sub-agents.
        """
        root = self.nodes.get(root_id)
        if not root:
            return None
        territories = self.data.setdefault("territories", {})
        hypothesis = dict(root.get("bridge_hypothesis") or {})
        configured_budget = int(self.workflow.config.get("territory_action_budget", 24))
        budget = int(action_budget) if action_budget is not None else configured_budget
        per_domain = int(self.workflow.config.get("territory_agents_per_domain", 2))
        territory = territories.get(root_id)
        if territory is None:
            requested_mode = mode or "autonomous"
            territory = {"territory_id": root_id,
                         "region_id": region_id or self._territory_region_id(root_id),
                         "label": label or hypothesis.get("external_domain") or root.get("title") or root_id,
                         "source_node_id": source_node_id or hypothesis.get("source_node_id"),
                         "link_type": link_type or "none",
                         "mode": requested_mode,
                         "action_budget": 0 if requested_mode == "reference_only" else budget,
                         "actions_used": 0, "wave": 1,
                         "agents": [], "status": "reference_archived" if requested_mode == "reference_only" else "active",
                         "bridge_hypothesis": hypothesis,
                         "origin_branch": self._origin_branch(root_id, source_node_id)}
            territories[root_id] = territory
        else:
            if region_id and not territory.get("region_id"):
                territory["region_id"] = region_id
            if link_type and territory.get("link_type") in {None, "", "none"}:
                territory["link_type"] = link_type
            if source_node_id and not territory.get("source_node_id"):
                territory["source_node_id"] = source_node_id
            if not territory.get("bridge_hypothesis"):
                territory["bridge_hypothesis"] = hypothesis
            if mode is not None:
                territory["mode"] = mode
            territory.setdefault("mode", "autonomous")
            if territory["mode"] == "reference_only":
                territory.update(status="reference_archived", action_budget=0, agents=[])
            else:
                territory.setdefault("action_budget", budget)
            territory.setdefault("actions_used", 0)
            territory.setdefault("wave", 1)
            territory.setdefault("status", "active")
            territory.setdefault("origin_branch", self._origin_branch(root_id, source_node_id))
            if not territory.get("label"):
                territory["label"] = label or hypothesis.get("external_domain") or root.get("title")
        root["zone"] = "bridged_domain"
        root["territory_id"] = root_id
        root["territory_depth"] = 0
        self._assign_territory_members(root_id)
        if territory.get("mode") == "reference_only":
            territory["agents"] = []
            territory["action_budget"] = 0
            territory["status"] = "reference_archived"
            return territory
        slug = hashlib.sha256(root_id.encode()).hexdigest()[:6]
        roles = ("forager", "scout")
        agents = []
        for index in range(per_domain):
            agent_id = f"sub-{slug}-{index + 1}"
            role = roles[index % len(roles)]
            # Register the worker view before the coordinator emits its
            # registration event so live snapshots always resolve every agent.
            worker = self.data["workers"].setdefault(agent_id,
                {"node": root_id, "path": [], "completed": 0})
            worker.update({"territory_id": root_id, "node": root_id, "active_branch": root_id,
                           "role": role, "mode": "DEEPEN" if role == "forager" else "PATROL"})
            worker.setdefault("path", [])
            worker.setdefault("completed", 0)
            if agent_id not in self.workflow.coordinator.agents:
                from .swarm import AgentState
                region = territory.get("region_id")
                if region not in self.workflow.coordinator.regions:
                    region = self.workflow.ledger.goal.root_component
                self.workflow.coordinator.register_agent(AgentState(
                    agent_id=agent_id, role=role, current_region=region, current_node=root_id))
            agents.append(agent_id)
        territory["agents"] = agents
        return territory

    def reconcile_resumed_state(self):
        """Migrate legacy bridged domains and settle dangling empty pods."""
        migrated = []
        for node in list(self.nodes.values()):
            if node.get("zone") != "bridged_domain":
                continue
            bridged_root = node.get("horizon_root") == node["id"]
            verified_root = any(edge.get("kind") == "verified_bridge" and edge.get("to") == node["id"]
                                for edge in self.data["edges"])
            if not (bridged_root or verified_root):
                continue
            before = self.data.setdefault("territories", {}).get(node["id"])
            edge = next((item for item in self.data["edges"]
                         if item.get("kind") == "verified_bridge" and item.get("to") == node["id"]), None)
            self.ensure_territory(
                node["id"],
                link_type=(edge or {}).get("link_type"),
                source_node_id=(edge or {}).get("from"))
            if before is None:
                migrated.append(node["id"])
        # Legacy v3 lateral audits carry ``bridge_scope='lateral'`` without the
        # explicit ``lateral_audit`` marker and were often deferred by the
        # territory budget gate.  Restore both so the drain can close them.
        from .actions import encoded
        migrated_lateral = []
        for action in self.workflow.store.actions(("deferred", "pending")):
            payload = action.get("payload") or {}
            if action["kind"] != "verify_bridge" or payload.get("bridge_scope") != "lateral":
                continue
            if payload.get("lateral_audit") is not True:
                payload["lateral_audit"] = True
                self.workflow.store.db.execute(
                    "UPDATE actions SET payload=? WHERE action_id=?",
                    (encoded(payload), action["action_id"]))
            if action["status"] == "deferred":
                self.workflow.store.update(action["action_id"], "pending")
            migrated_lateral.append(action["action_id"])
        # A resumed run may already hold read evidence inside established
        # territories: screen every active one (pairs are checked only once).
        for territory_id, record in sorted((self.data.get("territories") or {}).items()):
            if (record or {}).get("status") == "active":
                self.workflow._screen_lateral_candidates(territory_id)
        swept = []
        for node in list(self.nodes.values()):
            if (node.get("zone") == "speculative_horizon"
                    and node.get("horizon_root") == node["id"]
                    and int(node.get("visits") or 0) >= 1):
                action_id = self.workflow._settle_empty_horizon_pod(node["id"], resumed=True)
                if action_id:
                    swept.append(node["id"])
        return {"territories": migrated, "swept_pods": swept,
                "lateral_actions": migrated_lateral}

    def node_territory(self, node):
        return (node or {}).get("territory_id")

    def _territory_is_inactive(self, territory_id):
        """A closed territory can never run another action again."""
        if not territory_id:
            return False
        record = (self.data.get("territories") or {}).get(territory_id)
        if not record:
            return False
        return (record.get("status") == "budget_exhausted"
                or record.get("mode") == "reference_only")

    def _action_in_inactive_territory(self, action):
        return self._territory_is_inactive(self.action_territory(action))

    def _cross_domain_leap_allowed(self):
        """Shared global gate for every new de-anchored leap.

        A leap may only open while no other cross-domain work is in flight and
        the bridge cadence cooldown has elapsed.  Deferred territory actions in
        an exhausted/reference-only territory are unrunnable and must never
        block the whole campaign; lateral audits are outside this gate.
        """
        if self.workflow.config.get("drain_cross_domain"):
            return False
        for action in self.workflow.store.actions(("pending", "deferred", "waiting_external")):
            if action["status"] == "deferred" and self._action_in_inactive_territory(action):
                continue
            payload = action.get("payload") or {}
            if payload.get("expansion_mode") == "deanchored_leap":
                return False
            if self.nodes.get(payload.get("node_id"), {}).get("zone") == "speculative_horizon":
                return False
            if action["kind"] == "verify_bridge" and not (
                    payload.get("lateral_audit") or payload.get("bridge_scope") == "lateral"):
                return False
        completed = int(self.workflow.state.get("actions_used", 0))
        last = int(self.data.get("last_leap_actions", 0))
        required = int(self.workflow.config.get("bridge_cadence_actions", BRIDGE_CADENCE_ACTIONS))
        return completed - last >= required

    def action_territory(self, action):
        payload = action.get("payload") or {}
        # Lateral audits pair two already-established areas; they are never
        # charged to (or frozen by) one territory's ledger.
        if payload.get("lateral_audit") is True or payload.get("bridge_scope") == "lateral":
            return None
        return self.node_territory(self.nodes.get(payload.get("node_id")))

    def territory_nodes(self, territory_id):
        return [node for node in self.nodes.values() if node.get("territory_id") == territory_id]

    def territory_evidence(self, territory_id):
        """Reviewed relevant works with receipts inside one territory."""
        records, seen = [], set()
        for node in self.territory_nodes(territory_id):
            if node.get("zone") != "bridged_domain":
                continue
            paper = self.data.get("papers", {}).get(node.get("work_id"))
            urls = (paper or {}).get("urls") or [node.get("url")]
            for uri in urls:
                if not uri or uri in seen:
                    continue
                review = self.workflow.state["reviews"].get(uri)
                if not review or not is_structural_witness(review) or not review.get("read_ref"):
                    continue
                seen.add(uri)
                records.append(self._evidence_record(node, uri, review))
        records.sort(key=lambda record: (-record["relevance"], str(record["work_id"]), record["url"]))
        return records

    def core_branch_evidence(self, branch, *, min_relevance=.80):
        """Reviewed relevant core works belonging to one distinct core branch."""
        records, seen = [], set()
        for node in self.nodes.values():
            if node.get("branch") != branch or node.get("zone", "core") != "core":
                continue
            paper = self.data.get("papers", {}).get(node.get("work_id"))
            urls = (paper or {}).get("urls") or [node.get("url")]
            for uri in urls:
                if not uri or uri in seen:
                    continue
                review = self.workflow.state["reviews"].get(uri)
                if not review or not is_structural_witness(review) or not review.get("read_ref"):
                    continue
                record = self._evidence_record(node, uri, review)
                if record["relevance"] < min_relevance:
                    continue
                seen.add(uri)
                records.append(record)
        records.sort(key=lambda record: (-record["relevance"], str(record["work_id"]), record["url"]))
        return records

    def _evidence_record(self, node, uri, review):
        relevance = review.get("relevance")
        if type(relevance) not in {int, float}:
            relevance = node.get("relevance")
        if type(relevance) not in {int, float}:
            relevance = 0.0
        record = {"node_id": node["id"], "url": uri,
                  "work_id": review.get("work_id") or uri,
                  "read_ref": review["read_ref"],
                  "excerpt": review.get("source_excerpt", ""),
                  "rationale": review.get("rationale", ""),
                  "title": node.get("title") or "",
                  "query": node.get("query") or "",
                  "relevance": float(relevance)}
        record["text"] = " ".join(str(record[key] or "") for key in
                                  ("title", "query", "rationale", "excerpt"))
        return record

    @staticmethod
    def mechanism_words(record):
        """Non-functional structural tokens drawn from real evidence fields.

        LLM-authored ``rationale`` and the retrieval ``query`` are deliberately
        excluded: shared review boilerplate otherwise creates false lateral
        overlaps.  ``text`` is only a fallback for minimal fixtures.
        """
        values = [record.get("title") or "", record.get("excerpt") or "",
                  record.get("source_excerpt") or ""]
        if not any(str(value).strip() for value in values):
            values = [record.get("text") or ""]
        words = set()
        for value in values:
            words |= non_function_tokens(value)
        return words

    def mechanism_overlap(self, left, right):
        return sorted(self.mechanism_words(left) & self.mechanism_words(right))

    def freeze_horizon(self, root_id, *, neighbors=(), links=(), queries=(), sources=()):
        """Freeze every unverified outward candidate; never enqueue a third hop."""
        root = self.nodes.get(root_id)
        if not root:
            return 0
        frozen = root.setdefault("frozen_horizon_candidates", {"neighbors": [], "links": []})
        if frozen.get("locked"):
            return 0
        frozen.setdefault("neighbors", [])
        frozen.setdefault("links", [])
        frozen.setdefault("queries", [])
        frozen.setdefault("sources", [])
        added = 0
        for neighbor in neighbors:
            if not isinstance(neighbor, dict) or not str(neighbor.get("query") or "").strip():
                continue
            record = {"title": str(neighbor.get("title") or neighbor["query"]),
                      "query": str(neighbor["query"]),
                      "relation": str(neighbor.get("relation") or "related_mechanism"),
                      "relevance": neighbor.get("relevance")}
            if record not in frozen["neighbors"]:
                frozen["neighbors"].append(record)
                added += 1
        for link in links:
            if not isinstance(link, dict) or not str(link.get("url") or "").strip():
                continue
            record = {"url": str(link["url"]), "title": str(link.get("title") or link["url"]),
                      "relation": str(link.get("relation") or "citation")}
            if record not in frozen["links"]:
                frozen["links"].append(record)
                added += 1
        for query in queries:
            if not isinstance(query, str) or not query.strip() or query in frozen["queries"]:
                continue
            frozen["queries"].append(query.strip())
            added += 1
        for row in sources:
            if not isinstance(row, dict) or not str(row.get("url") or "").strip():
                continue
            record = {"url": str(row["url"]), "title": str(row.get("title") or row["url"]),
                      "relevance": row.get("relevance")}
            if record not in frozen["sources"]:
                frozen["sources"].append(record)
                added += 1
        return added

    def horizon_sources(self, action, response, root_id, *, quota=2,
                        min_relevance=HORIZON_MIN_RELEVANCE):
        """Second hop: at most ``quota`` representative external reads per pod.

        Additional neighbours, citations and surplus results are frozen on the pod
        root so no third-hop action can ever be dispatched before verification.
        """
        node = self.nodes[action["payload"]["node_id"]]
        root = self.nodes.get(root_id) or node
        ttl = int(self.workflow.config.get("quarantine_ttl", QUARANTINE_TTL))
        remaining = max(0, quota - self.horizon_read_count(root_id))
        self.freeze_horizon(root_id, neighbors=response.get("neighbors") or [],
                            links=response.get("links") or [],
                            queries=list(response.get("additional_queries") or []))
        seen, surplus = set(), []
        rows = [row for row in (response.get("results") or []) if isinstance(row, dict)]
        rows.sort(key=lambda row: -float(row.get("relevance") or 0.0))
        for row in rows:
            url = str(row.get("url") or "")
            if not url:
                continue
            uri = canonicalize_reference(url)
            if uri in seen:
                continue
            seen.add(uri)
            relevance = row.get("relevance")
            selected = row.get("selection", "read") == "read"
            eligible = selected and (relevance is None or float(relevance) >= min_relevance)
            if eligible and remaining > 0:
                self.source(url, row.get("title") or url, action["action_id"],
                            relevance=relevance, selection="read", zone="speculative_horizon",
                            horizon_root=root_id, horizon_ttl=max(0, ttl - 1))
                remaining -= 1
            else:
                surplus.append(row)
        self.freeze_horizon(root_id, sources=surplus)
        return remaining

    def leap_expand(self, node_id, parent=None, trigger="branch_stagnation", limit=2, extra=None):
        """First hop: de-anchored external topic retrieval from a bottleneck node."""
        node = self.nodes.get(node_id)
        if not node or node.get("zone", "core") not in HARVEST_ZONES:
            return None
        anchors = extract_forbidden_anchors(self.workflow.config)
        sequence = self.data.setdefault("leap_sequences", {})
        generation = int(sequence.get(node_id, 0))
        sequence[node_id] = generation + 1
        node["leap_count"] = int(node.get("leap_count", 0)) + 1
        launch_node = {"node_id": node_id, "kind": node.get("kind"),
                       "branch": node.get("branch"), "title": node.get("title")}
        # A topic node carries no URL of its own, so a leaping bottleneck would
        # otherwise hand the bridge audit an empty anchor.  Name the reviewed
        # work that actually grounds this branch.
        source = self.core_source_anchor(node)
        core_witness = None
        if source:
            record = self.workflow.state.get("sources", {}).get(source["url"], {})
            core_witness = {"work_id": source["work_id"], "url": source["url"],
                            "title": record.get("title") or "",
                            "read_ref": source["read_ref"]}
        hypothesis = {"launch_node": launch_node, "core_witness": core_witness,
                      "source_node_id": node_id,
                      # Legacy keys project strictly from the split witness.
                      "source_work_id": (core_witness or {}).get("work_id", ""),
                      "source_url": (core_witness or {}).get("url", ""),
                      "source_title": (core_witness or {}).get("title", ""),
                      "external_domain": "", "structural_mechanism": "", "isomorphism_claim": ""}
        hypothesis.update(extra or {})
        payload = {"node_id": node_id, "generation": generation, "parent": parent,
                   "expansion_mode": "deanchored_leap", "leap_trigger": trigger,
                   "leap_limit": int(limit), "bridge_hypothesis": hypothesis,
                   "forbidden_anchors": anchors,
                   "negative_bridges": [{"query": entry.get("query"), "external_domain": entry.get("external_domain")}
                                        for entry in self.workflow.state.get("negative_bridges", [])]}
        action_id = self.workflow.store.enqueue(
            "expand", payload, identity=[node_id, "deanchored_leap", generation])
        self.bind(action_id, node_id)
        self.data["last_leap_actions"] = int(self.workflow.state.get("actions_used", 0))
        self.workflow.emit({"kind": "traversal_deanchored_leap", "node_id": node_id,
                            "trigger": trigger, "action_id": action_id})
        return action_id

    def _negative_bridge_keys(self, payload=None):
        keys = set()
        entries = list(self.workflow.state.get("negative_bridges", []))
        entries.extend((payload or {}).get("negative_bridges") or [])
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            for key in ("query", "external_domain"):
                value = query_key(str(entry.get(key) or ""))
                if value:
                    keys.add(value)
        return keys

    def _blocked_by_negative_memory(self, query, keys):
        key = query_key(query)
        return any(key == candidate or key in candidate or candidate in key
                   for candidate in keys if len(candidate) >= 4)

    def _deanchored_neighbors(self, action, response):
        anchors = action["payload"].get("forbidden_anchors")
        if anchors is None:
            anchors = extract_forbidden_anchors(self.workflow.config)
        negatives = self._negative_bridge_keys(action["payload"])
        limit = max(1, min(2, int(action["payload"].get("leap_limit") or 2)))
        hypothesis = dict(action["payload"].get("bridge_hypothesis") or {})
        source_node = self.nodes[action["payload"]["node_id"]]
        accepted = 0
        neighbors = response.get("neighbors", [])
        if not isinstance(neighbors, list) or any(not isinstance(neighbor, dict) for neighbor in neighbors):
            raise ValueError("neighbors must be a list of objects")
        for neighbor in neighbors:
            query = neighbor.get("query")
            if not isinstance(query, str) or not query.strip():
                raise ValueError("neighbor needs a non-empty query")
            anchor = contains_forbidden_anchor(query, anchors)
            if anchor:
                raise ValueError("deanchored_leap query contains forbidden core domain anchor")
            relevance = neighbor.get("relevance")
            if type(relevance) not in {int, float} or not 0 <= relevance <= 1:
                raise ValueError("neighbor relevance must be a number between 0 and 1")
            if relevance < HORIZON_MIN_RELEVANCE:
                # Never rewrite the AI's honest score; simply keep a sub-floor
                # structural guess out of the pod so it cannot become orphaned
                # work that no precision boundary will ever dispatch.
                self.workflow.emit({"kind": "deanchored_leap_rejected", "query": query,
                                    "relevance": relevance,
                                    "reason": "below the speculative-horizon relevance floor"})
                continue
            if accepted >= limit:
                self.freeze_horizon(source_node["id"], queries=[query])
                continue
            if outcome_blocked(neighbor.get("title") or query, query, self.workflow.state):
                self.workflow.emit({"kind": "deanchored_leap_blocked", "query": query,
                                    "reason": "append-only negative bridge or probe ledger"})
                continue
            if query_identity(query) in self.data["queries"]:
                self.data["duplicates"] += 1
                continue
            topic = {**hypothesis, "source_node_id": source_node["id"],
                     "source_url": source_node.get("url") or hypothesis.get("source_url", ""),
                     "external_domain": str(neighbor.get("title") or query),
                     "structural_mechanism": str(neighbor.get("relation")
                                                 or hypothesis.get("structural_mechanism") or ""),
                     "isomorphism_claim": query}
            node_fields = {
                "zone": "speculative_horizon",
                "horizon_ttl": int(self.workflow.config.get("quarantine_ttl", QUARANTINE_TTL)),
                "bridge_hypothesis": topic,
                "frozen_horizon_candidates": {"neighbors": [], "links": [], "queries": [], "sources": []},
                "leap_trigger": action["payload"].get("leap_trigger"),
            }
            self.search(query, self.workflow.config["routes"][0]["id"], "root",
                        parent=action["action_id"], title=neighbor.get("title"), relevance=relevance,
                        relation="speculative_leap", node_fields=node_fields)
            identity = query_identity(query)
            node_id = self.data["queries"][identity][0]
            self.nodes[node_id]["zone"] = "speculative_horizon"
            self.nodes[node_id]["horizon_root"] = node_id
            self.nodes[node_id]["horizon_ttl"] = int(self.workflow.config.get("quarantine_ttl", QUARANTINE_TTL))
            accepted += 1
            self.workflow.emit({"kind": "speculative_horizon_opened", "node_id": node_id,
                                "query": query, "external_domain": topic["external_domain"]})
        return accepted

    def expand(self, node_id, parent=None):
        node = self.nodes[node_id]
        if node.get("zone", "core") in FENCED_ZONES:
            return None
        action_id = self.workflow.store.enqueue("expand", {"node_id": node_id,
            "generation": node["expansions"], "parent": parent, "expansion_mode": "outward"},
            identity=[node_id, "neighbors", node["expansions"]])
        return self.bind(action_id, node_id)

    def neighbors(self, action, response, *, node_fields=None):
        before = len(self.nodes)
        parent_node = self.nodes[action["payload"]["node_id"]]
        neighbors = response.get("neighbors", [])
        if not isinstance(neighbors, list) or any(not isinstance(neighbor, dict) for neighbor in neighbors):
            raise ValueError("neighbors must be a list of objects")
        with self.batch_mutation():
            for neighbor in neighbors:
                if not self.admits(parent_node, neighbor):
                    continue
                relevance = neighbor.get("relevance")
                if type(relevance) not in {int, float} or not 0 <= relevance <= 1:
                    raise ValueError("neighbor relevance must be a number between 0 and 1")
                query = neighbor.get("query")
                if not isinstance(query, str) or not query.strip():
                    raise ValueError("neighbor needs a non-empty query")
                move = neighbor.get("move")
                if action["payload"].get("expansion_mode") == "outward" or move is not None:
                    if (not isinstance(move, dict) or any(not isinstance(move.get(key), str)
                            or not move[key].strip() for key in ("axis", "from", "to"))
                            or move["from"].strip().casefold() == move["to"].strip().casefold()):
                        raise ValueError("outward neighbor needs a distinct axis/from/to move")
                self.search(query, self.workflow.config["routes"][0]["id"], "root",
                    parent=action["action_id"], title=neighbor.get("title"), relevance=relevance,
                    relation=neighbor.get("relation", "nearby_topic"), move=move,
                    node_fields=node_fields)
        if action["kind"] == "expand":
            self.data["empty_expansions"] = self.data["empty_expansions"] + 1 if len(self.nodes) == before else 0

    def expanded(self, action, response):
        if not response.get("rationale"):
            raise ValueError("neighbor expansion needs a rationale")
        if type(response.get("has_more", False)) is not bool:
            raise ValueError("has_more must be boolean")
        if action["payload"].get("expansion_mode") == "deanchored_leap":
            accepted = self._deanchored_neighbors(action, response)
            node = self.nodes[action["payload"]["node_id"]]
            node["expansions"] += 1
            return accepted
        self.neighbors(action, response)
        node = self.nodes[action["payload"]["node_id"]]
        node["expansions"] += 1
        if response.get("has_more"):
            self.expand(node["id"], action["action_id"])
        return None

    def _high_value_core_node(self):
        """Newest reviewed core/bridged topic with genuine verbatim evidence."""
        candidates = []
        for node in self.nodes.values():
            if node["kind"] != "topic" or not node["visits"]:
                continue
            if node.get("zone", "core") not in HARVEST_ZONES:
                continue
            if self._territory_is_inactive(self.node_territory(node)):
                continue
            reviewed = [self.paper_review(member) for member in self.nodes.values()
                        if member["kind"] == "source" and member.get("branch") == node["branch"]]
            relevant = [review for review in reviewed
                        if review.get("decision") == "relevant" and review.get("read_ref")]
            if not relevant:
                continue
            candidates.append((float(node.get("relevance") or 0.0), self.local_reward_trail(node), node["id"], node))
        if not candidates:
            return None
        return min(candidates, key=lambda item: (
            int(item[3].get("leap_count", 0)),
            -item[0],
            -self.local_reward_trail(item[3]),
            hashlib.sha256(str(item[2]).encode()).hexdigest()))[3]

    def _reviewed_work_nodes(self, work_id, uri):
        """Graph nodes that carry a reviewed work (all alias URLs of its group)."""
        urls = {uri}
        urls.update(self.data.get("papers", {}).get(work_id, {}).get("urls") or [])
        return [node for node in self.nodes.values()
                if (work_id and node.get("work_id") == work_id) or node.get("url") in urls]

    def _core_evidence_ranked(self, *, exclude_works=(), prefer_url=None, branch=None):
        """Reviewed relevant core works ordered strongest-first.

        Ranking uses the AI's own relevance verdict first, then the pheromone
        trail that accumulated on the work's nodes, then the verbatim depth of
        the receipt and visit counts.  Ties break on the declared work identity,
        never on the ASCII order of the URL: lexical URL ordering silently
        favoured ``https://github.com/...`` over every ``arxiv.org``/``doi.org``
        paper in a live dsv4.1f campaign because ``'g' > 'd' > 'a'``.
        """
        preferred_uri = canonicalize_reference(prefer_url) if prefer_url else None
        preferred_work = None
        if preferred_uri:
            paper = self.paper_for_url(preferred_uri)
            preferred_work = paper.get("work_id") if paper else None
        ranked = []
        for uri, review in self.workflow.state["reviews"].items():
            if not is_structural_witness(review) or not review.get("read_ref"):
                continue
            if self.review_zone(uri, review) != "core":
                continue
            work_id = review.get("work_id") or uri
            if work_id in exclude_works:
                continue
            nodes = self._reviewed_work_nodes(work_id, uri)
            if branch is not None and not any(node.get("branch") == branch for node in nodes):
                continue
            relevance = review.get("relevance")
            if type(relevance) not in {int, float}:
                relevance = max((node.get("relevance") for node in nodes
                                 if type(node.get("relevance")) in {int, float}), default=0.0)
            preferred = bool((preferred_work and work_id == preferred_work)
                             or (preferred_uri and uri == preferred_uri))
            record = {"url": uri, "work_id": work_id, "read_ref": review["read_ref"],
                      "excerpt": review.get("source_excerpt", ""), "preferred": preferred}
            rank = (not preferred, -float(relevance),
                    -max((self.local_reward_trail(node) for node in nodes), default=0.0),
                    -ACCESS_DEPTH.get(review_access_state(review) or "", 0),                    -sum(int(node.get("visits") or 0) for node in nodes),
                    str(work_id), uri)
            ranked.append((rank, record))
        ranked.sort(key=lambda item: item[0])
        return [record for _, record in ranked]

    def core_relevant_evidence(self, *, exclude_works=(), prefer_url=None):
        """Best reviewed core work with a real read_ref (used as the bridge source anchor)."""
        records = self._core_evidence_ranked(exclude_works=exclude_works, prefer_url=prefer_url)
        return records[0] if records else None

    def core_source_anchor(self, node):
        """Concrete reviewed core work that grounds a leap from ``node``.

        Topic nodes have no URL; the anchor is the strongest reviewed work on
        the node's own branch.  A source node prefers its own work group.
        """
        records = self._core_evidence_ranked(branch=node.get("branch"))
        if node.get("kind") == "source" and node.get("work_id"):
            own = [record for record in records if record["work_id"] == node["work_id"]]
            if own:
                records = own
        return records[0] if records else None

    def _bridge_cadence_leap(self):
        """Dedicated bridge walkers keep probing even before any branch dries up."""
        workers = self.data["workers"].values()
        if not any(worker.get("role") == "bridge" for worker in workers):
            return False
        if not self._cross_domain_leap_allowed():
            return False
        source = self._high_value_core_node()
        if source is None:
            return False
        return bool(self.leap_expand(source["id"], trigger="bridge_cadence"))

    def refine(self):
        active = [action for action in self.workflow.store.actions(("pending", "waiting_external", "deferred"))
                  if not (action["status"] == "deferred"
                          and self._action_in_inactive_territory(action))]
        if any(action["kind"] == "expand" for action in active):
            return False
        if self._bridge_cadence_leap():
            return True
        limit = self.workflow.limits()["expand"]
        if ((limit is not None and self.workflow.state["usage"].get("expand", 0) >= limit)
                or self.data["empty_expansions"] >= self.workflow.config.get("plateau_patience", 2)):
            return False
        topics = [node for node in self.nodes.values() if node["kind"] == "topic" and node["visits"]
                  and node.get("zone", "core") not in FENCED_ZONES]
        if not topics:
            return False
        node = min(topics, key=lambda node: (node["expansions"], node["depth"], node["id"]))
        self.expand(node["id"])
        return True

    def local_trail(self, node):
        elapsed = self.data["tick"] - node["marked_at"]
        return node["pheromone"] * (1 - self.workflow.config.get("evaporation", .1)) ** elapsed

    def local_reward_trail(self, node):
        stored = float(node.get("reward_trail", 0.0))
        if stored <= 0.0:
            return 0.0
        elapsed = max(0, self.data["tick"] - int(node.get("reward_marked_at", 0)))
        return stored * (1 - self.workflow.config.get("evaporation", .1)) ** elapsed

    def ancestor_reward_trail(self, node, *, max_hops=3, gamma=0.65):
        """Aggregate positive stigmergy along the discovery parent chain (MMAS-capped)."""
        _, parents, _ = self._topology()
        total = self.local_reward_trail(node)
        frontier = list(parents.get(node["id"], []))
        seen = {node["id"], "origin"}
        for hop in range(1, max_hops + 1):
            if not frontier:
                break
            next_level = []
            best_hop = 0.0
            for pid in frontier:
                if pid in seen or pid not in self.nodes:
                    continue
                seen.add(pid)
                best_hop = max(best_hop, self.local_reward_trail(self.nodes[pid]))
                next_level.extend(parents.get(pid, []))
            total += (gamma ** hop) * best_hop
            frontier = next_level
        return min(5.0, total)

    def deposit_reward(self, node_id, amount, *, max_hops=3, gamma=0.65):
        """Reinforce a fruitful node and its upstream topic corridor."""
        if amount <= 0.0 or node_id not in self.nodes:
            return
        _, parents, _ = self._topology()
        tick = self.data["tick"]
        queue = deque([(node_id, 0)])
        seen = {node_id}
        while queue:
            current_id, hop = queue.popleft()
            if current_id != "origin":
                current = self.nodes[current_id]
                updated = min(5.0, self.local_reward_trail(current) + (gamma ** hop) * amount)
                current["reward_trail"] = round(updated, 6)
                current["reward_marked_at"] = tick
            if hop < max_hops:
                for pid in parents.get(current_id, []):
                    if pid not in seen and pid in self.nodes:
                        seen.add(pid)
                        queue.append((pid, hop + 1))

    def _work_members(self):
        cache = getattr(self, "_work_members_cache", None)
        if cache is None or getattr(self, "_work_members_count", -1) != len(self.nodes):
            cache = {}
            for member in self.nodes.values():
                wid = member.get("work_id")
                if wid:
                    cache.setdefault(wid, []).append(member)
            self._work_members_cache = cache
            self._work_members_count = len(self.nodes)
        return cache

    def paper_visits(self, node):
        work_id = node.get("work_id")
        if not work_id:
            return node["visits"]
        members = self._work_members().get(work_id)
        if not members:
            return node["visits"]
        return sum(member["visits"] for member in members)

    def trail(self, node):
        work_id = node.get("work_id")
        if not work_id:
            return self.local_trail(node)
        members = self._work_members().get(work_id)
        if not members:
            return self.local_trail(node)
        return sum(self.local_trail(member) for member in members)

    # ---- Role-aware scheduling and directed lineage momentum ----

    def _role_affinity(self, worker, node, action, worker_depth, worker_branch, descendant):
        role = worker.get("role") or "forager"
        mode = worker.get("mode") or self._default_mode(role)
        zone = node.get("zone", "core")
        expansion_mode = action["payload"].get("expansion_mode")
        wave = self.data["wave"]
        depth = node["depth"]
        if role == "forager":
            score = 0.0
            same_branch = worker_branch not in {"origin", "", None} and node["branch"] == worker_branch
            if descendant or (same_branch and depth >= worker_depth):
                score += 1.25
            if mode == "DEEPEN" and depth <= worker_depth - 2:
                score -= 1.60
            if zone == "speculative_horizon":
                score -= 1.50
            return score
        if role == "scout":
            outward = action["kind"] == "expand" and expansion_mode == "outward" and zone in HARVEST_ZONES
            if (action["kind"] == "search" and depth >= wave) or outward:
                return 0.95
            return 0.0
        if role == "auditor":
            inner_search = action["kind"] == "search" and depth < wave
            retry = bool(action["payload"].get("cooldown") or action["payload"].get("retry_of"))
            if action["kind"] in {"verify_bridge", "read"} or inner_search or retry:
                return 1.20
            return 0.0
        if role == "bridge":
            if expansion_mode == "deanchored_leap" or zone == "speculative_horizon":
                return 1.80
            return 0.0
        return 0.0

    def _deep_forager_protected(self, worker, inside):
        """A forager mid-descent with pending descendants must never be yanked back.

        Spec: only deep (depth >= 2), ``DEEPEN`` foragers that still own a
        executable descendant task are protected from the global ``oldest``
        guard.  Every other walker may fill inner gaps as before.
        """
        if (worker.get("role") or "forager") != "forager":
            return False
        if (worker.get("mode") or "PATROL") != "DEEPEN":
            return False
        node = self.nodes.get(worker["node"])
        if not node or node["depth"] < 2:
            return False
        return any(self.is_directed_descendant(worker["node"],
                                               self.nodes[action["payload"]["node_id"]]["id"])
                   for action in inside if action["payload"]["node_id"] in self.nodes)

    def _verify_bridge_executor(self, workers):
        for role in ("auditor", "bridge"):
            for agent_id, _ in workers:
                if (self.data["workers"][agent_id].get("role") or "") == role:
                    return agent_id
        return workers[0][0] if workers else None

    def _is_horizon_or_leap(self, action):
        """De-anchored leaps and quarantine pods are fenced by the TTL, not by the core wave."""
        if action["payload"].get("expansion_mode") == "deanchored_leap":
            return True
        node = self.nodes.get(action["payload"].get("node_id"))
        return bool(node and node.get("zone") == "speculative_horizon")

    def _horizon_executor(self, workers):
        """One dedicated bridge walker (then any LEAP walker) owns a whole pod end-to-end."""
        for agent_id, _ in workers:
            if (self.data["workers"][agent_id].get("role") or "") == "bridge":
                return agent_id
        for agent_id, worker in workers:
            if (worker.get("mode") or "") == "LEAP":
                return agent_id
        return None

    def _stamp_choice(self, action, agent_id, decision, continuous):
        action["payload"]["agent_id"] = agent_id
        if action["kind"] == "search" and self.workflow.config.get("ai_search_decisions"):
            action["payload"]["search_decision_version"] = 1
        if continuous:
            self.data["continuous_dispatches"] = self.data.get("continuous_dispatches", 0) + 1
            if action["kind"] == "search":
                self.data["continuous_search_dispatches"] = self.data.get("continuous_search_dispatches", 0) + 1
        action["payload"]["routing_decision"] = decision
        self.data["workers"][agent_id]["decision"] = decision
        from .actions import encoded
        self.workflow.store.db.execute("UPDATE actions SET payload=? WHERE action_id=?",
                                      (encoded(action["payload"]), action["action_id"]))

    def _choose_territory(self, candidates, workers, waiting, continuous):
        """Dispatch exactly one task inside an independent territory, if any."""
        territories = self.data.get("territories") or {}
        if not territories:
            return None
        actions = [action for action in candidates if self.action_territory(action)]
        if not actions:
            return None
        by_territory = {}
        for action in actions:
            by_territory.setdefault(self.action_territory(action), []).append(action)
        waiting_by_territory = Counter(self.action_territory(action) for action in waiting
                                       if self.action_territory(action))
        waiting_frontier_by_territory = Counter(
            self.action_territory(action) for action in waiting
            if self.action_territory(action) and action["kind"] != "read")
        for territory_id in sorted(by_territory,
                                   key=lambda key: (int((territories.get(key) or {}).get("actions_used") or 0), key)):
            territory = territories.get(territory_id)
            if not territory or territory.get("status") not in {None, "active"}:
                continue
            free = [(key, value) for key, value in workers
                    if value.get("territory_id") == territory_id]
            if not free:
                continue
            budget = action_budget(territory)
            used = int(territory.get("actions_used") or 0)
            if used + waiting_by_territory[territory_id] >= budget:
                territory["status"] = "budget_exhausted"
                for action in self.workflow.store.actions(("pending", "deferred")):
                    if self.action_territory(action) == territory_id:
                        self.workflow.store.update(action["action_id"], "deferred")
                self.workflow.emit({"kind": "territory_budget_exhausted",
                                    "territory_id": territory_id, "actions_used": used,
                                    "action_budget": budget})
                continue
            depth_of = lambda action: int(self.nodes[action["payload"]["node_id"]].get("territory_depth") or 0)
            # A source read closes the evidence loop of the previous topic layer:
            # it admits at the topic's own wave, not one layer deeper.
            effective_depth = lambda action: (max(1, depth_of(action) - 1)
                                              if action["kind"] == "read" else depth_of(action))
            repeat_expand = lambda action: (action["kind"] == "expand"
                and int(self.nodes[action["payload"]["node_id"]].get("expansions") or 0) >= 1)
            wave = int(territory.get("wave") or 1)
            inside = [action for action in by_territory[territory_id]
                      if effective_depth(action) <= wave and not repeat_expand(action)]
            frontier = [action for action in by_territory[territory_id]
                        if action["kind"] != "read" and not repeat_expand(action)]
            frontier_inside = [action for action in frontier if depth_of(action) <= wave]
            if not frontier_inside:
                if waiting_frontier_by_territory[territory_id]:
                    # An in-flight search/expand will open the next local topic layer.
                    continue
                deepest = max([depth_of(action) for action in by_territory[territory_id]
                               if not repeat_expand(action)], default=wave)
                while not frontier_inside and wave < deepest:
                    wave += 1
                    frontier_inside = [action for action in frontier if depth_of(action) <= wave]
                    inside = [action for action in by_territory[territory_id]
                              if effective_depth(action) <= wave and not repeat_expand(action)]
                territory["wave"] = wave
                if not inside:
                    territory["status"] = "saturated"
                    self.workflow.emit({"kind": "territory_saturated",
                                        "territory_id": territory_id, "wave": wave})
                    continue
            reads = [action for action in inside if action["kind"] == "read"]
            searches = [action for action in inside if action["kind"] == "search"]
            frontier_rank = lambda item: (
                1 if (item["kind"] in {"search", "read"}
                      and int(self.nodes[item["payload"]["node_id"]].get("visits") or 0) == 0) else 0,
                0 if item["kind"] == "expand" else 1,
                depth_of(item),
                float(self.nodes[item["payload"]["node_id"]].get("relevance") or 0.0),
                -item["seq"])
            if reads and ((used + waiting_by_territory[territory_id]) % 2 == 1 or not searches):
                # Alternate search and close reading so fresh evidence is screened
                # for lateral links before the territory expands again.  Sub-agents
                # dispatch in pairs, so in-flight work counts toward the phase.
                action = max(reads, key=lambda item: (
                    float(self.nodes[item["payload"]["node_id"]].get("relevance") or 0.0), -item["seq"]))
            else:
                pool = [action for action in inside if action["kind"] != "read"] or inside
                action = max(pool, key=frontier_rank)
            if depth_of(action) > wave:
                # Record the layer the territory has actually reached even when a
                # source read was admitted one layer early as same-layer closure.
                wave = territory["wave"] = depth_of(action)
            node = self.nodes[action["payload"]["node_id"]]
            agent_id = max(free, key=lambda pair: (int(pair[1].get("completed") or 0), pair[0]))[0]
            decision = {"policy": "continuous-frontier-v1" if continuous else "locality-v1",
                "coverage_lane": "territory_probe", "tick": self.data["tick"],
                "reason": "independent territory sub-agent advances its local wave",
                "coverage_guard": False,
                "selected": {"action_id": action["action_id"], "kind": action["kind"],
                             "seq": action["seq"], "agent_id": agent_id,
                             "from_node": self.data["workers"][agent_id].get("node", territory_id),
                             "node_id": node["id"], "title": node.get("title") or action["kind"],
                             "path": [node["id"]], "hops": 0, "trail": 0.0,
                             "components": {}, "score": 0.0},
                "alternatives": [],
                "gates": {"eligible_actions": len(candidates), "busy_nodes": 0,
                          "free_workers": len(free), "scope_and_lease_allowed": len(actions),
                          "inside_wave": len(inside), "wave": wave,
                          "territory_id": territory_id}}
            return action, decision
        return None

    def choose(self, eligible):
        if getattr(self, "_dirty_distances", False):
            self._distances(force=True)
        answered = [action for action in eligible if action["status"] == "waiting_external"]
        if answered:
            return min(answered, key=lambda action: action["seq"]), "resume reserved walker"
        self._sync_workers()
        waiting = self.workflow.store.actions(("waiting_external",))
        busy_workers = {action["payload"].get("agent_id") for action in waiting}
        busy_nodes = {action["payload"].get("node_id") for action in waiting}
        workers = [(key, value) for key, value in self.data["workers"].items() if key not in busy_workers]
        continuous = self.workflow.config.get("continuous_traversal", False)
        candidates = [action for action in eligible
                      if action["payload"].get("node_id") in self.nodes
                      and action["payload"].get("node_id") not in busy_nodes
                      and self._in_scope(self.nodes[action["payload"]["node_id"]])]
        if not workers or not candidates:
            return None, "waiting for a walker or a precision boundary"
        # Dual-anchor bridge verification outranks every other queue item and is
        # routed straight to a free auditor (then a bride, then any walker).
        verify = [action for action in candidates if action["kind"] == "verify_bridge"]
        if verify:
            # Only a genuine core walker may own a domain bridge audit; when
            # every core walker is busy the request must fall through to the
            # territory lanes instead of stamping the ``None`` executor.
            core_workers = [(key, value) for key, value in workers
                            if not value.get("territory_id")]
            agent_id = self._verify_bridge_executor(core_workers)
            if agent_id is not None:
                action = min(verify, key=lambda action: action["seq"])
                node = self.nodes[action["payload"]["node_id"]]
                decision = {"policy": "continuous-frontier-v1" if continuous else "locality-v1",
                    "coverage_lane": "bridge_audit", "tick": self.data["tick"],
                    "reason": "dual-anchor bridge verification has the highest priority",
                    "coverage_guard": False,
                    "selected": {"action_id": action["action_id"], "kind": action["kind"],
                                 "seq": action["seq"], "agent_id": agent_id,
                                 "from_node": node["id"], "node_id": node["id"],
                                 "title": node.get("title") or action["kind"],
                                 "path": [node["id"]], "hops": 0, "trail": 0.0,
                                 "components": {}, "score": 0.0},
                    "alternatives": [],
                    "gates": {"eligible_actions": len(eligible), "busy_nodes": len(busy_nodes),
                              "free_workers": len(workers), "scope_and_lease_allowed": len(candidates),
                              "inside_wave": len(candidates), "wave": self.data["wave"]}}
                self._stamp_choice(action, agent_id, decision, continuous)
                return action, decision["reason"]
        # Independent territories are driven only by their own sub-agents, on
        # their own local wave and independent action budget.  They are tried
        # before the core frontier so a saturated core can never block them.
        territory_dispatch = self._choose_territory(candidates, workers, waiting, continuous)
        if territory_dispatch is not None:
            action, decision = territory_dispatch
            self._stamp_choice(action, decision["selected"]["agent_id"], decision, continuous)
            return action, decision["reason"]
        candidates = [action for action in candidates if not self.action_territory(action)]
        workers = [(key, value) for key, value in workers if not value.get("territory_id")]
        core_waiting = [action for action in waiting if not self.action_territory(action)]
        max_pending = int(self.workflow.config.get("max_pending", 4))
        if continuous and len(core_waiting) >= max_pending:
            return None, "core pending quota is full; territory lanes stay independent"
        if not workers or not candidates:
            return None, "waiting for a walker or a precision boundary"
        inside = [action for action in candidates
                  if self.nodes[action["payload"]["node_id"]]["depth"] <= self.data["wave"]
                  or self._is_horizon_or_leap(action)]
        lane = None
        if continuous:
            inside, lane = self.continuous_candidates(candidates, inside, workers)
        if not inside:
            if any(self.nodes[action["payload"]["node_id"]]["depth"] <= self.data["wave"]
                   for action in waiting):
                return None, "waiting for the current layer"
            self.data["wave"] += self.workflow.config.get("step_size", 1)
            self.workflow.emit({"kind": "traversal_wave_advanced", "reason": "open the next graph layers"})
            return self.choose(eligible)
        if continuous:
            # The quarantine TTL is the hard radius fence for a pod; the bridge
            # walker drives its leap, both hops and the closing audit without
            # waiting for the core wave or the search/read interleave cadence.
            horizon_work = [action for action in inside if self._is_horizon_or_leap(action)]
            agent_id = self._horizon_executor(workers) if horizon_work else None
            if agent_id:
                action = min(horizon_work, key=lambda action: action["seq"])
                node = self.nodes[action["payload"]["node_id"]]
                decision = {"policy": "continuous-frontier-v1",
                    "coverage_lane": "horizon_probe" if node.get("zone") in QUARANTINE_ZONES else "bridge_leap",
                    "tick": self.data["tick"],
                    "reason": "de-anchored leap and horizon hops bypass the core wave shell",
                    "coverage_guard": False,
                    "selected": {"action_id": action["action_id"], "kind": action["kind"],
                                 "seq": action["seq"], "agent_id": agent_id,
                                 "from_node": self.data["workers"][agent_id]["node"],
                                 "node_id": node["id"], "title": node.get("title") or action["kind"],
                                 "path": [node["id"]], "hops": 0, "trail": 0.0,
                                 "components": {}, "score": 0.0},
                    "alternatives": [],
                    "gates": {"eligible_actions": len(eligible), "busy_nodes": len(busy_nodes),
                              "free_workers": len(workers), "scope_and_lease_allowed": len(candidates),
                              "inside_wave": len(inside), "wave": self.data["wave"]}}
                self._stamp_choice(action, agent_id, decision, continuous)
                return action, decision["reason"]
        counter = self.workflow.store.get("traversal_selection_count", 0)
        self.workflow.store.put("traversal_selection_count", counter + 1)
        targets = {action["payload"]["agent_id"]: action["payload"]["node_id"] for action in waiting}
        blocked_hosts = Counter(urlsplit(node.get("url", "")).netloc for node in self.nodes.values()
                                if node["blocked"] and node.get("url"))
        minimum_work = min(worker["completed"] for _, worker in workers)
        precision = self.workflow.config.get("precision", .5)
        patience = int(self.workflow.config.get("stagnation_leap_patience", STAGNATION_LEAP_PATIENCE))
        momentum = float(self.workflow.config.get("lineage_momentum", LINEAGE_MOMENTUM))
        hysteresis = float(self.workflow.config.get("branch_hysteresis", BRANCH_HYSTERESIS))
        pheromone_strength = self.workflow.config.get("pheromone_strength", 1)
        work_trails: dict[str, float] = {}
        for member in self.nodes.values():
            wid = member.get("work_id")
            if wid:
                work_trails[wid] = work_trails.get(wid, 0.0) + self.local_trail(member)
        inside_node_ids = {action["payload"]["node_id"] for action in inside}
        node_trails = {
            nid: (work_trails[self.nodes[nid]["work_id"]]
                  if self.nodes[nid].get("work_id") else self.local_trail(self.nodes[nid]))
            for nid in inside_node_ids
        }
        node_rewards = {nid: self.ancestor_reward_trail(self.nodes[nid]) for nid in inside_node_ids}
        node_hosts = {nid: urlsplit(self.nodes[nid].get("url", "")).netloc for nid in inside_node_ids}
        ranked = []
        for agent_id, worker in workers:
            paths = self.paths_from(worker["node"])
            occupied_branches = Counter(self.nodes[targets.get(key, value["node"])]["branch"]
                for key, value in self.data["workers"].items() if key != agent_id)
            worker_node = self.nodes[worker["node"]]
            worker_depth = worker_node["depth"]
            worker_branch = worker_node["branch"]
            mode = worker.get("mode") or self._default_mode(worker.get("role"))
            active_branch = worker.get("active_branch")
            active_stagnant = (self.branch_stats(active_branch)["stagnant_rounds"] < patience
                               if active_branch not in {None, "", "origin"} else True)
            pending_anchor = worker.get("pending_anchor_parent")
            target_depth = min(self.data["wave"], worker_depth + self.workflow.config.get("step_size", 1))
            for action in inside:
                nid = action["payload"]["node_id"]
                node = self.nodes[nid]
                path = paths[nid]
                node_trail = node_trails[nid]
                rel_delta = (float(node["relevance"]) - precision) if node["relevance"] is not None else 0.0
                descendant = self.is_directed_descendant(worker["node"], nid)
                anchor_child = bool(pending_anchor) and self.is_directed_descendant(pending_anchor, nid, max_hops=1)
                components = {
                    "relevance": 1.40 * rel_delta,
                    "attraction": 0.80 * node_rewards[nid],
                    "pheromone": -pheromone_strength * node_trail,
                    "blocked_host": -2 * (blocked_hosts[node_hosts[nid]] >= 2),
                    "occupancy": -.5 * occupied_branches[node["branch"]],
                    "depth": -abs(node["depth"] - target_depth),
                    "memory": .25 * (action.get("memory_feedback", {}).get("factor", 1) - 1),
                    "distance": 0.0 if (descendant or anchor_child) else -.75 * (len(path) - 1),
                    "workload": -.25 * (worker["completed"] - minimum_work),
                    "momentum": momentum if (descendant or anchor_child) else 0.0,
                    "hysteresis": (-hysteresis if (mode == "DEEPEN" and active_branch not in {"origin", "", None}
                                                   and node["branch"] != active_branch and active_stagnant) else 0.0),
                    "role_affinity": self._role_affinity(worker, node, action, worker_depth,
                                                         worker_branch, descendant)}
                ranked.append({"action_id": action["action_id"], "kind": action["kind"],
                    "seq": action["seq"], "agent_id": agent_id, "from_node": worker["node"],
                    "node_id": nid, "title": node["title"], "path": path,
                    "hops": len(path) - 1, "trail": node_trail,
                    "components": components, "score": sum(components.values())})
        ranked.sort(key=lambda row: (-row["score"], row["seq"], row["agent_id"]))
        guard = lane == "oldest" if continuous else counter % 4 == 3
        chosen = ranked[0]
        if guard:
            oldest = min(inside, key=lambda action: action["seq"])
            rows = [row for row in ranked if row["action_id"] == oldest["action_id"]]
            protected = {agent_id for agent_id, worker in workers
                         if self._deep_forager_protected(worker, inside)}
            rows = [row for row in rows if row["agent_id"] not in protected]
            preferred = [row for row in rows
                         if (self.data["workers"][row["agent_id"]].get("role") or "forager") in {"auditor", "scout"}]
            pool = preferred or rows
            if pool:
                chosen = min(pool, key=lambda row: (row["hops"],
                                                    self.data["workers"][row["agent_id"]]["completed"],
                                                    row["agent_id"]))
            else:
                # Every free walker is a forager mid-descent: skip this guard beat
                # so it can finish the productive stream; a later auditor sweeps.
                guard = False
        reason = "oldest reachable frontier fills an inner gap" if guard else "local graph distance, shared pheromone and walker spread"
        action = next(action for action in inside if action["action_id"] == chosen["action_id"])
        agent_id = chosen["agent_id"]
        target = self.nodes[action["payload"]["node_id"]]
        if action["kind"] == "search" and target.get("zone", "core") in QUARANTINE_ZONES:
            # Convergence windows count core-domain searches only.
            lane = "horizon_probe"
            reason = f"horizon_probe · {reason}"
        elif lane:
            reason = f"{lane} · {reason}"
        alternatives, seen = [], {chosen["action_id"]}
        for row in ranked:
            if row["action_id"] not in seen:
                alternatives.append(row)
                seen.add(row["action_id"])
            if len(alternatives) == 5:
                break
        decision = {"policy": "continuous-frontier-v1" if continuous else "locality-v1",
            "coverage_lane": lane, "tick": self.data["tick"], "reason": reason,
            "coverage_guard": guard, "selected": chosen, "alternatives": alternatives,
            "gates": {"eligible_actions": len(eligible), "busy_nodes": len(busy_nodes),
                "free_workers": len(workers), "scope_and_lease_allowed": len(candidates),
                "inside_wave": len(inside), "wave": self.data["wave"]}}
        self._stamp_choice(action, agent_id, decision, continuous)
        return action, reason

    def continuous_candidates(self, candidates, inside, workers=None):
        """Interleave evidence work, soft-penetrate reinforced corridors, and reserve outer slots."""
        dispatches = self.data.get("continuous_dispatches", 0)
        preferred = ("search", "read", "search", "expand", "search", "read",
                     "search", "read", "search", "expand")[dispatches % 10]
        wave = self.data["wave"]
        step = self.workflow.config.get("step_size", 1)
        precision = self.workflow.config.get("precision", .5)
        depth = lambda action: self.nodes[action["payload"]["node_id"]]["depth"]
        core = lambda action: self.nodes[action["payload"]["node_id"]].get("zone", "core") not in FENCED_ZONES
        # A free bridge/LEAP walker owns the de-anchored leap and its whole pod.
        # The pod is already fenced by quarantine_ttl, so its hops must never
        # wait behind the core search/read interleave cadence.
        horizon_work = [action for action in candidates if self._is_horizon_or_leap(action)]
        if workers is None:
            busy = {action["payload"].get("agent_id")
                    for action in self.workflow.store.actions(("waiting_external",))}
            workers = [(key, value) for key, value in self.data["workers"].items() if key not in busy]
        bridge_free = self._horizon_executor(workers) is not None

        def with_horizon(selected, lane):
            if horizon_work and bridge_free:
                selected = list(selected) + [action for action in horizon_work if action not in selected]
            return selected, lane

        if preferred != "search":
            service = [action for action in inside if action["kind"] == preferred]
            if service:
                return with_horizon(service, preferred)
        # Speculative-horizon probes never drive the core wave or its outer lane.
        searches = [action for action in candidates if action["kind"] == "search" and core(action)
                    and depth(action) <= wave + step]
        if not searches:
            return with_horizon(inside, "oldest" if dispatches % 4 == 3 else None)
        frontier = max(depth(action) for action in searches)
        lane = ("outer", "inner", "outer", "inner", "oldest")[self.data.get("continuous_search_dispatches", 0) % 5]
        inner = [action for action in searches if depth(action) <= wave]
        horizon = [action for action in inside if action["kind"] == "search" and not core(action)]
        if lane == "inner":
            # Soft wave bypass: allow strongly reinforced high-relevance frontier nodes into inner competition.
            reinforced = [
                action for action in searches
                if depth(action) == wave + 1
                and (self.nodes[action["payload"]["node_id"]]["relevance"] or 0.0) >= max(0.85, precision + 0.20)
                and self.ancestor_reward_trail(self.nodes[action["payload"]["node_id"]]) >= 0.40
            ]
            if inner or reinforced:
                return with_horizon(inner + [a for a in reinforced if a not in inner] + horizon, lane)
        elif lane != "outer" and inner:
            return with_horizon(inner + horizon, lane)
        if frontier > wave:
            self.data["wave"] = frontier
            self.workflow.emit({"kind": "traversal_wave_advanced",
                                "reason": "reserved outer search opens the next discovered layer"})
        return with_horizon([action for action in searches if depth(action) == frontier] + horizon, "outer")

    def _in_scope(self, node):
        """Whether a node's queued work may be dispatched.

        Core traversal keeps the campaign precision boundary.  Nodes admitted
        through the cross-domain sandbox instead obey the contract that admitted
        them (``HORIZON_MIN_RELEVANCE``): speculative pods are fenced by the
        quarantine TTL, and a verified bridge promotes work whose external
        relevance legitimately sits below the original core precision.  Applying
        ``precision`` here would strand those actions forever (live dsv4.1f audit:
        a 0.50 external topic/read under precision 0.55 never dispatched).
        Falsified pods are sealed and never dispatch again.
        """
        zone = node.get("zone", "core")
        if zone in SEALED_ZONES:
            return False
        relevance = node["relevance"]
        if relevance is None:
            return True
        if zone in {*QUARANTINE_ZONES, "bridged_domain"}:
            return relevance >= HORIZON_MIN_RELEVANCE
        return relevance >= self.workflow.config.get("precision", .5)

    def branch_stats(self, branch):
        stats = self.data.setdefault("branch_stats", {})
        return stats.setdefault(branch or "origin",
                                {"stagnant_rounds": 0, "searches": 0, "leaps_triggered": 0})

    def _worker_for_action(self, action):
        agent_id = action["payload"].get("agent_id")
        return self.data["workers"].get(agent_id) if agent_id else None

    def branch_leap_in_flight(self, branch):
        for action in self.workflow.store.actions(("pending", "deferred", "waiting_external")):
            if action["status"] == "deferred" and self._action_in_inactive_territory(action):
                continue
            node = self.nodes.get(action["payload"].get("node_id"))
            if not node or node.get("branch") != branch:
                continue
            if action["payload"].get("expansion_mode") == "deanchored_leap":
                return True
            if node.get("zone") == "speculative_horizon":
                return True
        return False

    def record_branch_yield(self, action, *, total_results, duplicate_or_known, novel_selected):
        """Local depletion detector: two low-yield rounds flip DEEPEN into LEAP."""
        node = self.nodes.get(action["payload"]["node_id"])
        if node.get("zone", "core") not in HARVEST_ZONES:
            return None
        branch = node["branch"]
        stats = self.branch_stats(branch)
        stats["searches"] += 1
        patience = int(self.workflow.config.get("stagnation_leap_patience", STAGNATION_LEAP_PATIENCE))
        ratio_limit = float(self.workflow.config.get("stagnation_dup_ratio", STAGNATION_DUP_RATIO))
        worker = self._worker_for_action(action)
        total = max(1, int(total_results))
        dup_ratio = max(0, int(duplicate_or_known)) / total
        if node["depth"] >= 2 and (int(novel_selected) == 0 or dup_ratio > ratio_limit):
            stats["stagnant_rounds"] += 1
        elif int(novel_selected) >= 1 and dup_ratio <= ratio_limit:
            stats["stagnant_rounds"] = 0
            if worker and worker.get("mode") == "LEAP":
                worker["mode"] = "DEEPEN" if (worker.get("role") or "forager") == "forager" else self._default_mode(worker.get("role"))
                worker["branch_stagnation"] = 0
        if stats["stagnant_rounds"] < patience:
            return stats
        if worker:
            worker["mode"] = "LEAP"
            worker["branch_stagnation"] = stats["stagnant_rounds"]
        if (stats["leaps_triggered"] < 2 and not self.branch_leap_in_flight(branch)
                and self._cross_domain_leap_allowed()):
            action_id = self.leap_expand(node["id"], parent=action["action_id"], trigger="branch_stagnation")
            if action_id:
                stats["leaps_triggered"] += 1
                self.workflow.emit({"kind": "branch_stagnation_leap", "branch": branch,
                                    "node_id": node["id"], "stagnant_rounds": stats["stagnant_rounds"],
                                    "action_id": action_id})
        return stats

    def finish(self, action, failed=False):
        node_id = action["payload"]["node_id"]
        node = self.nodes[node_id]
        inhibition_step = 1.5 if failed else 1.0
        node["pheromone"] = self.local_trail(node) + inhibition_step
        node["marked_at"] = self.data["tick"]
        node["visits"] += 1
        node["blocked"] = failed or node["blocked"]
        self.data["tick"] += 1
        agent_id = action["payload"]["agent_id"]
        self._sync_workers()
        worker = self.data["workers"][agent_id]
        worker["node"] = node_id
        worker["completed"] += 1
        worker["path"].append(node_id)
        if node.get("branch") and node["branch"] != "origin" and node.get("zone", "core") in HARVEST_ZONES:
            worker["active_branch"] = node["branch"]
        if action["kind"] == "search" and not failed:
            worker["pending_anchor_parent"] = node_id
        elif action["kind"] != "search":
            worker["pending_anchor_parent"] = None
        agent = self.workflow.coordinator.agents[agent_id]
        agent.current_node = node_id
        self.workflow.emit({"kind": "traversal_visited", "node_id": node_id,
            "agent_id": agent_id, "depth": node["depth"], "reason": action["kind"]})
        if (failed and node["depth"] <= 1 and action["kind"] == "search"
                and node.get("transient_retries", 0) < int(self.workflow.config.get(
                    "transient_seed_retries", TRANSIENT_SEED_RETRIES))):
            self._retry_transient_seed(action, node)

    def _retry_transient_seed(self, action, node):
        """One cooled-down retry for a shallow seed before it can be frozen forever."""
        node["transient_retries"] = int(node.get("transient_retries", 0)) + 1
        node["blocked"] = False
        payload = {key: value for key, value in action["payload"].items()
                   if key not in {"agent_id", "routing_decision", "retry_of", "retry_root", "search_decision_version"}}
        payload["retry_of"] = action["action_id"]
        payload["retry_root"] = action["payload"].get("retry_root", action["action_id"])
        payload["cooldown"] = True
        payload["transient_retries"] = node["transient_retries"]
        retry = self.workflow.store.enqueue(
            "search", payload, identity=[action["action_id"], "retry", node["transient_retries"]])
        self.bind(retry, node["id"])
        self.workflow.emit({"kind": "transient_seed_retry_queued", "node_id": node["id"],
                            "action_id": retry, "attempt": node["transient_retries"]})
        return retry

    def status(self):
        if getattr(self, "_dirty_distances", False):
            self._distances(force=True)
        shells = {}
        branches = {}
        active_nodes = [node for node in self.nodes.values() if not node.get("alias_of")]
        for node in active_nodes:
            visited = self.paper_visits(node) > 0
            shell = shells.setdefault(node["depth"], {"depth": node["depth"], "discovered": 0, "visited": 0})
            shell["discovered"] += 1
            shell["visited"] += int(visited)
            branch = branches.setdefault(node["branch"], {"id": node["branch"],
                "title": self.nodes[node["branch"]]["title"], "topics": 0, "searched": 0,
                "sources": 0, "attempted": 0, "relevant": 0, "blocked": 0})
            if node["kind"] == "topic":
                branch["topics"] += 1
                branch["searched"] += int(node["visits"] > 0)
            else:
                branch["sources"] += 1
                branch["attempted"] += int(visited)
                review = self.paper_review(node)
                branch["blocked"] += int(review_access_state(review) == "blocked")
                branch["relevant"] += int(review.get("decision") == "relevant")
        coverage = {key: sum(branch[key] for branch in branches.values()) for key in
                    ("topics", "searched", "sources", "attempted", "relevant", "blocked")}
        max_visited = max((node["depth"] for node in self.nodes.values() if node["visits"]), default=0)
        return {"wave": self.data["wave"], "max_visited_depth": max_visited,
            "max_executed_search_depth": self.data.get("max_executed_search_depth"),
            "coverage_counts": coverage, "branches": list(branches.values()), "tick": self.data["tick"],
            "identified_papers": len(self.data.get("papers", {})),
            "paper_alias_nodes": len(self.nodes) - len(active_nodes), "source_urls": len(self.workflow.state["sources"]),
            "unidentified_sources": sum(node["kind"] == "source" and not node.get("work_id") for node in active_nodes),
            "last_search_assessment": self.data.get("last_search_assessment"),
            "discovered": len(active_nodes), "visited": sum(self.paper_visits(node) > 0 for node in active_nodes),
            "inner_gaps": sum(not self.paper_visits(node) and node["depth"] <= max_visited for node in active_nodes),
            "outside_wave": sum(not self.paper_visits(node) and node["depth"] > self.data["wave"] for node in active_nodes),
            "below_precision": sum(not self._in_scope(node) for node in self.nodes.values()),
            "unexpanded_topics": sum(node["kind"] == "topic" and node["visits"] > 0 and node["expansions"] == 0
                                     for node in self.nodes.values()),
            "duplicates_suppressed": self.data["duplicates"], "shells": sorted(shells.values(), key=lambda shell: shell["depth"]),
            "scope_excluded": len(self.data.get("scope_exclusions", [])),
            "scope": self.workflow.config.get("search_context", {}).get("scope"),
            "outward_moves": [{"node_id": node["id"], **node["move"], "query": node["query"],
                               "searched": node.get("search_completed",
                                                    False if self.workflow.config.get("continuous_traversal") else node["visits"] > 0)}
                              for node in sorted(self.nodes.values(), key=lambda node: (node["depth"], node["id"]))
                              if node.get("move")],
            "zone_counts": self.zone_counts(),
            "horizon_pods": self.horizon_pod_status(),
            "territories": self.territory_status(),
            "lateral_bridges": [dict(item) for item in (self.data.get("lateral_bridges") or [])],
            "negative_lateral_bridges_count": len(self.workflow.state.get("negative_lateral_bridges") or []),
            "branch_stats": {key: dict(value) for key, value in (self.data.get("branch_stats") or {}).items()},
            "parameters": {key: self.workflow.config.get(key, default) for key, default in
                           (("step_size", 1), ("density", 3), ("precision", .5), ("pheromone_strength", 1),
                            ("evaporation", .1), ("quarantine_ttl", QUARANTINE_TTL),
                            ("stagnation_leap_patience", STAGNATION_LEAP_PATIENCE),
                            ("stagnation_dup_ratio", STAGNATION_DUP_RATIO),
                            ("lineage_momentum", LINEAGE_MOMENTUM), ("branch_hysteresis", BRANCH_HYSTERESIS),
                            ("transient_seed_retries", TRANSIENT_SEED_RETRIES))}}

    def territory_status(self):
        status = []
        for territory_id, territory in (self.data.get("territories") or {}).items():
            members = self.territory_nodes(territory_id)
            status.append({
                "territory_id": territory_id,
                "label": territory.get("label"),
                "source_node_id": territory.get("source_node_id"),
                "link_type": territory.get("link_type"),
                "action_budget": action_budget(territory),
                "actions_used": int(territory.get("actions_used") or 0),
                "wave": int(territory.get("wave") or 1),
                "agents": list(territory.get("agents") or []),
                "status": territory.get("status") or "active",
                "mode": territory.get("mode", "autonomous"),
                "discovered_nodes": len(members),
                "visited_nodes": sum(1 for node in members if self.paper_visits(node) > 0),
                "relevant_sources": sum(1 for node in members
                                        if self.paper_review(node).get("decision") == "relevant"),
                "max_territory_depth": max((int(node.get("territory_depth") or 0)
                                            for node in members), default=0),
            })
        return sorted(status, key=lambda row: str(row["territory_id"]))

    def zone_counts(self):
        counts = {zone: 0 for zone in ALL_ZONES}
        for node in self.nodes.values():
            zone = node.get("zone", "core")
            counts[zone] = counts.get(zone, 0) + 1
        return counts

    def horizon_pod_status(self):
        roots = [root for root in dict.fromkeys(node.get("horizon_root") for node in self.nodes.values()
                                                if node.get("horizon_root")) if root in self.nodes]
        if not roots:
            return []
        actions = self.workflow.store.actions()
        status = []
        for root in roots:
            members = {node["id"] for node in self.horizon_pod(root)}
            reads = sum(1 for action in actions if action["kind"] == "read"
                        and action["payload"].get("node_id") in members
                        and action["status"] != "superseded")
            frozen = self.nodes[root].get("frozen_horizon_candidates") or {}
            status.append({"root": root, "zone": self.zone_of(root),
                           "ttl": self.nodes[root].get("horizon_ttl"),
                           "members": len(members), "reads": reads,
                           "frozen": len(frozen.get("neighbors", [])) + len(frozen.get("links", []))
                                     + len(frozen.get("queries", [])) + len(frozen.get("sources", [])),
                           "evidence": len(self.horizon_evidence(root))})
        return status

    def errors(self):
        errors = []
        children = {}
        for edge in self.data["edges"]:
            if edge["from"] not in self.nodes or edge["to"] not in self.nodes:
                errors.append("traversal edge has a missing endpoint")
                continue
            if edge.get("kind") in NON_TREE_EDGE_KINDS:
                continue
            children.setdefault(edge["from"], []).append(edge["to"])
        distances, queue = {"origin": 0}, deque(["origin"])
        while queue:
            parent = queue.popleft()
            for child in children.get(parent, []):
                if child not in distances:
                    distances[child] = distances[parent] + 1
                    queue.append(child)
        if set(distances) != set(self.nodes):
            errors.append("traversal has points unreachable from its origin")
        if any(self.nodes[key]["depth"] != depth for key, depth in distances.items()):
            errors.append("traversal depths differ from shortest graph distances")
        if sum(worker["completed"] for worker in self.data["workers"].values()) != self.workflow.state["actions_used"]:
            errors.append("walker work differs from the completed action count")
        waiting = self.workflow.store.actions(("waiting_external",))
        for field in ("agent_id", "node_id"):
            values = [action["payload"][field] for action in waiting]
            if len(values) != len(set(values)):
                errors.append(f"traversal has duplicate active {field} leases")
        territories = self.data.get("territories") or {}
        for node in self.nodes.values():
            zone = node.get("zone", "core")
            if zone not in ALL_ZONES:
                errors.append(f"traversal node {node['id']} has an undeclared zone")
            if zone == "bridged_domain" and node.get("territory_id") not in territories:
                errors.append(f"bridged_domain node {node['id']} has no registered territory")
            if zone in SEALED_ZONES and int(node.get("horizon_ttl") or 0) != 0:
                errors.append(f"sealed node {node['id']} has a live horizon ttl")
        for territory_id, record in territories.items():
            if (record or {}).get("mode") == "reference_only":
                if record.get("agents"):
                    errors.append(f"reference_only territory {territory_id} retains agents")
                if action_budget(record) != 0:
                    errors.append(f"reference_only territory {territory_id} has a non-zero budget")
        return errors

    def report(self, sources):
        status = self.status()
        label = "真实搜索" if self.workflow.config.get("source_mode", "real") == "real" else "离线夹具"
        lines = [f"# {self.workflow.directory.name} {label} 从原点展开的搜索图", "", self.workflow.config["goal"], "",
            f"当前边界 D{status['wave']}，最深已访问 D{status['max_visited_depth']}。",
            f"已发现 {status['discovered']} 点，已访问 {status['visited']} 点，内层待访 {status['inner_gaps']} 点。",
            f"外侧待访 {status['outside_wave']} 点，阈值外 {status['below_precision']} 点，待展开主题 {status['unexpanded_topics']} 个。",
            f"共享记忆抑制重复发现 {status['duplicates_suppressed']} 次。", "",
            "## 当前采样参数", ""]
        lines.extend(f"- {key} = {value}" for key, value in status["parameters"].items())
        assessment = status.get("last_search_assessment")
        if assessment:
            lines += ["", "## AI 查询与结果选择", "",
                f"提议查询 {assessment['proposed_query']}。实际执行 {assessment['executed_query']}。",
                assessment["query_reason"], assessment["goal_link"], assessment["selection_reason"],
                f"已检查 {assessment['reviewed_count']} 项。{assessment.get('shortfall_reason', '')}",
                "", "| 候选 | 论文标识 | AI 选择 | 相关性 | 判断依据 |", "|---|---|---|---:|---|"]
            for row in assessment["results"]:
                title = row["title"].replace("|", " ")
                reason = row["selection_reason"].replace("|", " ")
                lines.append(f"| [{title}]({row['url']}) | {row.get('work_id', '')} | {row['selection']} | {row['relevance']} | {reason} |")
            lines += ["", "## AI 论文归并", "",
                f"已识别 {status['identified_papers']} 个论文组，待识别来源节点 {status['unidentified_sources']} 个，历史别名节点 {status['paper_alias_nodes']} 个。"]
            for paper in self.data.get("papers", {}).values():
                if len(paper["urls"]) > 1:
                    lines.append(f"- {paper['work_id']} / {len(paper['urls'])} 个入口 / {paper['reason']} / 优选入口 {paper['preferred_url']}")
        coverage = status["coverage_counts"]
        from .actions import encoded as encode_value
        zones = status.get("zone_counts") or {}
        review_zones = Counter(
            self.review_zone(uri, review)
            for uri, review in self.workflow.state["reviews"].items())
        lines += ["", "## 三区作用域与跨域搭桥", "",
            f"核心域节点 {zones.get('core', 0)}，未核验隔离舱 {zones.get('speculative_horizon', 0)}，"
            f"已并网新领域 {zones.get('bridged_domain', 0)}，已证伪封存 {zones.get('falsified_horizon', 0)}。",
            f"内容判定分区计数为 {encode_value(dict(review_zones))}。只有 core 与 bridged_domain 计入核心有效产出。"]
        for pod in status.get("horizon_pods") or []:
            lines.append(f"- 隔离舱 {pod['root']} / {pod['zone']} / 外部精读 {pod['reads']} 次 / "
                         f"已审证据 {pod['evidence']} 篇 / 冻结候选 {pod['frozen']} 项。")
        lines += ["", "## 发现范围内的覆盖与调度", "",
            f"主题搜索 {coverage['searched']}/{coverage['topics']}，来源读取尝试 {coverage['attempted']}/{coverage['sources']}，相关内容 {coverage['relevant']}/{coverage['sources']}，受阻 {coverage['blocked']}。",
            "覆盖分母仅含已发现节点。未知空间的总量和漏检率尚无法测量。",
            "每次完成动作沉积 1 单位信息素，每个完成动作按蒸发率衰减。规范化查询和 URL 查重独立执行。",
            "新调度联合选择个体与任务，评分合计信息素、访问受阻、方向占用、目标层、记忆、关系距离和工作量。",
            "每第四次选点优先服务最早任务，由最近的空闲个体接手。关联路径用于说明任务转移，中间点的搜索另行计数。",
            "", "| 方向 | 搜索主题 | 读取来源 | 相关内容 | 受阻 |", "|---|---:|---:|---:|---:|"]
        lines.extend(f"| {branch['title']} | {branch['searched']}/{branch['topics']} | {branch['attempted']}/{branch['sources']} | {branch['relevant']} | {branch['blocked']} |"
                     for branch in status["branches"])
        lines += ["", "## 最近选点依据", ""]
        for agent_id, worker in self.data["workers"].items():
            decision = worker.get("decision")
            if not decision:
                lines.append(f"- {agent_id} 历史步骤未保存候选评分。")
                continue
            row = decision["selected"]
            lines.append(f"- {agent_id} / {row['title']} / 关系距离 {row['hops']} / 总分 {row['score']:.3f} / 补漏优先 {decision['coverage_guard']} / 分项 {row['components']}")
        lines += ["", "## 各层访问情况", "", "| 图层 | 已发现 | 已访问 | 待访问 |", "|---|---:|---:|---:|"]
        lines.extend(f"| D{shell['depth']} | {shell['discovered']} | {shell['visited']} | {shell['discovered']-shell['visited']} |"
                     for shell in status["shells"])
        lines += ["", "## 个体的访问路径", ""]
        for agent_id, worker in self.data["workers"].items():
            path = " → ".join(self.nodes[node_id]["title"] for node_id in worker["path"][-12:])
            lines.append(f"- {agent_id} 访问动作 {worker['completed']} 次。{path}")
        lines += ["", "## 向外探索的具体转移", ""]
        if self.workflow.config.get("search_context", {}).get("scope"):
            lines.append(self.workflow.config["search_context"]["scope"])
            lines.append(f"宿主范围判定排除 {status['scope_excluded']} 项。候选范围判定与实际内容读取分别记录。")
        for move in status["outward_moves"]:
            lines.append(f"- {move['axis']} / {move['from']} → {move['to']} / {'已搜索' if move['searched'] else '待搜索'}。查询 {move['query']}")
        if not status["outward_moves"]:
            lines.append("本运行尚无带方向记录的外扩转移。图层增长单独按关系跳数记录。")
        lines += ["", "## 当前位置与前沿", ""]
        lines.extend(f"- D{node['depth']} / {'已访问' if node['visits'] else '待访问'} / {node['title']}"
                     for node in self.nodes.values())
        lines += ["", "## 内容读取", ""]
        for source in sources:
            review = source.get("review") or {}
            lines += [f"- {review_access_state(review) or 'pending'} / {review.get('rationale', '待访问')} [{source['title']}]({source['url']})"]
        lines += ["", "## 接续", "", f"停止状态为 {self.workflow.state['stop_reason']}。",
            f"工具调用 {self.workflow.state['tool_calls_used']} / {self.workflow.config.get('tool_budget',64)}，队列状态 {self.workflow.store.counts()}。",
            "层数表示当前发现图的最短关系跳数。前沿保留所有已登记待访点，后续可以继续采样。宿主未报告的 token 与费用保持未知。", ""]
        return "\n".join(lines)

    def snapshot(self, frame):
        status = self.status()
        scale = max(self.data["wave"], max(node["depth"] for node in self.nodes.values()), 1)
        points = []
        branches = list(dict.fromkeys(edge["to"] for edge in self.data["edges"]
                        if edge["from"] == "origin" and self.nodes[edge["to"]]["kind"] == "topic"))
        for node in self.nodes.values():
            fraction = int(node["id"].split("-")[-1][:8], 16) / 0xffffffff if node["id"] != "origin" else 0
            angle = 2 * math.pi * fraction
            if node["branch"] in branches:
                angle = branches.index(node["branch"]) * math.pi * (3 - math.sqrt(5)) - math.pi / 2
                if node["depth"] > 1:
                    angle += (fraction - .5) * 1.2
            radius = .46 * (1 - 2 ** -node["depth"])
            review = self.paper_review(node)
            paper = self.data.get("papers", {}).get(node.get("work_id"), {})
            blocked = review_access_state(review) == "blocked" if paper else node["blocked"]
            state = "blocked" if blocked else "visited" if self.paper_visits(node) else "frontier"
            if node.get("alias_of"):
                state = "alias"
            if not node["visits"] and not self._in_scope(node):
                state = "outside_precision"
            points.append({**node, "x": .5 + radius * math.cos(angle), "y": .5 + radius * math.sin(angle),
                "status": state, "kind": state, "node_type": node["kind"], "source": paper.get("preferred_url", node.get("url", "")),
                "source_aliases": paper.get("urls", [node["url"]] if node.get("url") else []),
                "preferred_url": paper.get("preferred_url"), "group_visits": self.paper_visits(node),
                "content": review.get("rationale", ""), "access_state": review_access_state(review) or "pending",
                "review_decision": review.get("decision", "pending"), "stored_pheromone": node["pheromone"],
                "claims": [], "pheromone": self.trail(node)})
        positions = {point["id"]: point for point in points}
        waiting = {action["payload"].get("agent_id"): action["payload"]["node_id"]
                   for action in self.workflow.store.actions(("waiting_external",))}
        for agent in frame["agents"]:
            worker = self.data["workers"][agent["agent_id"]]
            point = positions[worker["node"]]
            agent.update({"position": {"x": point["x"], "y": point["y"]}, "role": "walker",
                "current_node": worker["node"], "target_node": waiting.get(agent["agent_id"]),
                "routing_decision": worker.get("decision"),
                "status": "waiting_external" if agent["agent_id"] in waiting else "exploring",
                "visits": worker["completed"], "energy": max(0, 1 - self.workflow.state["tool_calls_used"] / self.workflow.config.get("tool_budget", 64))})
        frame.update({"nodes": points, "edges": self.data["edges"], "regions": [], "bridge_links": [],
            "pheromone": {point["id"]: point["pheromone"] for point in points},
            "pheromone_routes": [{"agent_id": agent_id, "nodes": worker["path"][-12:], "strength": 1}
                                 for agent_id, worker in self.data["workers"].items()],
            "traversal": {**status, "rings": [{"depth": depth, "radius": .46 * (1 - 2 ** -depth)} for depth in range(1, scale + 1)]},
            "frontier": status["discovered"] - status["visited"],
            "coverage": status["visited"] / status["discovered"], "coverage_label": "已发现图的访问比例",
            "layout_note": "固定层半径与方向槽位，径向层表示最短关系跳数。直连原点的来源归入原点组。",
            "vector_axes": {"x": "从目标原点外扩", "y": "关系跳数分层"}})
