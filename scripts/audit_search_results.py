"""Measure a real search increment from saved receipts and full event history."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sqlite3
import zlib


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--raw-prefix", default="round2_", help="raw response filename prefix for this phase")
    args = parser.parse_args()
    current = read(args.directory / "summary.json")
    baseline = read(args.baseline / "summary.json")
    baseline_ids = {action["action_id"] for action in read(args.baseline / "actions.json")}
    connection = sqlite3.connect((args.directory / "workflow.sqlite3").resolve().as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        actions = [{**dict(row), "payload": json.loads(row["payload"])}
                   for row in connection.execute("SELECT * FROM actions ORDER BY seq")]
        frames = [{**json.loads(zlib.decompress(row["frame"])), "seq": row["seq"]}
                  for row in connection.execute("SELECT seq,frame FROM events ORDER BY seq")]
    finally:
        connection.close()
    selected = {frame["action_id"]: frame for frame in frames if frame["kind"] == "action_selected"}
    completed = {frame["action_id"]: frame for frame in frames if frame["kind"] == "action_completed"}
    phase_actions = [action for action in actions if action["action_id"] not in baseline_ids
                     and action["status"] in {"completed", "failed"}]
    # Deferred actions may predate this phase. Include those actually executed now.
    prior_status = {action["action_id"]: action["status"] for action in read(args.baseline / "actions.json")}
    phase_actions += [action for action in actions if prior_status.get(action["action_id"]) in
                     {"pending", "waiting_external", "deferred"} and action["status"] in {"completed", "failed"}]
    phase_actions.sort(key=lambda action: completed.get(action["action_id"], {}).get("step", 0))
    query_rows = []
    cache_reuse = Counter()
    for action in phase_actions:
        if action["kind"] == "evaluate":
            continue
        response = read(args.directory / "host_actions" / "responses" / f"{action['action_id']}.json")
        if response.get("cache_reuse"):
            cache_reuse[action["kind"]] += 1
        if action["kind"] != "search" or action["status"] != "completed":
            continue
        before = selected[action["action_id"]]
        after = completed[action["action_id"]]
        new_ids = {node["id"] for node in after["nodes"]} - {node["id"] for node in before["nodes"]}
        query_rows.append({"action_id": action["action_id"], **action["payload"],
            "returned_rows": len(response["results"]), "new_candidates": len(new_ids),
            "reported_tool_calls": response.get("usage", {}).get("tool_calls"),
            "cache_reuse": bool(response.get("cache_reuse")), "raw_ref": response.get("raw_ref")})
    raw_files = sorted(args.directory.glob(f"raw/{args.raw_prefix}*.json"))
    raw_text_sizes = []
    failed_opens = 0
    for path in raw_files:
        text = "\n".join(item.get("text", "") for item in read(path).get("content", [])
                         if item.get("type") == "text")
        raw_text_sizes.append(len(text))
        failed_opens += int(path.name.endswith("_open.json") and "Failed to fetch" in text)
    effects = current["workflow"]["effects"]
    corrections = []
    target = effects.get("topic-evidence-v2", {}).get("before_options")
    if target is not None:
        for frame in frames:
            if frame["kind"] != "evaluator_effect_checked" or frame.get("before_options") != target:
                continue
            # Older telemetry used the same status key for a candidate and an
            # extension effect. The simultaneous ledger snapshot is authoritative.
            candidate = next(node for node in frame["nodes"]
                             if frame["source"] in [node["source"], *node.get("source_aliases", [])])
            if frame["previous_status"] != candidate["status"]:
                corrections.append({"url": frame["source"], "before": frame["previous_status"],
                    "after": candidate["status"], "recorded_event_status": frame["status"]})
    increment_keys = ("source_urls", "source_hits", "content_reviews", "relevant_reviews", "relevant_entities")
    increment = {key: current[key] - baseline[key] for key in increment_keys}
    increment["actions"] = current["workflow"]["actions_used"] - baseline["workflow"]["actions_used"]
    increment["tool_calls"] = current["workflow"]["tool_calls_used"] - baseline["workflow"]["tool_calls_used"]
    increment["usage"] = {kind: used - baseline["workflow"]["usage"].get(kind, 0)
                          for kind, used in current["workflow"]["usage"].items()}
    opens = sum(path.name.endswith("_open.json") for path in raw_files)
    metric = {"run_id": current["run_id"], "increment": increment,
        "processed_phase_actions": len(phase_actions), "phase_new_failures": sum(action["status"] == "failed" for action in phase_actions),
        "searches": query_rows, "normalized_rows": sum(row["returned_rows"] for row in query_rows),
        "new_candidates_from_queries": sum(row["new_candidates"] for row in query_rows),
        "cache_reuse": dict(cache_reuse), "raw_tool_responses": len(raw_files),
        "raw_search_calls": len(raw_files) - opens, "raw_open_calls": opens,
        "raw_open_failures": failed_opens, "raw_text_characters": sum(raw_text_sizes),
        "largest_raw_text_characters": max(raw_text_sizes, default=0),
        "policy_corrections": corrections,
        "effects": {key: {"status": value["status"], "new_candidates": len(value.get("new_candidates", [])),
                           "reevaluations": value.get("evaluations", 0)} for key, value in effects.items()},
        "current": {"sources": current["source_urls"], "reviews": current["content_reviews"],
                    "relevant": current["relevant_reviews"], "evaluations": current["evaluation_counts"],
                    "grammar_version": current["report"]["grammar_version"], "stop_reason": current["stop_reason"],
                    "queue": current["workflow"]["queue"]},
        "source_review_levels": dict(Counter(source["review"]["evidence_level"] for source in read(args.directory / "sources.json") if source.get("review"))),
        "claim_support_groups": dict(Counter(claim["independent_support"] for claim in current["workflow"]["claims"])),
        "tokens": current["tokens"],
        "measurement_note": "Results describe host-selected finite prefixes. Topic judgments use the same host model. Actual token costs remain unknown."}
    if increment["actions"] != len(phase_actions):
        raise ValueError("phase action count does not match the baseline")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(metric, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"increment": increment, "normalized_rows": metric["normalized_rows"],
        "query_new_candidates": metric["new_candidates_from_queries"], "raw_tool_responses": len(raw_files),
        "policy_corrections": len(corrections)}, ensure_ascii=True))


if __name__ == "__main__":
    main()
