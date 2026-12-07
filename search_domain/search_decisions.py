"""Validate host AI decisions, then apply them to the durable traversal queue."""
from .evidence import canonicalize_reference
from .traversal import HORIZON_MIN_RELEVANCE


CONTRACT = (
    "Return search_assessment{executed_query,query_reason,goal_link,selection_reason,"
    "reviewed_count,shortfall_reason,work_groups[{work_id,urls[],preferred_url,reason}]}, "
    "results[{title,url,snippet,in_scope,scope_reason,work_id,relevance(0..1),"
    "selection=read|alias|defer|exclude,selection_reason}], raw_ref, neighbors[], usage. "
    "Before searching, use AI judgment to preserve or correct the proposed query against the ORIGINAL goal "
    "and scope. Execute executed_query with the actual host search tool and save its genuine response. "
    "Review the available result pool BEFORE limiting selections. Identify works across mirrors, stable "
    "identifiers, repository and document URLs. Use stable work IDs and reuse known_papers IDs. Select one "
    "reading entry per work based on relevance, evidence value and access. Density targets useful distinct works "
    "selected for reading after candidate assessment. Preserve every examined row with "
    "its decision and rationale. Record all considered rows in reviewed_count. For fewer selections, "
    "explain shortfall_reason and propose a corrected neighbor query when retrieval drifted. "
    "work_groups may include known URLs to reconcile existing queued aliases, with an explicit reason. "
    "The saved catalogs provide additional known identities when the bounded context is insufficient. "
    "Ground identity in titles, authors, stable identifiers and saved evidence. Source-content review uses its own reading receipts."
)


def validate_search_decision(workflow, action, response, *, horizon=False, bridged=False):
    """Validate host AI search decisions, optionally in horizon-probe or territory mode.

    Horizon probes are the second half of a de-anchored leap: the judged pool is
    outside the original domain on purpose.  ``in_scope`` still has to be
    answered honestly, but an out-of-scope row may be selected for reading when
    it is structurally relevant (relevance >= 0.40) to the bridge hypothesis;
    the kernel never silently rewrites the AI verdict.

    ``bridged`` marks a search inside an independent verified territory.  It
    behaves like the horizon probe for scope honesty but keeps the full reading
    density: a territory must be able to deepen across its own field.
    """
    assessment = response.get("search_assessment")
    if not isinstance(assessment, dict):
        raise ValueError("host AI search_assessment is required by this request")
    for key in ("executed_query", "query_reason", "goal_link", "selection_reason"):
        if not isinstance(assessment.get(key), str) or not assessment[key].strip():
            raise ValueError(f"search_assessment requires {key}")
    rows = response.get("results")
    if (not isinstance(rows, list) or type(assessment.get("reviewed_count")) is not int
            or assessment["reviewed_count"] != len(rows)):
        raise ValueError("reviewed_count must include every submitted result decision")
    raw_ref = response.get("raw_ref", "")
    raw_path = (workflow.directory / raw_ref).resolve()
    if workflow.directory.resolve() not in raw_path.parents or not raw_path.is_file():
        raise ValueError("AI search decisions require a saved genuine raw_ref")
    import json
    from .campaign import strings
    from .traversal import contains_forbidden_anchor, extract_forbidden_anchors
    raw_text = " ".join(strings(json.loads(raw_path.read_text(encoding="utf-8"))))
    if assessment["executed_query"] not in raw_text:
        raise ValueError("executed_query must occur in the saved host tool receipt")
    if horizon:
        anchor = contains_forbidden_anchor(assessment["executed_query"],
                                           extract_forbidden_anchors(workflow.config))
        if anchor:
            raise ValueError("horizon probe executed_query contains forbidden core domain anchor")
    if bridged:
        # A verified territory is an independent research space: core anchors are
        # allowed to recur in its own vocabulary; only the honest scope answer is
        # still required (handled per-row below).
        pass
    groups, seen_urls, selected, anchors = {}, set(), set(), set()
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("url"), str):
            raise ValueError("each result decision requires a URL")
        uri = canonicalize_reference(row["url"])
        if uri in seen_urls or row["url"] not in raw_text:
            raise ValueError("result URLs must be unique and grounded in raw_ref")
        seen_urls.add(uri)
        if type(row.get("in_scope")) is not bool:
            raise ValueError("AI result decisions require in_scope")
        if row.get("selection") not in {"read", "alias", "defer", "exclude"}:
            raise ValueError("unknown AI result selection")
        if not row.get("selection_reason") or not row.get("scope_reason"):
            raise ValueError("AI result decisions require selection and scope reasons")
        relevance = row.get("relevance")
        if type(relevance) not in {int, float} or not 0 <= relevance <= 1:
            raise ValueError("each result requires an AI relevance between 0 and 1")
        if not row["in_scope"]:
            if not (horizon or bridged):
                if row["selection"] != "exclude":
                    raise ValueError("out-of-scope results must be excluded")
            elif row["selection"] not in {"read", "defer"}:
                raise ValueError("out-of-scope horizon results may only be read or deferred")
            elif row["selection"] == "read" and relevance < HORIZON_MIN_RELEVANCE:
                raise ValueError("out-of-scope horizon reads require structural relevance >= 0.40")
        if row["selection"] == "exclude":
            continue
        work_id = row.get("work_id")
        if not isinstance(work_id, str) or not work_id.strip():
            raise ValueError("retained results require an AI work_id")
        group = groups.setdefault(work_id, {"work_id": work_id, "urls": [],
            "preferred_url": None, "reason": row["selection_reason"]})
        group["urls"].append(uri)
        if row["selection"] in {"read", "defer"}:
            anchors.add(work_id)
        if row["selection"] == "read":
            if work_id in selected:
                raise ValueError("AI must select only one reading entry per work")
            selected.add(work_id)
            group["preferred_url"] = uri
            group["reason"] = row["selection_reason"]
    request_path = workflow.mailbox._path("requests", action["action_id"])
    density = (json.loads(request_path.read_text(encoding="utf-8")).get("max_results", workflow.config.get("density", 3))
               if request_path.is_file() else workflow.config.get("density", 3))
    if horizon:
        # Second hop reads at most two representative external works per pod.
        density = min(density, 2)
    if bridged:
        # A verified territory keeps the full configured reading density.
        density = int(density)
    if len(selected) > density:
        raise ValueError("AI reading selection exceeds the requested work density")
    if len(selected) < density and not assessment.get("shortfall_reason"):
        raise ValueError("AI must explain the shortfall in distinct useful works")
    known = workflow.state["sources"]
    for group in assessment.get("work_groups", []):
        if (not isinstance(group, dict) or not group.get("work_id") or not group.get("reason")
                or not isinstance(group.get("urls"), list) or not group["urls"]):
            raise ValueError("work_groups require work_id, urls and reason")
        urls = [canonicalize_reference(uri) for uri in group["urls"]]
        if any(uri not in seen_urls and uri not in known for uri in urls):
            raise ValueError("work grouping references an undiscovered URL")
        preferred = canonicalize_reference(group.get("preferred_url", ""))
        if preferred not in urls:
            raise ValueError("preferred work entry must belong to its declared URLs")
        current = groups.setdefault(group["work_id"], {**group, "urls": []})
        current["urls"] = list(dict.fromkeys(current["urls"] + urls))
        if current.get("preferred_url") not in {None, preferred}:
            raise ValueError("work selection and preferred URL disagree")
        current.update(preferred_url=preferred, reason=group["reason"])
    for group in groups.values():
        previous = workflow.traversal.data.get("papers", {}).get(group["work_id"], {})
        if (not previous and group["work_id"] not in anchors
                and not any(uri in known for uri in group["urls"])):
            raise ValueError("new work aliases require a selected or deferred work entry")
        group["preferred_url"] = group["preferred_url"] or previous.get("preferred_url") or group["urls"][0]
    return assessment, list(groups.values())


def apply_search_decision(workflow, action, response, *, horizon=False, bridged=False):
    assessment, groups = validate_search_decision(workflow, action, response,
                                                  horizon=horizon, bridged=bridged)
    graph = workflow.traversal
    for group in groups:
        graph.group_paper(group)
    for source in workflow.state["sources"].values():
        paper = graph.paper_for_url(source["url"])
        if paper:
            source.update(work_id=paper["work_id"], preferred_url=paper["preferred_url"])
    executed = assessment["executed_query"].strip()
    graph.record_executed_query(action, executed)
    record = {**assessment, "action_id": action["action_id"], "proposed_query": action["payload"]["query"],
        "results": response["results"], "raw_ref": response["raw_ref"]}
    graph.data["last_search_assessment"] = record
    workflow.emit({"kind": "ai_search_decided", "action_id": action["action_id"],
        "query": executed, "search_assessment": record,
        "reason": assessment["selection_reason"]})
    return record


def apply_horizon_search_decision(workflow, action, response):
    """Second hop of a de-anchored leap: external works may stay relevant."""
    return apply_search_decision(workflow, action, response, horizon=True)


def apply_bridged_search_decision(workflow, action, response):
    """Search inside an independent verified territory: full density, own scope."""
    return apply_search_decision(workflow, action, response, bridged=True)
