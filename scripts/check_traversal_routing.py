"""Replay unread-task scheduling on a fixed saved graph, without external searches."""
import argparse
import copy
import importlib.util
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from search_domain.actions import ActionStore
from search_domain.traversal import Traversal
from search_domain.workflow import ActiveWorkflow


def simulate(implementation, state, config, actions):
    with TemporaryDirectory(prefix="routing-replay-") as temporary:
        store = ActionStore(Path(temporary))
        try:
            workflow = SimpleNamespace(state=copy.deepcopy(state), config=copy.deepcopy(config),
                store=store, emit=lambda event: None,
                coordinator=SimpleNamespace(agents={key: SimpleNamespace() for key in state["traversal"]["workers"]}))
            graph = implementation(workflow)
            workflow.traversal = graph
            for action in actions:
                store.enqueue(action["kind"], copy.deepcopy(action["payload"]), identity=action["action_id"])
            rows = []
            while store.actions(("pending",)):
                action, reason = graph.choose(store.actions(("pending",)))
                assert action is not None, reason
                agent_id = action["payload"]["agent_id"]
                start = graph.data["workers"][agent_id]["node"]
                target = action["payload"]["node_id"]
                path = Traversal.paths_from(graph, start)[target]
                rows.append({"agent_id": agent_id, "from": start, "to": target,
                    "hops": len(path) - 1, "branch_switch": graph.nodes[start]["branch"] != graph.nodes[target]["branch"]})
                graph.finish(action)
                store.update(action["action_id"], "completed")
            return {"tasks": len(rows), "total_relation_hops": sum(row["hops"] for row in rows),
                "transfers_over_two_edges": sum(row["hops"] > 2 for row in rows),
                "branch_switches": sum(row["branch_switch"] for row in rows),
                "tasks_per_worker": {key: sum(row["agent_id"] == key for row in rows) for key in graph.data["workers"]},
                "trace": rows}
        finally:
            store.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, default=ROOT / "artifacts/md_fracture_micro_2026-11-09")
    parser.add_argument("--baseline", type=Path, default=ROOT / "artifacts/routing_explanation_2026-11-09/baseline/traversal.py")
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts/routing_explanation_2026-11-09/routing-replay.json")
    args = parser.parse_args()
    workflow = ActiveWorkflow(args.run)
    try:
        state, config = copy.deepcopy(workflow.state), copy.deepcopy(workflow.config)
        actions = [action for action in workflow.store.actions(("pending", "deferred"))
                   if action["kind"] == "read" and not workflow.traversal.nodes[action["payload"]["node_id"]]["visits"]]
    finally:
        workflow.store.close()
    spec = importlib.util.spec_from_file_location("search_domain._routing_baseline", args.baseline)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    result = {"mode": "offline scheduling replay, fixed discovered graph, no source content read",
        "run": args.run.name, "baseline": simulate(module.Traversal, state, config, actions),
        "locality": simulate(Traversal, state, config, actions)}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({key: {name: value for name, value in result[key].items() if name != "trace"}
                      for key in ("baseline", "locality")}, indent=2))


if __name__ == "__main__":
    main()
