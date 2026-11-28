"""The isolated adapter preserves normal traversal contracts and source grounding."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from search_domain.campaign import start
from search_domain.isolated_host import CodexJudgment, JUDGE, PLAN, candidates, finish, prepare, raw_receipt, read_excerpt
from search_domain.workflow import ActiveWorkflow, check, write
from test_traversal import settings


URL = "https://doi.org/10.1000/example"
ALIAS = "https://arxiv.org/abs/2008.03567"
EXCERPT = "Microscopic fracture is measured by the fixture under defined conditions."


def save_native(action, text):
    write(Path(action["raw"]), {"protocol": "isolated-native-web-v1", "tool_input": action["tool_input"],
                                "tool_response": {"content": [{"type": "text", "text": text}]}})


def candidate_decision(row, selection):
    return {"candidate_id": row["candidate_id"], "selection": selection, "in_scope": True,
            "work_id": "doi:10.1000/example", "relevance": .9,
            "scope_reason": "Fixture addresses fracture", "selection_reason": "Fixture decision"}


@pytest.mark.parametrize("transport_error", [False, True])
def test_fresh_packets_apply_compact_decisions_to_existing_contract(tmp_path, transport_error):
    start(tmp_path, settings(ai_search_decisions=True, request_budget=1, read_budget=1,
                             expansion_budget=1, search_context={"scope": "microscopic fracture"}))
    packets = []

    def judge(instruction, packet):
        packets.append((instruction, packet))
        assert packet["scope"] == "microscopic fracture"
        results = []
        for task in packet["tasks"]:
            result = {"id": task["id"]}
            if instruction == PLAN:
                result.update(query="microscopic metal fracture", query_reason="Specify scale",
                              goal_link="Search the fracture mechanism")
            elif task["kind"] == "search":
                assert task["query"] == "microscopic metal fracture"
                assert task["candidates"][0]["exact_identity"] == "doi:10.1000/example"
                result.update(selection_reason="Choose one work", shortfall_reason="One distinct work",
                              decisions=[candidate_decision(row, choice) for row, choice in
                                         zip(task["candidates"], ("read", "alias"))])
            elif task["kind"] == "read":
                assert task["facets"] == ["topic"] and EXCERPT in task["content"]
                result["review"] = {"evidence_level": "abstract", "decision": "relevant",
                                    "facets": ["topic"], "rationale": "Direct observation",
                                    "source_excerpt": EXCERPT, "in_scope": True, "scope_reason": "In scope",
                                    "relevance": .9}
            else:
                result.update(rationale="No additional neighbor from these data", has_more=False, neighbors=[])
            results.append(result)
        return {"tasks": results}

    action, = prepare(tmp_path, judge, 2)["actions"]
    save_native(action, f"An article ({URL})\n【turn0search0】 First snippet\n-----\n"
                         f"An alias ({ALIAS})\n【turn0academia1】 Alias snippet")
    assert prepare(tmp_path, judge, 2)["actions"][0]["fetched"]
    assert raw_receipt(tmp_path, action["id"]).is_file()
    assert finish(tmp_path, judge, [action["id"]])["completed"] == [action["id"]]
    later = prepare(tmp_path, judge, 3)["actions"]
    read = next(action for action in later if action["kind"] == "read")
    assert read["tool_input"]["open"] == [{"ref_id": URL}]
    if transport_error:
        write(Path(read["raw"]), {"protocol": "isolated-native-web-v1", "tool_input": read["tool_input"],
                                 "tool_response": {"isError": True, "content": [{"type": "text", "text": "Fixture transport error"}]}})
    else:
        save_native(read, f'An article ({URL})\n【turn0view0】 Source: open({{"ref_id":"{URL}"}})\n'
                          f'L12: Abstract\nL13: {EXCERPT}')
    applied = finish(tmp_path, judge, [action["id"] for action in later])
    assert applied["completed"]
    assert (read["id"] in applied["failed"]) == transport_error
    assert (read["id"] in applied["completed"]) != transport_error
    assert [instruction for instruction, _ in packets] == [PLAN, JUDGE, JUDGE]
    assert all("known_papers" not in json.dumps(packet) for _, packet in packets)
    assert "Alias snippet" not in json.dumps(packets[-1][1])
    workflow = ActiveWorkflow(tmp_path)
    try:
        if transport_error:
            assert URL not in workflow.state["reviews"]
        else:
            assert workflow.state["reviews"][URL]["work_id"] == "doi:10.1000/example"
        paper = workflow.traversal.data["papers"]["doi:10.1000/example"]
        assert set(paper["urls"]) == {URL, ALIAS}
        assert workflow.traversal.trail(workflow.traversal.nodes[paper["node_id"]]) > 0
        workflow.export()
    finally:
        workflow.close()
    assert check(tmp_path)["ok"]


def test_same_url_grounding_and_explicit_empty_pool():
    assert candidates("No search results found.") == []
    result = candidates(f" ({URL})\n【turn0search1】 First snippet\n---\n"
                        f"Broken\rtitle ({ALIAS})\n【turn0academia2】 Second snippet")
    assert [row["title"] for row in result] == [URL, "Broken title"]
    with pytest.raises(ValueError, match="unrecognized native search"):
        candidates("Text in an unsupported tool format")
    with pytest.raises(ValueError, match="different URL"):
        read_excerpt(f'Alias ({ALIAS})\n【turn0view0】 Source: open({{"ref_id":"{URL}"}})\n{EXCERPT}', URL)
    assert read_excerpt(f"Failed to fetch {URL} due to an access error", URL)[1]
    with pytest.raises(ValueError, match="source-bound access failure"):
        read_excerpt(f"Failed to fetch {ALIAS}", URL)


def test_unjudged_candidate_stays_pending_with_its_raw_response(tmp_path):
    start(tmp_path, settings(ai_search_decisions=True))

    def judge(instruction, packet):
        task = packet["tasks"][0]
        return {"tasks": [{"id": task["id"], "query": task["query"],
                           "query_reason": "Fixture", "goal_link": "Fixture", "decisions": []}]}

    action, = prepare(tmp_path, judge, 1)["actions"]
    save_native(action, f"An article ({URL})\n【turn0search0】 First snippet")
    with pytest.raises(ValueError, match="cover each offered ID"):
        finish(tmp_path, judge, [action["id"]])
    assert prepare(tmp_path, judge, 1)["actions"][0]["fetched"]
    assert not list((tmp_path / "host_actions" / "responses").glob("*.json"))


def test_model_invocations_have_independent_workdirs_and_meter_usage(tmp_path, monkeypatch):
    calls = []

    def cli(args, **kwargs):
        calls.append((args, kwargs))
        thread = f"12345678-1234-1234-1234-{len(calls):012d}"
        events = [
            {"type": "thread.started", "thread_id": thread},
            {"type": "item.completed", "item": {"type": "agent_message", "text": '{"tasks":[]}'}},
            {"type": "turn.completed", "usage": {"input_tokens": 20, "output_tokens": 5}},
        ]
        return SimpleNamespace(stdout="\n".join(json.dumps(event) for event in events).encode(), returncode=0)

    monkeypatch.setattr("search_domain.isolated_host.shutil.which", lambda name: "codex")
    monkeypatch.setattr("search_domain.isolated_host.subprocess.run", cli)
    judge = CodexJudgment(tmp_path, token_budget=50, model="gpt-6-luna")
    judge(PLAN, {"tasks": [{"id": "first", "query": "earlier content"}]})
    judge(PLAN, {"tasks": [{"id": "second", "query": "current content"}]})
    assert calls[0][1]["cwd"] != calls[1][1]["cwd"]
    assert all("--ephemeral" in args and "resume" not in args for args, _ in calls)
    assert all(args[args.index("--model") + 1] == "gpt-6-luna" for args, _ in calls)
    audit = (tmp_path / "model-usage.jsonl").read_text(encoding="utf-8").splitlines()
    assert all(json.loads(entry)["requested_model"] == "gpt-6-luna" for entry in audit)
    assert b"earlier content" not in calls[1][1]["input"]
    with pytest.raises(ValueError, match="token budget reached"):
        judge(PLAN, {"tasks": [{"id": "third"}]})
    assert len(calls) == 2
