"""Host AI search bridge: callbacks in-process, durable handoffs across processes.

The kernel cannot call a desktop AI's private search tool by itself. A host
executes each mailbox request with its built-in search, normalizes the real
results and submits a matching response. No HTML or Bing fallback is hidden here.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from pathlib import Path
from typing import Any, Callable, Mapping, Optional
from urllib.parse import urlsplit

from .evidence import canonicalize_reference
from .interfaces import HostSearchPending
from .models import Option
from .swarm import ExpansionBatch, SearchCursor


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


class HostSearchMailbox:
    """File protocol for a host tool runner; waiting does not count as a search."""

    def __init__(self, directory: str | Path) -> None:
        self.directory = Path(directory).resolve()

    def _path(self, kind: str, request_id: str) -> Path:
        if not re.fullmatch(r"[a-f0-9]{24}", request_id):
            raise ValueError("invalid host-search request_id")
        return self.directory / kind / f"{request_id}.json"

    def prepare(self, request: Mapping[str, Any]) -> None:
        request_id = str(request["request_id"])
        path = self._path("requests", request_id)
        if not path.exists():
            _write_json(path, dict(request))
        if not self._path("responses", request_id).exists():
            raise HostSearchPending({**request, "request_file": str(path),
                                     "response_file": str(self._path("responses", request_id))})

    def __call__(self, request: Mapping[str, Any]) -> Mapping[str, Any]:
        self.prepare(request)
        response = json.loads(self._path("responses", str(request["request_id"])).read_text(encoding="utf-8"))
        if response.get("request_id") != request["request_id"]:
            raise ValueError("host response does not match the pending request")
        return response

    def submit(self, request_id: str, response: Mapping[str, Any]) -> None:
        if not self._path("requests", request_id).exists():
            raise ValueError("no pending host request with that id")
        if response.get("request_id", request_id) != request_id:
            raise ValueError("response request_id mismatch")
        _write_json(self._path("responses", request_id), {**response, "request_id": request_id})


class HostSearchProvider:
    """Normalize genuine host results into discovery candidates, never verified facts."""

    provider_weight = 8.0
    host_native_search = True

    def __init__(self, plan: Any, *, search: Optional[Callable[..., Any]] = None,
                 provider_id: str = "host-search") -> None:
        self.provider_id = provider_id
        self.goal = str(plan.request.statement)
        metadata = plan.request.metadata
        self.initial_queries = tuple(dict.fromkeys(
            str(item).strip() for item in metadata.get("query_variants", ()) if str(item).strip()
        )) or (str(metadata.get("query_core") or self.goal),)
        self.max_results = max(1, int(metadata.get("host_max_results", 10)))
        self.max_context_tokens = max(1, int(metadata.get("host_max_context_tokens", 4096)))
        configured_limit = metadata.get("host_max_queries")
        self.max_queries = None if configured_limit in (None, 0, "0", "unlimited") else max(len(self.initial_queries), int(configured_limit))
        directory = plan.request.checkpoint_dir
        self.output_dir = Path(directory) / "provider_host_search" if directory else None
        if search is None:
            mailbox_dir = metadata.get("host_search_mailbox")
            if not mailbox_dir and not self.output_dir:
                raise ValueError("host search needs a callback or checkpoint_dir for its mailbox")
            search = HostSearchMailbox(mailbox_dir or self.output_dir / "mailbox")
        if not callable(search):
            raise TypeError("host search bridge must be callable")
        self.search = search

    def _request(self, region: Any, cursor: SearchCursor) -> Optional[dict[str, Any]]:
        queries = list(cursor.metadata.get("queries", self.initial_queries))
        index = int(cursor.metadata.get("query_index", 0))
        if index >= len(queries):
            return None
        request = {
            "protocol": "host-search-v1", "provider_id": self.provider_id,
            "goal": self.goal, "region_id": region.region_id,
            "query": queries[index], "query_index": index,
            "continuation": cursor.token, "max_results": self.max_results,
            "max_context_tokens": self.max_context_tokens,
        }
        request_id = hashlib.sha256(json.dumps(request, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:24]
        return {"request_id": request_id, **request}

    def prepare(self, region: Any, cursor: SearchCursor) -> None:
        request = self._request(region, cursor)
        if request is not None and callable(getattr(self.search, "prepare", None)):
            self.search.prepare(request)

    def __call__(self, region: Any, cursor: SearchCursor, agent: Any, coordinator: Any) -> ExpansionBatch:
        request = self._request(region, cursor)
        if request is None:
            return ExpansionBatch(cursor=cursor, exhausted=True, notes="configured host queries completed")
        response = self.search(request)
        if isinstance(response, Mapping) and response.get("error"):
            raise RuntimeError(f"host search failed: {response['error']}")
        if not isinstance(response, Mapping) or not isinstance(response.get("results"), list):
            raise ValueError("host search must return a mapping containing a results list")
        next_token = response.get("next_token")
        if next_token is not None and (not isinstance(next_token, str) or not next_token.strip()):
            raise ValueError("next_token must be a non-empty string or null")
        if next_token is not None and next_token == cursor.token:
            raise ValueError("host continuation did not advance")
        additions = response.get("additional_queries", [])
        if not isinstance(additions, list) or any(not isinstance(q, str) or not q.strip() for q in additions):
            raise ValueError("additional_queries must contain non-empty strings")
        queries = list(cursor.metadata.get("queries", self.initial_queries))
        added_queries = []
        for query in additions:
            if query.strip() not in queries:
                queries.append(query.strip())
                added_queries.append(query.strip())
        seen = set(cursor.metadata.get("seen_urls", ()))
        options, records = [], []
        duplicates = filtered = 0
        rows = response["results"]
        for rank, row in enumerate(rows, 1):
            if not isinstance(row, Mapping):
                raise ValueError("host result must be an object")
            raw_url = str(row.get("url", "")).strip()
            parsed = urlsplit(raw_url)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname:
                filtered += 1
                continue
            url = canonicalize_reference(raw_url)
            if url in seen:
                duplicates += 1
                continue
            seen.add(url)
            option_id = "web-" + hashlib.sha1(url.encode()).hexdigest()[:20]
            title = str(row.get("title") or url)
            records.append({**row, "url": url, "option_id": option_id, "rank": rank,
                            "query": request["query"], "request_id": request["request_id"],
                            "provider_id": self.provider_id})
            options.append(Option(option_id, region.region_id, title,
                                  actions=["read", "extract", "verify"], evidence_refs=[url],
                                  expected_gain=0.7, uncertainty=0.7))
        index = request["query_index"] + int(next_token is None)
        next_cursor = SearchCursor(
            self.provider_id, "host-search", cursor.offset + len(rows), token=next_token,
            query=request["query"], metadata={"queries": queries, "query_index": index,
                                              "seen_urls": sorted(seen)},
        )
        if self.output_dir:
            _write_json(self.output_dir / "batches" / f"{request['request_id']}.json", {
                "request": request, "response": dict(response), "records": records,
            })
        emit = getattr(coordinator, "_emit", None)
        if callable(emit):
            emit("host_results_received", provider_id=self.provider_id, query=request["query"],
                 request_id=request["request_id"], result_count=len(rows),
                 duplicate_count=duplicates, filtered_count=filtered, host_tool=response.get("host_tool"))
            if added_queries:
                emit("queries_expanded", provider_id=self.provider_id, parent_request_id=request["request_id"],
                     parent_query=request["query"], queries=added_queries)
        return ExpansionBatch(options=options, cursor=next_cursor,
                              examined=len(rows), matched=len(options), duplicates=duplicates,
                              filtered=filtered, exhausted=index >= len(queries),
                              truncated=self.max_queries is not None and index >= self.max_queries and index < len(queries),
                              progress=bool(rows or next_token or index > request["query_index"]),
                              notes="host-native search; discovery only; content verification pending")
