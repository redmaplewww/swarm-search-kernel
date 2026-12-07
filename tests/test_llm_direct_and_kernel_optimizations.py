"""Unit coverage for the direct-LLM transport and the three kernel optimisations.

All fixtures run in ``tmp_path``; no artifacts/ file is read or written.
"""
from __future__ import annotations

import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
for path in (ROOT, ROOT / "scripts", ROOT / "tests"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from search_domain.campaign import start
from search_domain.host_provider import HostSearchPending
from search_domain.isolated_host import prepare
from search_domain.traversal import Traversal
from search_domain.workflow import ActiveWorkflow
from test_v3_territory_and_lateral import action_by_id, config


class RecordingJudge:
    def __init__(self, rewritten="rewritten unique query"):
        self.calls: list[tuple[str, dict]] = []
        self.rewritten = rewritten

    def __call__(self, instruction, payload):
        self.calls.append((instruction, payload))
        return {"tasks": [{"id": task["id"], "query": self.rewritten,
                           "query_reason": "fixed duplicate or forbidden anchor",
                           "goal_link": "stays inside the requested target"}
                          for task in payload.get("tasks") or []]}


def _queue_search(workflow, node_id, query, identity):
    action_id = workflow.store.enqueue(
        "search", {"node_id": node_id, "provider_id": "host-fixture", "region_id": "root",
                   "query": query, "grammar_version": 1, "search_decision_version": 1},
        identity=identity)
    workflow.traversal.bind(action_id, node_id)
    try:
        workflow.mailbox.prepare(workflow.request(action_by_id(workflow, action_id)))
    except HostSearchPending:
        pass
    workflow.store.update(action_id, "waiting_external")
    return action_id


def _setup_requests(tmp_path, *, query="krylov deflation preconditioner", duplicate=False,
                    zone="core"):
    start(tmp_path, config(continuous_traversal=True, ai_search_decisions=False, max_pending=6))
    workflow = ActiveWorkflow(tmp_path)
    try:
        for action in workflow.store.actions(("waiting_external",)):
            workflow.store.update(action["action_id"], "superseded")
        node = workflow.traversal.add("topic", query, "Topic", "origin", "nearby_topic", .9,
                                      zone=zone)
        action_ids = [_queue_search(workflow, node, query, ["opt", "one"])]
        if duplicate:
            other = workflow.traversal.add("topic", query, "Topic Two", "origin", "nearby_topic", .9)
            action_ids.append(_queue_search(workflow, other, query, ["opt", "two"]))
        workflow.commit()
    finally:
        workflow.close()
    return action_ids


# ------------------------------------------------------------------ prepare fast path
def test_prepare_skips_plan_llm_for_valid_unique_query(tmp_path):
    action_ids = _setup_requests(tmp_path)
    judge = RecordingJudge()
    result = prepare(tmp_path, judge, 10)
    assert judge.calls == [], "a valid unique single-line query must not pay a PLAN round trip"
    plan_path = tmp_path / "isolated_host" / "plans" / f"{action_ids[0]}.json"
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    assert plan["query"] == "krylov deflation preconditioner"
    action = next(item for item in result["actions"] if item["id"] == action_ids[0])
    assert action["tool_input"]["system2_search_query"][0]["q"] == plan["query"]


def test_prepare_calls_plan_llm_for_duplicate_query(tmp_path):
    action_ids = _setup_requests(tmp_path, duplicate=True)
    judge = RecordingJudge()
    prepare(tmp_path, judge, 10)
    assert len(judge.calls) == 1, "exactly the conflicting duplicate needs a planning rewrite"
    called_ids = [task["id"] for task in judge.calls[0][1]["tasks"]]
    assert len(called_ids) == 1 and called_ids[0] in action_ids
    plans = [json.loads((tmp_path / "isolated_host" / "plans" / f"{action_id}.json")
                        .read_text(encoding="utf-8")) for action_id in action_ids]
    assert sum(plan["query"] == "krylov deflation preconditioner" for plan in plans) == 1
    assert sum(plan["query"] == "rewritten unique query" for plan in plans) == 1


def test_prepare_calls_plan_llm_for_forbidden_horizon_anchor(tmp_path):
    action_ids = _setup_requests(tmp_path, query="core anchor method", zone="speculative_horizon")
    request_path = tmp_path / "host_actions" / "requests" / f"{action_ids[0]}.json"
    request = json.loads(request_path.read_text(encoding="utf-8"))
    request["forbidden_anchors"] = ["anchor"]
    request_path.write_text(json.dumps(request), encoding="utf-8")
    judge = RecordingJudge()
    prepare(tmp_path, judge, 10)
    assert len(judge.calls) == 1
    assert [task["id"] for task in judge.calls[0][1]["tasks"]] == [action_ids[0]]
    plan = json.loads((tmp_path / "isolated_host" / "plans" / f"{action_ids[0]}.json")
                      .read_text(encoding="utf-8"))
    assert plan["query"] == "rewritten unique query"


# ------------------------------------------------------------------ mechanism words
def test_mechanism_words_ignore_llm_rationale_boilerplate():
    boilerplate = ("The supplied abstract directly describes an external bridged useful "
                   "method including the same system model and numerical tests.")
    left = {"title": "Krylov deflation preconditioner",
            "excerpt": "subspace recycling accelerates convergence",
            "rationale": boilerplate}
    right = {"title": "Krylov subspace recycling",
             "excerpt": "deflation preconditioner accelerates convergence",
             "rationale": boilerplate}
    left_words = Traversal.mechanism_words(left)
    right_words = Traversal.mechanism_words(right)
    for noise in ("supplied", "abstract", "directly", "describes", "external", "bridged",
                  "useful", "including", "system", "model", "numerical", "tests"):
        assert noise not in left_words and noise not in right_words
    overlap = left_words & right_words
    assert {"krylov", "deflation", "preconditioner", "subspace", "recycling"} <= overlap


def test_mechanism_words_text_fallback_for_minimal_fixture():
    words = Traversal.mechanism_words(
        {"text": "symplectic integrator preserves geometric invariant"})
    assert {"symplectic", "integrator", "preserves", "geometric", "invariant"} <= words


# ------------------------------------------------------------------ retriever cache
def test_retriever_reuses_cached_abstract_without_network(tmp_path, monkeypatch):
    import run_zcode_pinn_campaign as campaign

    abstract = ("This cached abstract is deliberately long enough to satisfy the reuse "
                "threshold and describes the mechanism verbatim. ") * 3
    doi_uri = "https://doi.org/10.1234/cache.test"
    arxiv_uri = "https://arxiv.org/abs/2306.08827"
    cache_path = tmp_path / "openalex_meta_cache.json"
    cache_path.write_text(json.dumps({
        campaign.canonicalize_reference(doi_uri): {
            "title": "Cached DOI Paper", "abstract": abstract, "authors": "A. Author",
            "venue": "Journal", "year": 2024},
        campaign.canonicalize_reference(arxiv_uri): {
            "title": "Cached arXiv Paper", "abstract": abstract, "authors": "B. Author"},
    }), encoding="utf-8")

    retriever = campaign.LiveAcademicWebRetriever(cache_path)

    def forbidden(*args, **kwargs):
        raise AssertionError("network must not be used on a complete cache hit")

    monkeypatch.setattr(campaign, "_http_get", forbidden)

    doi_title, doi_lines = retriever._open_doi_or_paper("10.1234/cache.test", doi_uri)
    assert doi_title == "Cached DOI Paper"
    assert doi_lines[0] == "Title: Cached DOI Paper"
    assert "Abstract" in doi_lines

    arxiv_title, arxiv_lines = retriever._open_arxiv("2306.08827", arxiv_uri)
    assert arxiv_title == "Cached arXiv Paper"
    assert arxiv_lines[0] == "Title: Cached arXiv Paper"
    assert "Abstract" in arxiv_lines
