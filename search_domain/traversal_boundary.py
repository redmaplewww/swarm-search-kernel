"""Count real frontier work and gate completion on an independent coverage audit."""

from .traversal import query_key
from .evidence import canonicalize_reference


WINDOW_SEARCHES = 40
LOW_WINDOWS = 3
MAX_NEW_PAPERS = 2
MIN_BRANCHES = 3
PROBE_METHODS = {"alternate_query", "backward_citation", "forward_citation"}


def track(workflow):
    return workflow.state.setdefault("boundary", {
        "current": {"searches": 0, "work_ids": [], "branches": [], "new_evidence": 0},
        "windows": [], "low_streak": 0, "searches": {}, "query_keys": {},
        "audit_start": None, "audit": None,
    })


def boundary_status(workflow):
    value = workflow.state.get("boundary", {})
    current = value.get("current", {})
    return {
        "stage": ("complete" if value.get("audit") else "audit_due" if value.get("audit_start") is not None
                  else "sampling"),
        "current_searches": current.get("searches", 0),
        "required_searches": WINDOW_SEARCHES,
        "low_streak": value.get("low_streak", 0),
        "required_low_windows": LOW_WINDOWS,
        "windows": [{"searches": row["searches"], "new_papers": len(row["work_ids"]),
                     "branches": len(row["branches"]), "new_evidence": row["new_evidence"], "low_yield": row["low_yield"]}
                    for row in value.get("windows", [])[-LOW_WINDOWS:]],
    }


def record_search(workflow, action, feedback, useful):
    if feedback.get("cache_reuse"):
        return
    value = track(workflow)
    key = query_key(feedback["query"])
    if key in value["query_keys"]:
        return
    branch = workflow.traversal.nodes[action["payload"]["node_id"]]["branch"]
    lane = action["payload"].get("routing_decision", {}).get("coverage_lane")
    record = {"order": len(value["searches"]) + 1, "query": feedback["query"],
              "branch": branch, "lane": lane, "new_work_ids": sorted(useful)}
    if action["payload"].get("boundary_probe"):
        record["probe"] = action["payload"]["boundary_probe"]
    value["query_keys"][key] = action["action_id"]
    value["searches"][action["action_id"]] = record
    if value["audit_start"] is not None and useful:
        value["audit_start"] = None
        value["low_streak"] = 0
    if lane != "outer":
        return
    current = value["current"]
    current["searches"] += 1
    current["work_ids"] = sorted(set(current["work_ids"]) | useful)
    current["branches"] = sorted(set(current["branches"]) | {branch})
    if current["searches"] < WINDOW_SEARCHES:
        return
    low = (len(current["work_ids"]) <= MAX_NEW_PAPERS and current["new_evidence"] == 0
           and len(current["branches"]) >= MIN_BRANCHES)
    value["windows"].append({**current, "low_yield": low})
    value["low_streak"] = value["low_streak"] + 1 if low else 0
    if value["low_streak"] >= LOW_WINDOWS:
        if value["audit_start"] is None:
            value["audit_start"] = record["order"]
    else:
        value["audit_start"] = None
    value["current"] = {"searches": 0, "work_ids": [], "branches": [], "new_evidence": 0}


def record_evidence(workflow):
    value = track(workflow)
    value["current"]["new_evidence"] += 1
    value["low_streak"] = 0
    value["audit_start"] = None


def queue_probes(workflow, plan):
    """Bind a separate search route to each audited topic before seeing its result."""
    if not workflow.config.get("continuous_traversal") or workflow.state.get("boundary", {}).get("audit"):
        raise ValueError("an open continuous traversal is required")
    rows = plan.get("probes")
    if not isinstance(rows, list) or not rows or any(not isinstance(row, dict) for row in rows):
        raise ValueError("the probe plan must contain search requests")
    completed = {action["action_id"]: action for action in workflow.store.actions(("completed",))
                 if action["kind"] == "search"}
    prepared = []
    seen = set()
    for row in rows:
        query, method, reason = row.get("query"), row.get("method"), row.get("rationale")
        anchor = completed.get(row.get("parent_action_id"))
        if not anchor or method not in PROBE_METHODS or any(
                not isinstance(text, str) or not text.strip() for text in (query, reason)):
            raise ValueError("each probe needs a completed parent search, an independent method and a rationale")
        key = query_key(query) + " "
        if key in seen or key in workflow.traversal.data["queries"]:
            raise ValueError("a probe must introduce a distinct query")
        seen.add(key)
        source = canonicalize_reference(row.get("source_url") or "")
        if method != "alternate_query" and workflow.state["reviews"].get(source, {}).get("decision") != "relevant":
            raise ValueError("citation probes require an already verified source anchor")
        prepared.append((query, anchor, {"method": method, "rationale": reason, "source_url": source}))
    ids = []
    for query, anchor, probe in prepared:
        payload = anchor["payload"]
        action_id = workflow.search(query, payload["provider_id"], payload["region_id"], parent=anchor["action_id"])
        action = next(action for action in workflow.store.actions(("pending",)) if action["action_id"] == action_id)
        action["payload"]["boundary_probe"] = probe
        from .actions import encoded
        workflow.store.db.execute("UPDATE actions SET payload=? WHERE action_id=?", (encoded(action["payload"]), action_id))
        ids.append(action_id)
    return ids


def certify(workflow, audit):
    """Accept a coverage review only with real post-window probes for every sampled branch."""
    if not workflow.config.get("continuous_traversal"):
        raise ValueError("boundary certification requires continuous traversal")
    value = track(workflow)
    start = value["audit_start"]
    if start is None or value["low_streak"] < LOW_WINDOWS:
        raise ValueError("the required low-yield windows are not current")
    branches = {branch for window in value["windows"][-LOW_WINDOWS:] for branch in window["branches"]}
    branches.update(node["branch"] for node in workflow.traversal.nodes.values()
                    if node.get("kind") == "topic" and node.get("depth", 0) > 0
                    and workflow.traversal._in_scope(node))
    note = audit.get("coverage_review")
    if not isinstance(note, str) or not note.strip() or audit.get("unresolved_high_value") != []:
        raise ValueError("the coverage audit requires a review and explicit closure of high-value gaps")
    scopes = audit.get("branch_reviews")
    if not isinstance(scopes, dict) or not branches <= set(scopes) or not all(
            isinstance(reason, str) and reason.strip() for reason in scopes.values()):
        raise ValueError("the audit must explain coverage for every sampled boundary branch")
    probes = audit.get("probes")
    if not isinstance(probes, list) or any(not isinstance(item, dict) for item in probes):
        raise ValueError("the audit must identify independently executed probes")
    checked = set()
    methods = set()
    for item in probes:
        probe = value["searches"].get(item.get("action_id"))
        method = item.get("method")
        if (not probe or probe["order"] <= start or probe["new_work_ids"] or method not in PROBE_METHODS
                or probe.get("probe", {}).get("method") != method
                or not isinstance(item.get("rationale"), str) or not item["rationale"].strip()):
            raise ValueError("each probe needs a successful post-window search and a grounded route")
        checked.add(probe["branch"])
        methods.add(method)
    if not branches <= checked or methods != PROBE_METHODS:
        raise ValueError("audit coverage requires alternate queries and both directions of citation probes across branches")
    if any(workflow.traversal._in_scope(workflow.traversal.nodes[action["payload"]["node_id"]])
           for action in workflow.store.actions(("pending", "deferred", "waiting_external"))
           if action["kind"] in {"search", "read", "expand"}):
        raise ValueError("the reachable search, evidence or expansion queue still has open work")
    value["audit"] = audit
    workflow.state["stop_reason"] = "boundary_yield_verified"
    if workflow.state.get("host_execution"):
        workflow.state["host_execution"]["status"] = "boundary_yield_verified"
