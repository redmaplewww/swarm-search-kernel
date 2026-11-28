"""Small reproducible live comparison, without seeds or deleting old artifacts."""
from datetime import datetime
import json
from pathlib import Path
from types import SimpleNamespace

from search_domain import SearchCursor
from search_domain.web_provider import WebSearchProvider


def main():
    root = Path("artifacts") / ("md_quality_probe_" + datetime.now().strftime("%Y%m%d_%H%M%S_%f"))
    root.mkdir(parents=True, exist_ok=False)
    queries = {
        "old_long": "molecular dynamics metal fracture crack propagation dislocation emission",
        "core_facet": '"molecular dynamics" metal fracture "crack propagation"',
    }
    summary = []
    for name, query in queries.items():
        for engine in ("bing", "duckduckgo"):
            metadata = {
                "query_variants": (query,),
                "query_core": '"molecular dynamics" metal fracture',
                "web_search_engine": engine,
                "web_request_interval_seconds": 2,
                "min_query_terms": 2,
                "max_pages_per_query": 1,
                "max_query_variants": 5,
                "expansion_term_allowlist": ("copper", "nickel", "dislocation", "spallation", "nanocrystalline"),
            }
            plan = SimpleNamespace(request=SimpleNamespace(metadata=metadata),
                                   goal=SimpleNamespace(statement=query))
            provider = WebSearchProvider(plan, output_dir=root / f"{name}_{engine}", timeout=15)
            item = {"arm": name, "engine": engine, "query": query}
            try:
                batch = provider(SimpleNamespace(region_id="root"),
                                 SearchCursor(provider.provider_id, "initial", 0), None, None)
                item.update(examined=batch.examined, retained=batch.matched, filtered=batch.filtered,
                            generated_queries=len(provider.query_expansion_log))
            except Exception as exc:
                item["error"] = f"{type(exc).__name__}: {exc}"
            item["decisions"] = provider.result_log
            summary.append(item)
            (root / "comparison.json").write_text(
                json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(str(root.resolve()))
    for item in summary:
        print(json.dumps({k: v for k, v in item.items() if k != "decisions"}, ensure_ascii=True))


if __name__ == "__main__":
    main()
