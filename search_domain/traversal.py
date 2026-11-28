"""Origin-centred graph traversal with shared visit inhibition and separate walkers."""
from collections import Counter, deque
import hashlib
import math
import unicodedata
from urllib.parse import urlsplit

from .evidence import canonicalize_reference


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


def query_key(query):
    return " ".join(unicodedata.normalize("NFKC", query).casefold().split())


class Traversal:
    def __init__(self, workflow):
        self.workflow = workflow
        self.data = workflow.state.setdefault("traversal", {
            "nodes": {}, "edges": [], "tasks": {}, "queries": {}, "workers": {},
            "tick": 0, "wave": workflow.config.get("step_size", 1),
            "duplicates": 0, "empty_expansions": 0})
        if not self.data["nodes"]:
            self.data["nodes"]["origin"] = self._node("origin", workflow.config["goal"], "topic")
        for agent_id in workflow.coordinator.agents:
            self.data["workers"].setdefault(agent_id, {"node": "origin", "path": [], "completed": 0})
        self._distances()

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

    @staticmethod
    def _node(node_id, title, kind, **fields):
        return {"id": node_id, "title": title, "kind": kind, "depth": 0, "branch": node_id,
            "visits": 0, "pheromone": 0, "marked_at": 0, "relevance": None,
            "expansions": 0, "blocked": False, **fields}

    def add(self, kind, value, title, parent, relation, relevance=None):
        identity = canonicalize_reference(value) if kind == "source" else query_key(value)
        node_id = kind + "-" + hashlib.sha256(identity.encode()).hexdigest()[:20]
        if node_id not in self.nodes:
            self.nodes[node_id] = self._node(node_id, title, kind,
                url=identity if kind == "source" else "", query=value if kind == "topic" else "",
                relevance=relevance)
        else:
            self.data["duplicates"] += 1
        edge = {"from": parent, "to": node_id, "kind": relation}
        if parent != node_id and edge not in self.data["edges"]:
            self.data["edges"].append(edge)
        self._distances()
        return node_id

    def _distances(self):
        children = {}
        for edge in self.data["edges"]:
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
        adjacent = {key: [] for key in self.nodes}
        for edge in self.data["edges"]:
            adjacent[edge["from"]].append(edge["to"])
            adjacent[edge["to"]].append(edge["from"])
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
               title=None, relevance=None, relation="nearby_topic", move=None, **ignored):
        identity = query_key(query) + " " + str(continuation or "")
        if identity in self.data["queries"]:
            self.data["duplicates"] += 1
            node_id, action_id = self.data["queries"][identity]
            if relevance is not None:
                previous = self.nodes[node_id]["relevance"]
                self.nodes[node_id]["relevance"] = max(relevance, previous if previous is not None else relevance)
            parent_node = self.data["tasks"].get(parent, "origin")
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
                               self.data["tasks"].get(parent, "origin"), relation, relevance)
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
        identity = query_key(query) + " " + str(action["payload"].get("continuation") or "")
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

    def source(self, url, title, parent_action, relation="search_result", *, relevance=None, selection="read"):
        parent = self.data["tasks"].get(parent_action, "origin")
        paper = self.paper_for_url(url)
        node_id = paper.get("node_id") if paper else None
        if node_id is None:
            node_id = self.add("source", paper["preferred_url"] if paper else url, title,
                               parent, relation, relevance if relevance is not None else self.nodes[parent]["relevance"])
            if paper:
                paper["node_id"] = node_id
                self.nodes[node_id]["work_id"] = paper["work_id"]
        else:
            edge = {"from": parent, "to": node_id, "kind": relation}
            if edge not in self.data["edges"]:
                self.data["edges"].append(edge)
                self._distances()
        if relevance is not None and (selection == "read" or self.nodes[node_id]["relevance"] is None):
            self.nodes[node_id]["relevance"] = relevance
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

    def expand(self, node_id, parent=None):
        node = self.nodes[node_id]
        action_id = self.workflow.store.enqueue("expand", {"node_id": node_id,
            "generation": node["expansions"], "parent": parent, "expansion_mode": "outward"},
            identity=[node_id, "neighbors", node["expansions"]])
        return self.bind(action_id, node_id)

    def neighbors(self, action, response):
        before = len(self.nodes)
        neighbors = response.get("neighbors", [])
        if not isinstance(neighbors, list) or any(not isinstance(neighbor, dict) for neighbor in neighbors):
            raise ValueError("neighbors must be a list of objects")
        for neighbor in neighbors:
            if not self.allows(neighbor):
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
                relation=neighbor.get("relation", "nearby_topic"), move=move)
        if action["kind"] == "expand":
            self.data["empty_expansions"] = self.data["empty_expansions"] + 1 if len(self.nodes) == before else 0

    def expanded(self, action, response):
        if not response.get("rationale"):
            raise ValueError("neighbor expansion needs a rationale")
        if type(response.get("has_more", False)) is not bool:
            raise ValueError("has_more must be boolean")
        self.neighbors(action, response)
        node = self.nodes[action["payload"]["node_id"]]
        node["expansions"] += 1
        if response.get("has_more"):
            self.expand(node["id"], action["action_id"])

    def refine(self):
        active = self.workflow.store.actions(("pending", "waiting_external", "deferred"))
        if any(action["kind"] == "expand" for action in active):
            return False
        limit = self.workflow.limits()["expand"]
        if ((limit is not None and self.workflow.state["usage"].get("expand", 0) >= limit)
                or self.data["empty_expansions"] >= self.workflow.config.get("plateau_patience", 2)):
            return False
        topics = [node for node in self.nodes.values() if node["kind"] == "topic" and node["visits"]]
        if not topics:
            return False
        node = min(topics, key=lambda node: (node["expansions"], node["depth"], node["id"]))
        self.expand(node["id"])
        return True

    def local_trail(self, node):
        elapsed = self.data["tick"] - node["marked_at"]
        return node["pheromone"] * (1 - self.workflow.config.get("evaporation", .1)) ** elapsed

    def paper_visits(self, node):
        work_id = node.get("work_id")
        if not work_id:
            return node["visits"]
        return sum(member["visits"] for member in self.nodes.values() if member.get("work_id") == work_id)

    def trail(self, node):
        work_id = node.get("work_id")
        if not work_id:
            return self.local_trail(node)
        return sum(self.local_trail(member) for member in self.nodes.values() if member.get("work_id") == work_id)

    def choose(self, eligible):
        answered = [action for action in eligible if action["status"] == "waiting_external"]
        if answered:
            return min(answered, key=lambda action: action["seq"]), "resume reserved walker"
        waiting = self.workflow.store.actions(("waiting_external",))
        busy_workers = {action["payload"].get("agent_id") for action in waiting}
        busy_nodes = {action["payload"].get("node_id") for action in waiting}
        workers = [(key, value) for key, value in self.data["workers"].items() if key not in busy_workers]
        candidates = [action for action in eligible if action["payload"]["node_id"] not in busy_nodes
                      and self._in_scope(self.nodes[action["payload"]["node_id"]])]
        if not workers or not candidates:
            return None, "waiting for a walker or a precision boundary"
        inside = [action for action in candidates if self.nodes[action["payload"]["node_id"]]["depth"] <= self.data["wave"]]
        continuous = self.workflow.config.get("continuous_traversal", False)
        lane = None
        if continuous:
            inside, lane = self.continuous_candidates(candidates, inside)
        if not inside:
            if any(self.nodes[action["payload"]["node_id"]]["depth"] <= self.data["wave"]
                   for action in waiting):
                return None, "waiting for the current layer"
            self.data["wave"] += self.workflow.config.get("step_size", 1)
            self.workflow.emit({"kind": "traversal_wave_advanced", "reason": "open the next graph layers"})
            return self.choose(eligible)
        counter = self.workflow.store.get("traversal_selection_count", 0)
        self.workflow.store.put("traversal_selection_count", counter + 1)
        targets = {action["payload"]["agent_id"]: action["payload"]["node_id"] for action in waiting}
        blocked_hosts = Counter(urlsplit(node.get("url", "")).netloc for node in self.nodes.values()
                                if node["blocked"] and node.get("url"))
        minimum_work = min(worker["completed"] for _, worker in workers)
        ranked = []
        for agent_id, worker in workers:
            paths = self.paths_from(worker["node"])
            occupied_branches = Counter(self.nodes[targets.get(key, value["node"])]["branch"]
                for key, value in self.data["workers"].items() if key != agent_id)
            target_depth = min(self.data["wave"], self.nodes[worker["node"]]["depth"] + self.workflow.config.get("step_size", 1))
            for action in inside:
                node = self.nodes[action["payload"]["node_id"]]
                path = paths[node["id"]]
                components = {
                    "pheromone": -self.workflow.config.get("pheromone_strength", 1) * self.trail(node),
                    "blocked_host": -2 * (blocked_hosts[urlsplit(node.get("url", "")).netloc] >= 2),
                    "occupancy": -.5 * occupied_branches[node["branch"]],
                    "depth": -abs(node["depth"] - target_depth),
                    "memory": .25 * (action.get("memory_feedback", {}).get("factor", 1) - 1),
                    "distance": -.75 * (len(path) - 1),
                    "workload": -.25 * (worker["completed"] - minimum_work)}
                ranked.append({"action_id": action["action_id"], "kind": action["kind"],
                    "seq": action["seq"], "agent_id": agent_id, "from_node": worker["node"],
                    "node_id": node["id"], "title": node["title"], "path": path,
                    "hops": len(path) - 1, "trail": self.trail(node),
                    "components": components, "score": sum(components.values())})
        ranked.sort(key=lambda row: (-row["score"], row["seq"], row["agent_id"]))
        guard = lane == "oldest" if continuous else counter % 4 == 3
        chosen = ranked[0]
        if guard:
            oldest = min(inside, key=lambda action: action["seq"])
            chosen = min((row for row in ranked if row["action_id"] == oldest["action_id"]),
                         key=lambda row: (row["hops"], self.data["workers"][row["agent_id"]]["completed"], row["agent_id"]))
        reason = "oldest reachable frontier fills an inner gap" if guard else "local graph distance, shared pheromone and walker spread"
        if lane:
            reason = f"{lane} · {reason}"
        action = next(action for action in inside if action["action_id"] == chosen["action_id"])
        agent_id = chosen["agent_id"]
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
        return action, reason

    def continuous_candidates(self, candidates, inside):
        """Interleave evidence work and leave two of every five search slots for the boundary."""
        dispatches = self.data.get("continuous_dispatches", 0)
        preferred = ("search", "read", "search", "expand", "search", "read",
                     "search", "read", "search", "expand")[dispatches % 10]
        if preferred != "search":
            service = [action for action in inside if action["kind"] == preferred]
            if service:
                return service, preferred
        wave = self.data["wave"]
        step = self.workflow.config.get("step_size", 1)
        depth = lambda action: self.nodes[action["payload"]["node_id"]]["depth"]
        searches = [action for action in candidates if action["kind"] == "search" and depth(action) <= wave + step]
        if not searches:
            return inside, "oldest" if dispatches % 4 == 3 else None
        frontier = max(depth(action) for action in searches)
        lane = ("outer", "inner", "outer", "inner", "oldest")[self.data.get("continuous_search_dispatches", 0) % 5]
        inner = [action for action in searches if depth(action) <= wave]
        if lane != "outer" and inner:
            return inner, lane
        if frontier > wave:
            self.data["wave"] = frontier
            self.workflow.emit({"kind": "traversal_wave_advanced",
                                "reason": "reserved outer search opens the next discovered layer"})
        return [action for action in searches if depth(action) == frontier], "outer"

    def _in_scope(self, node):
        relevance = node["relevance"]
        return relevance is None or relevance >= self.workflow.config.get("precision", .5)

    def finish(self, action, failed=False):
        node_id = action["payload"]["node_id"]
        node = self.nodes[node_id]
        node["pheromone"] = self.local_trail(node) + 1
        node["marked_at"] = self.data["tick"]
        node["visits"] += 1
        node["blocked"] = failed or node["blocked"]
        self.data["tick"] += 1
        agent_id = action["payload"]["agent_id"]
        worker = self.data["workers"][agent_id]
        worker["node"] = node_id
        worker["completed"] += 1
        worker["path"].append(node_id)
        agent = self.workflow.coordinator.agents[agent_id]
        agent.current_node = node_id
        self.workflow.emit({"kind": "traversal_visited", "node_id": node_id,
            "agent_id": agent_id, "depth": node["depth"], "reason": action["kind"]})

    def status(self):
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
                branch["blocked"] += int(review.get("evidence_level") in {"access_blocked", "page_summary"})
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
            "parameters": {key: self.workflow.config.get(key, default) for key, default in
                           (("step_size", 1), ("density", 3), ("precision", .5), ("pheromone_strength", 1), ("evaporation", .1))}}

    def errors(self):
        errors = []
        children = {}
        for edge in self.data["edges"]:
            if edge["from"] not in self.nodes or edge["to"] not in self.nodes:
                errors.append("traversal edge has a missing endpoint")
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
            lines += [f"- {review.get('evidence_level', 'pending')} / {review.get('rationale', '待访问')} [{source['title']}]({source['url']})"]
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
            blocked = review.get("evidence_level") in {"access_blocked", "page_summary"} if paper else node["blocked"]
            state = "blocked" if blocked else "visited" if self.paper_visits(node) else "frontier"
            if node.get("alias_of"):
                state = "alias"
            if not node["visits"] and not self._in_scope(node):
                state = "outside_precision"
            points.append({**node, "x": .5 + radius * math.cos(angle), "y": .5 + radius * math.sin(angle),
                "status": state, "kind": state, "node_type": node["kind"], "source": paper.get("preferred_url", node.get("url", "")),
                "source_aliases": paper.get("urls", [node["url"]] if node.get("url") else []),
                "preferred_url": paper.get("preferred_url"), "group_visits": self.paper_visits(node),
                "content": review.get("rationale", ""), "evidence_level": review.get("evidence_level", "pending"),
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
