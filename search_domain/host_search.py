"""Start/resume a host-native discovery session without paid API credentials."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .bootstrap import ProviderRegistry, SearchRequest, SearchSession, initialize_search
from .models import Observation
from .web_provider import web_search_provider_factory


def main() -> None:
    parser = argparse.ArgumentParser(description="Host AI search mailbox session")
    parser.add_argument("checkpoint", type=Path)
    parser.add_argument("--statement")
    parser.add_argument("--query", action="append", default=[])
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--html-fallback", action="store_true",
                        help="enable supplementary DuckDuckGo HTML; Bing stays disabled")
    parser.add_argument("--requests", type=int, default=20)
    parser.add_argument("--host-weight", type=float, default=8.0)
    args = parser.parse_args()
    registry = ProviderRegistry()
    registry.register_host_search()
    registry.register("web-search", web_search_provider_factory, capabilities=("web",))
    executor = lambda option, goal: Observation(False, [], 0.0, "discovery-only session")
    if args.resume:
        saved = json.loads((args.checkpoint / "plan.json").read_text(encoding="utf-8"))
        if not saved["request"].get("expansion_only", False):
            parser.error("this CLI resumes discovery-only sessions; use the original runner for its executor")
        session = SearchSession.resume(args.checkpoint, registry=registry, executor=executor)
    else:
        if not args.statement:
            parser.error("--statement is required for a new session")
        if args.checkpoint.exists() and any(args.checkpoint.iterdir()):
            parser.error("checkpoint must be empty for a new session; use --resume")
        request = SearchRequest(
            args.statement, provider_ids=("host-search", "web-search") if args.html_fallback else ("host-search",),
            provider_weights={"host-search": args.host_weight}, checkpoint_dir=str(args.checkpoint),
            expansion_only=True, request_budget=args.requests, max_expansions=args.requests,
            metadata={"query_variants": args.query, "web_search_engine": "duckduckgo"},
        )
        session = initialize_search(request, registry=registry, executor=executor)
    report = session.run()
    print(json.dumps({"stop_reason": report.stop_reason,
                      "pending_host_search": session.coordinator.pending_host_search,
                      "requests_used": session.coordinator.budget.requests_used,
                      "candidates": len(session.ledger.options)}, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
