"""Collect a post-search metadata supplement without registering a DB Provider.

This is deliberately outside the swarm ProviderRegistry.  It records raw
Crossref/OpenAlex responses so the literature review can distinguish metadata
enrichment from the primary open-web swarm run.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen


ROOT = Path("artifacts/md_fracture_review_2026-10-30/supplemental_metadata")
QUERIES = (
    "molecular dynamics fracture metals",
    "atomistic fracture metal crack",
    "molecular dynamics spallation metals",
    "nanocrystalline metal fracture molecular dynamics",
    "molecular dynamics void coalescence dynamic fracture metals",
)


def fetch_json(url: str) -> dict:
    request = Request(url, headers={"User-Agent": "swarm-search-kernel/0.1 metadata supplement"})
    with urlopen(request, timeout=20) as response:
        return json.loads(response.read().decode("utf-8"))


def abstract_from_inverted(index: dict | None) -> str:
    if not index:
        return ""
    words = []
    for word, positions in index.items():
        for position in positions:
            words.append((int(position), word))
    return " ".join(word for _, word in sorted(words))


def main() -> None:
    ROOT.mkdir(parents=True, exist_ok=True)
    catalog: dict[str, dict] = {}
    requests: list[dict] = []

    for query in QUERIES:
        key = hashlib.sha1(query.encode("utf-8")).hexdigest()[:10]
        openalex_params = urlencode(
            {
                "search": query,
                "per-page": 30,
                "select": "id,doi,title,publication_year,type,authorships,primary_location,abstract_inverted_index,cited_by_count",
            }
        )
        openalex_url = f"https://api.openalex.org/works?{openalex_params}"
        openalex = fetch_json(openalex_url)
        (ROOT / f"openalex_raw_{key}.json").write_text(
            json.dumps(openalex, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        requests.append({"provider": "openalex", "query": query, "url": openalex_url})
        for item in openalex.get("results", []):
            doi = str(item.get("doi") or "").strip().lower()
            if not doi:
                continue
            record = catalog.setdefault(
                doi,
                {
                    "doi": doi,
                    "title": item.get("title") or "",
                    "year": item.get("publication_year"),
                    "type": item.get("type"),
                    "cited_by_count": item.get("cited_by_count", 0),
                    "abstract": abstract_from_inverted(item.get("abstract_inverted_index")),
                    "authors": [
                        (author.get("author") or {}).get("display_name", "")
                        for author in item.get("authorships", [])
                    ],
                    "queries": [],
                    "metadata_sources": ["openalex"],
                },
            )
            if query not in record["queries"]:
                record["queries"].append(query)

        crossref_params = urlencode(
            {
                "query.bibliographic": query,
                "rows": 30,
                "select": "DOI,title,author,published,container-title,type,URL",
            }
        )
        crossref_url = f"https://api.crossref.org/works?{crossref_params}"
        crossref = fetch_json(crossref_url)
        (ROOT / f"crossref_raw_{key}.json").write_text(
            json.dumps(crossref, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        requests.append({"provider": "crossref", "query": query, "url": crossref_url})
        for item in crossref.get("message", {}).get("items", []):
            doi = str(item.get("DOI") or "").strip().lower()
            if not doi:
                continue
            record = catalog.setdefault(
                doi,
                {
                    "doi": doi,
                    "title": "; ".join(item.get("title", [])),
                    "year": ((item.get("published", {}).get("date-parts") or [[None]])[0][0]),
                    "type": item.get("type"),
                    "cited_by_count": None,
                    "abstract": "",
                    "authors": [
                        f"{author.get('given', '')} {author.get('family', '')}".strip()
                        for author in item.get("author", [])
                    ],
                    "queries": [],
                    "metadata_sources": ["crossref"],
                },
            )
            if "crossref" not in record["metadata_sources"]:
                record["metadata_sources"].append("crossref")
            if query not in record["queries"]:
                record["queries"].append(query)
            if not record.get("title"):
                record["title"] = "; ".join(item.get("title", []))
            if not record.get("year"):
                record["year"] = ((item.get("published", {}).get("date-parts") or [[None]])[0][0])

    records = sorted(
        catalog.values(),
        key=lambda item: (item.get("year") or 0, item.get("cited_by_count") or 0, item.get("title", "")),
        reverse=True,
    )
    (ROOT / "requests.json").write_text(json.dumps(requests, ensure_ascii=False, indent=2), encoding="utf-8")
    (ROOT / "catalog.json").write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"queries": len(QUERIES), "records": len(records), "output": str(ROOT)}, ensure_ascii=True))


if __name__ == "__main__":
    main()
