import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from search_domain import traversal_boundary as boundary
from search_domain.campaign import start
from search_domain.isolated_host import CodexJudgment, JUDGE, PLAN, anchor_search_results, finish, prepare, reprocess_saved
from search_domain.workflow import ActiveWorkflow
from test_isolated_host import URL, candidate_decision, save_native
from test_traversal import settings


@pytest.mark.skipif(not shutil.which("node"), reason="host driver runs in JavaScript")
def test_host_ignores_batch_cap_and_resumes_after_meter_failure():
    driver = Path(__file__).parent / "scripts" / "run_isolated_host.js"
    subprocess.run(["node", "-e", """
const fs = require("node:fs");
const assert = require("node:assert/strict");
const run = eval(fs.readFileSync(process.argv[1], "utf8"));
let prepares = 0, finishes = 0, failedReads = 0, nativeReads = 0;
const weekly = {baseline: 12, ceiling: 17, resetsAt: 1796195034};
const tools = {
  async mcp__codex_app__get_usage_limits() {
    failedReads++;
    throw Error("temporary timeout");
  },
  async exec_command({cmd}) {
    const phase = cmd.match(/'search_domain.isolated_host' '([^']+)'/)[1];
    let output = {};
    if (phase === "prepare") {
      prepares++;
      if (finishes === 5) assert.match(cmd, /'--limit' '1' /);
      output = prepares === 2 ? {actions: [], stop_reason: "time_slice_exhausted", progress: 3}
        : {actions: [{id: String(prepares)}], stop_reason: "host_actions_pending"};
    }
    if (phase === "finish") output = {completed: [String(++finishes)], failed: {}};
    if (phase === "usage") output = {requests: finishes, input_tokens: finishes * 10};
    if (phase === "weekly-usage") {
      nativeReads++;
      output = {windowDurationMins: 10080, resetsAt: weekly.resetsAt,
        usedPercent: finishes >= 6 ? 17 : finishes === 5 ? 16 : 12};
    }
    return {output: JSON.stringify(output), exit_code: 0};
  },
};
const progress = [];
run(tools, {
  run: "fixture", weekly, batches: 1,
  onProgress: update => progress.push(update),
}).then(result => {
  assert.equal(finishes, 6);
  assert.equal(prepares, 7);
  assert.equal(result.status, "weekly_budget_paused");
  assert.equal(result.usage.input_tokens, 60);
  assert.equal(progress.length, 8);
  assert.equal(failedReads, 1);
  assert.ok(nativeReads > 6);
}).catch(error => { console.error(error); process.exitCode = 1; });
""", str(driver)], check=True, timeout=15)


def test_outer_search_gets_a_slot_while_inner_evidence_waits(tmp_path):
    start(tmp_path, settings(continuous_traversal=True, request_budget=1, read_budget=1,
                             expansion_budget=1))
    workflow = ActiveWorkflow(tmp_path)
    try:
        traversal = workflow.traversal
        workflow.state["usage"].update(search=7, read=6, expand=8)
        assert all(workflow.limits()[kind] is None for kind in ("search", "read", "expand"))
        with workflow.store.transaction():
            traversal.data["wave"] = 1
            traversal.data["continuous_dispatches"] = 0
            traversal.data["continuous_search_dispatches"] = 0
            d1 = traversal.add("topic", "inner", "inner", "origin", "neighbor")
            d2 = traversal.add("topic", "outward", "outward", d1, "neighbor")
            d3 = traversal.add("topic", "farther", "farther", d2, "neighbor")
            read = {"kind": "read", "payload": {"node_id": d1}}
            outer = {"kind": "search", "payload": {"node_id": d2}}
            farther = {"kind": "search", "payload": {"node_id": d3}}
            selected, lane = traversal.continuous_candidates([read, outer, farther], [read])
            assert (selected, lane, traversal.data["wave"]) == ([outer], "outer", 2)
            traversal.data["continuous_dispatches"] = 1
            selected, lane = traversal.continuous_candidates([read, outer, farther], [read, outer])
            assert (selected, lane) == ([read], "read")
    finally:
        workflow.close()


def test_exact_identity_anchors_ai_ranked_read_selection():
    rows = [
        {"candidate_id": "a", "work_id": "model-new", "selection": "read", "relevance": .95},
        {"candidate_id": "b", "work_id": "model-new", "selection": "read", "relevance": .85},
        {"candidate_id": "c", "work_id": "other", "selection": "read", "relevance": .8},
        {"candidate_id": "d", "work_id": "unanchored", "selection": "alias", "relevance": .7},
    ]
    assert anchor_search_results(rows, {"a": "doi:known"}, 1) == 1
    assert [(row["work_id"], row["selection"]) for row in rows] == [
        ("doi:known", "read"), ("doi:known", "alias"), ("other", "defer"), ("unanchored", "defer"),
    ]


def test_boundary_needs_actual_distinct_searches_and_independent_review(monkeypatch):
    monkeypatch.setattr(boundary, "WINDOW_SEARCHES", 3)
    branches = ("a", "b", "c")
    methods = ("alternate_query", "forward_citation", "backward_citation")
    workflow = SimpleNamespace(state={}, config={"continuous_traversal": True},
                               traversal=SimpleNamespace(nodes={b: {"branch": b} for b in branches}),
                               store=SimpleNamespace(actions=lambda _: []))

    def search(index, name, *, cached=False):
        name_id = str(index)
        action = {"action_id": name_id, "payload": {"node_id": name,
                  "routing_decision": {"coverage_lane": "outer"}}}
        if 9 <= index < 12:
            action["payload"]["boundary_probe"] = {
                "method": methods[index - 9],
            }
        boundary.record_search(workflow, action, {"query": f"query {index}", "cache_reuse": cached}, set())

    search(99, "a", cached=True)
    assert boundary.boundary_status(workflow)["current_searches"] == 0
    for index in range(9):
        search(index, branches[index % 3])
    assert boundary.boundary_status(workflow)["stage"] == "audit_due"
    audit = {"coverage_review": "Compare material and fracture-mechanism coverage", "unresolved_high_value": [],
             "branch_reviews": {name: "Coverage checked" for name in branches},
             "probes": [{"action_id": str(9 + index),
                         "method": methods[index],
                         "rationale": "Independent fixture probe"} for index in range(3)]}
    with pytest.raises(ValueError, match="post-window search"):
        boundary.certify(workflow, audit)
    for index, name in enumerate(branches, 9):
        search(index, name)
    boundary.certify(workflow, audit)
    assert boundary.boundary_status(workflow)["stage"] == "complete"


def test_invalid_action_keeps_receipt_and_valid_sibling_commits(tmp_path):
    cfg = settings(continuous_traversal=True, ai_search_decisions=True, max_pending=2)
    cfg["routes"][0]["queries"] = ["fracture alpha", "fracture beta"]
    start(tmp_path, cfg)

    def judge(instruction, packet):
        if instruction == PLAN:
            return {"tasks": [{"id": row["id"], "query": row["query"],
                               "query_reason": "Retain fracture", "goal_link": "Original fracture goal"}
                              for row in packet["tasks"]]}
        task = packet["tasks"][-1]
        return {"tasks": [{"id": task["id"], "selection_reason": "Directly relevant",
                           "shortfall_reason": "One distinct result", "neighbors": [],
                           "decisions": [candidate_decision(task["candidates"][0], "read")]}]}

    actions = prepare(tmp_path, judge, 2)["actions"]
    assert len(actions) == 2
    for action in actions:
        save_native(action, f"Article ({URL})\n【turn0search0】 Microscopic fracture.")
    old, good = [action["id"] for action in actions]
    result = finish(tmp_path, judge, [old, good])
    assert result["completed"] == [good] and old in result["failed"]
    assert (tmp_path / "isolated_host" / "repairs" / f"{old}.json").is_file()
    repair = reprocess_saved(tmp_path, [old])["queued"][0]
    assert old != repair
    raw = tmp_path / "raw"
    original = json.loads((raw / f"isolated_{old}.json").read_text(encoding="utf-8"))
    retry = json.loads((raw / f"isolated_{repair}.json").read_text(encoding="utf-8"))
    assert retry.pop("reprocessed_from") == old
    assert retry == original


def test_split_judgment_does_not_discard_a_valid_sibling(tmp_path, monkeypatch):
    def response(argv, **kwargs):
        raw = kwargs["input"].decode("utf-8")
        task = json.loads(raw.split("\nINPUT JSON\n", 1)[1])["tasks"][0]
        answer = {"tasks": [{"id": task["id"]}] if task["id"] == "good" else []}
        rows = [
            {"type": "thread.started", "thread_id": "12345678-1234-1234-1234-123456789abc"},
            {"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps(answer)}},
            {"type": "turn.completed", "usage": {"input_tokens": 20, "output_tokens": 5}},
        ]
        return SimpleNamespace(stdout="\n".join(json.dumps(row) for row in rows).encode(), returncode=0)

    monkeypatch.setattr("search_domain.isolated_host.shutil.which", lambda _: "codex")
    monkeypatch.setattr("search_domain.isolated_host.subprocess.run", response)
    judge = CodexJudgment(tmp_path, max_packet_bytes=len(JUDGE.encode("utf-8")) + 1700)
    packet = {"tasks": [{"id": key, "content": "x" * 1000} for key in ("missing", "good")]}
    assert judge(JUDGE, packet) == {"tasks": [{"id": "good"}]}
