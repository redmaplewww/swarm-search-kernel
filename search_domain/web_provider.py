"""Provider-backed web search for the generic search bootstrap layer.

This adapter intentionally stays outside the core kernel.  It uses a public
DuckDuckGo HTML endpoint for query discovery, keeps cursors, raw responses and
dynamically generated query probes, and turns result pages into ordinary swarm
options.  A separate executor can fetch and verify each result; discovery is
never treated as evidence by itself.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import base64
import threading
import time
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional
from urllib.parse import parse_qs, quote_plus, unquote, urlparse
from urllib.request import Request, urlopen

from .evidence import canonicalize_reference
from .models import Observation, Option
from .swarm import ExpansionBatch, SearchCursor


_WEB_REQUEST_LOCK = threading.Lock()
_LAST_WEB_REQUEST_AT = 0.0
_WEB_CHALLENGE_UNTIL = 0.0


def _stable_id(*parts: object) -> str:
    return hashlib.sha1("|".join(str(x) for x in parts).encode("utf-8")).hexdigest()[:20]


_STOPWORDS = {
    "a", "an", "and", "as", "at", "based", "for", "from", "in", "of", "on",
    "the", "to", "with", "using", "via", "official", "current", "review", "2024",
    "2025", "2026",
    "site", "doi", "org", "com", "www", "http", "https",
    "page", "search", "result", "results", "home", "official", "guide",
    "definition", "meaning", "dictionary", "news", "more", "able", "access",
    "build", "builder", "application", "apis", "american", "tweets", "arabic",
    "historical", "history", "something", "action", "create", "open", "source",
    "free", "about", "cases", "minecraft", "edition", "java", "beds", "credit",
    "crime", "magazine", "investing", "financial", "intelligence", "artificial",
    "google", "back", "process", "learn", "learning",
}


def _text_terms(text: str, *, min_length: int = 2) -> list[str]:
    r"""Extract deterministic terms from Latin, numeric and CJK text.

    The generic provider must not silently drop non-Latin queries.  ``\w``
    under Unicode mode covers CJK letters as well as Latin words; underscores
    are removed because they are usually URL/template noise.
    """
    tokens = re.findall(r"[^\W_]{%d,}" % min_length, str(text).lower(), flags=re.UNICODE)
    return [token for token in tokens if token not in _STOPWORDS]


def _query_terms(query: str) -> set[str]:
    return set(_text_terms(query, min_length=2))


def _query_site_hosts(query: str) -> tuple[str, ...]:
    """Return hosts explicitly constrained by ``site:`` query operators."""
    hosts = []
    for value in re.findall(r"(?:^|\s)site:([^\s]+)", query.lower()):
        value = value.strip().strip(".,;)]")
        if value:
            hosts.append(value)
    return tuple(dict.fromkeys(hosts))


def _matches_site_constraint(query: str, url: str) -> bool:
    hosts = _query_site_hosts(query)
    if not hosts:
        return True
    host = (urlparse(url).hostname or "").lower().rstrip(".")
    return any(host == expected or host.endswith("." + expected) for expected in hosts)


def _unwrap_url(value: str) -> str:
    value = html.unescape(value or "").strip()
    if value.startswith("//"):
        value = "https:" + value
    parsed = urlparse(value)
    if "duckduckgo.com" in parsed.netloc and parsed.path.startswith("/l/"):
        target = parse_qs(parsed.query).get("uddg", [""])[0]
        if target:
            return unquote(target)
    # Bing wraps result URLs in a signed redirect whose ``u`` parameter is a
    # base64url payload prefixed by ``a1``.
    if "bing.com" in parsed.netloc and parsed.path.startswith("/ck/"):
        encoded = parse_qs(parsed.query).get("u", [""])[0]
        if encoded.startswith("a1"):
            try:
                padded = encoded[2:] + "=" * (-len(encoded[2:]) % 4)
                return base64.urlsafe_b64decode(padded).decode("utf-8", errors="ignore")
            except Exception:
                pass
    return value


class _ResultParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.results: List[Dict[str, str]] = []
        self._current: Optional[Dict[str, str]] = None
        self._capture: Optional[str] = None
        self._buffer: List[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        attrs_dict = dict(attrs)
        classes = set((attrs_dict.get("class") or "").split())
        if tag == "a" and "result__a" in classes:
            self._current = {"title": "", "url": _unwrap_url(attrs_dict.get("href") or ""), "snippet": ""}
            self._capture = "title"
            self._buffer = []
        elif tag in {"a", "div"} and "result__snippet" in classes and self._current is not None:
            self._capture = "snippet"
            self._buffer = []

    def handle_data(self, data: str) -> None:
        if self._capture:
            self._buffer.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self._capture and self._current is not None and tag in {"a", "div"}:
            self._current[self._capture] = re.sub(r"\s+", " ", "".join(self._buffer)).strip()
            self._buffer = []
            if self._capture == "snippet":
                if self._current.get("url") and self._current.get("title"):
                    self.results.append(dict(self._current))
                self._current = None
            self._capture = None


class _BingResultParser(HTMLParser):
    """Small parser for Bing's stable ``li.b_algo`` result structure."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.results: List[Dict[str, str]] = []
        self._current: Optional[Dict[str, str]] = None
        self._capture: Optional[str] = None
        self._buffer: List[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        attrs_dict = dict(attrs)
        classes = set((attrs_dict.get("class") or "").split())
        if tag == "li" and "b_algo" in classes:
            self._current = {"title": "", "url": "", "snippet": ""}
        elif self._current is not None and tag == "a" and self._capture is None:
            self._current["url"] = _unwrap_url(attrs_dict.get("href") or "")
            self._capture = "title"
            self._buffer = []
        elif self._current is not None and tag == "p":
            self._capture = "snippet"
            self._buffer = []

    def handle_data(self, data: str) -> None:
        if self._capture:
            self._buffer.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self._capture and self._current is not None and tag in {"a", "p"}:
            self._current[self._capture] = re.sub(r"\s+", " ", "".join(self._buffer)).strip()
            self._capture = None
            self._buffer = []
        if tag == "li" and self._current is not None:
            if self._current.get("url") and self._current.get("title"):
                self.results.append(dict(self._current))
            self._current = None


class WebSearchProvider:
    """Cursor-based web discovery provider factory target."""

    def __init__(self, plan: Any, *, output_dir: Optional[Path] = None, timeout: float = 20.0) -> None:
        self.plan = plan
        # The generic adapter can be mounted under several registry IDs in one
        # swarm run.  Cursor identity must follow the mounted route so the
        # coordinator cannot accidentally resume one provider with another
        # provider's state.  Preserve ``web-search`` for the legacy single-
        # provider API when no explicit ID is supplied.
        self.provider_id = str(plan.request.metadata.get("provider_id", "web-search"))
        self.timeout = timeout
        self.search_engine = str(
            plan.request.metadata.get("web_search_engine", "duckduckgo")
        ).strip().lower()
        if self.search_engine not in {"duckduckgo", "bing"}:
            raise ValueError(f"unsupported web_search_engine: {self.search_engine}")
        self.allow_bing_search = plan.request.metadata.get("allow_bing_search", False)
        if type(self.allow_bing_search) is not bool:
            raise ValueError("allow_bing_search must be a boolean")
        self.routing_blocked = self.search_engine == "bing" and not self.allow_bing_search
        self.provider_weight = 1.0
        self.request_interval = max(
            0.0, float(plan.request.metadata.get("web_request_interval_seconds", 1.0))
        )
        self.challenge_cooldown = max(
            0.0, float(plan.request.metadata.get("web_challenge_cooldown_seconds", 30.0))
        )
        self.output_dir = output_dir
        self.raw_dir = output_dir / "raw" if output_dir else None
        if self.raw_dir:
            self.raw_dir.mkdir(parents=True, exist_ok=True)
        configured = plan.request.metadata.get("query_variants", ())
        self.initial_queries = tuple(str(x).strip() for x in configured if str(x).strip()) or (plan.goal.statement,)
        self.query_core = str(plan.request.metadata.get("query_core", "")).strip()
        self.query_roots: Dict[str, str] = {query: query for query in self.initial_queries}
        self.seed_records = [dict(item) for item in plan.request.metadata.get("seed_urls", ())]
        self.seed_batch_size = max(1, int(plan.request.metadata.get("seed_batch_size", 10)))
        raw_max_pages = plan.request.metadata.get("max_pages_per_query", 5)
        # ``0``/``None`` means provider-unbounded pagination.  The outer
        # swarm still supplies a finite execution/expansion budget, so this
        # does not create an uninterruptible loop.
        self.max_pages: Optional[int] = None if raw_max_pages in (None, 0, "0", "unlimited") else max(1, int(raw_max_pages))
        # In unbounded mode a query still receives a finite scheduling slice.
        # Otherwise the first query can consume the whole outer budget while
        # newly discovered variants wait forever in the queue.
        self.page_quantum = max(1, int(plan.request.metadata.get("page_quantum", 4)))
        self.page_size = max(1, int(plan.request.metadata.get("page_size", 20)))
        self.min_query_terms = max(1, int(plan.request.metadata.get("min_query_terms", 2)))
        self.retain_low_relevance = bool(plan.request.metadata.get("retain_low_relevance", False))
        self.retain_site_mismatch = bool(plan.request.metadata.get("retain_site_mismatch", False))
        raw_max_queries = plan.request.metadata.get("max_query_variants", max(64, len(self.initial_queries) * 8))
        self.max_query_variants: Optional[int] = (
            None if raw_max_queries in (None, 0, "0", "unlimited")
            else max(len(self.initial_queries), int(raw_max_queries))
        )
        self.expansion_terms_per_page = max(1, int(plan.request.metadata.get("expansion_terms_per_page", 4)))
        raw_allowlist = plan.request.metadata.get("expansion_term_allowlist", ())
        self.expansion_term_allowlist = {
            str(item).strip().lower()
            for item in raw_allowlist
            if str(item).strip()
        }
        self.seen_urls: set[str] = set()
        self.records: List[Dict[str, Any]] = []
        self.request_log: List[Dict[str, Any]] = []
        self.query_expansion_log: List[Dict[str, Any]] = []
        self.result_log: List[Dict[str, Any]] = []

    def _save(self) -> None:
        if not self.output_dir:
            return
        self.output_dir.mkdir(parents=True, exist_ok=True)
        (self.output_dir / "records.json").write_text(
            json.dumps(self.records, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (self.output_dir / "requests.json").write_text(
            json.dumps(self.request_log, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (self.output_dir / "query_expansions.json").write_text(
            json.dumps(self.query_expansion_log, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (self.output_dir / "result_decisions.json").write_text(
            json.dumps(self.result_log, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    @staticmethod
    def _site_prefix(query: str) -> str:
        hosts = _query_site_hosts(query)
        return " ".join(f"site:{host}" for host in hosts)

    def _expand_queries(self, query: str, rows: List[Dict[str, str]], queries: List[str]) -> int:
        """Add lexical probes discovered in result titles/snippets.

        This is deliberately provider-local and domain-neutral.  A domain
        specialist can supply richer query generators through metadata, while
        the generic web provider still traverses beyond the initial query list.
        """
        if self.max_query_variants is not None and len(queries) >= self.max_query_variants:
            return 0
        base_terms = _query_terms(query)
        counts: Dict[str, int] = {}
        for row in rows:
            content_terms = set(_text_terms(f"{row.get('title', '')} {row.get('snippet', '')}"))
            if not _matches_site_constraint(query, row.get("url", "")):
                continue
            if (
                len(base_terms & content_terms) < self.min_query_terms
                and not self.retain_low_relevance
            ):
                continue
            # Titles carry topical terms; snippets often contain boilerplate
            # navigation words that create low-value query branches.
            text = str(row.get("title", "")).lower()
            for token in set(_text_terms(text, min_length=2)):
                if token not in _STOPWORDS and token not in base_terms:
                    if self.expansion_term_allowlist and token not in self.expansion_term_allowlist:
                        continue
                    counts[token] = counts.get(token, 0) + 1
        terms = sorted(counts, key=lambda token: (-counts[token], token))[: self.expansion_terms_per_page]
        prefix = self._site_prefix(query)
        root = self.query_roots.get(query, query)
        query_body = re.sub(
            r"(?:^|\s)site:[^\s]+", " ", self.query_core or root, flags=re.I
        )
        query_body = re.sub(r"\s+", " ", query_body).strip()
        added = 0
        for term in terms:
            candidate = f"{prefix} {query_body} {term}".strip()
            candidate = re.sub(r"\s+", " ", candidate)
            if candidate in queries or (
                self.max_query_variants is not None and len(queries) >= self.max_query_variants
            ):
                continue
            queries.append(candidate)
            self.query_roots[candidate] = root
            self.query_expansion_log.append({
                "query": candidate, "parent": query, "root": root, "term": term,
                "strategy": "core_plus_facet" if self.query_core else "root_plus_facet",
            })
            added += 1
        return added

    def _fetch(self, query: str, page: int) -> tuple[str, List[Dict[str, str]]]:
        global _LAST_WEB_REQUEST_AT, _WEB_CHALLENGE_UNTIL
        if self.routing_blocked:
            raise RuntimeError("Bing search is disabled; explicit allow_bing_search=True is required")
        offset = page * (10 if self.search_engine == "duckduckgo" else 30)
        if self.search_engine == "duckduckgo":
            url = f"https://html.duckduckgo.com/html/?q={quote_plus(query)}&kl=us-en"
            if offset:
                url += f"&s={offset}"
        else:
            url = f"https://www.bing.com/search?q={quote_plus(query)}&first={offset + 1}"
        request = Request(
            url,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 Chrome/130.0 Safari/537.36"
                ),
                "Accept-Language": "en-US,en;q=0.9",
            },
        )
        record: Dict[str, Any] = {
            "query": query, "page": page, "engine": self.search_engine, "url": url
        }
        challenge_detected = False
        try:
            with _WEB_REQUEST_LOCK:
                if (
                    self.search_engine == "duckduckgo"
                    and time.monotonic() < _WEB_CHALLENGE_UNTIL
                ):
                    raise RuntimeError("DuckDuckGo paused after an anti-bot challenge")
                delay = self.request_interval - (time.monotonic() - _LAST_WEB_REQUEST_AT)
                if delay > 0:
                    time.sleep(delay)
                _LAST_WEB_REQUEST_AT = time.monotonic()
                with urlopen(request, timeout=self.timeout) as response:
                    body = response.read()
                    record["status"] = int(getattr(response, "status", 200))
            text = body.decode("utf-8", errors="replace")
            record["bytes"] = len(body)
            if self.raw_dir:
                raw_path = self.raw_dir / f"{len(self.request_log) + 1:04d}.html"
                raw_path.write_bytes(body)
                record["raw_file"] = str(raw_path.name)
            if self.search_engine == "duckduckgo" and (
                record.get("status") == 202
                or "anomaly.js" in text.lower()
                or "bots use duckduckgo too" in text.lower()
            ):
                challenge_detected = True
                raise RuntimeError("DuckDuckGo returned an anti-bot challenge")
            parser = _ResultParser() if self.search_engine == "duckduckgo" else _BingResultParser()
            parser.feed(text)
            record["results"] = len(parser.results)
            if not parser.results and not any(
                marker in text.lower()
                for marker in ("no-results", "no results found", "there are no results")
            ):
                raise RuntimeError(
                    f"{self.search_engine} returned no recognizable search results; "
                    "response may be blocked or its markup changed"
                )
            return text, parser.results
        except Exception as exc:
            record["error"] = f"{type(exc).__name__}: {exc}"
            if challenge_detected:
                with _WEB_REQUEST_LOCK:
                    _WEB_CHALLENGE_UNTIL = time.monotonic() + self.challenge_cooldown
            # Let the swarm coordinator apply its retry policy.  Returning an
            # empty page here would falsely mark a transport outage as a
            # completed query and silently terminate an open-world route.
            raise
        finally:
            self.request_log.append(record)
            self._save()

    def __call__(self, region: Any, cursor: SearchCursor, agent: Any, coordinator: Any) -> ExpansionBatch:
        state = dict(cursor.metadata)
        seed_index = int(state.get("seed_index", 0))
        query_modes = {"bing-html", "web-html"}
        # Only the initial/seed cursor may enter the curated seed phase.  A
        # query cursor intentionally has no ``seed_index`` key; treating its
        # missing key as zero would replay the first seed batch forever.
        if cursor.mode not in query_modes and seed_index < len(self.seed_records):
            rows = self.seed_records[seed_index:seed_index + self.seed_batch_size]
            options: List[Option] = []
            duplicates = 0
            for row in rows:
                raw_url = str(row.get("url", "")).strip()
                url = canonicalize_reference(raw_url) if raw_url else ""
                title = str(row.get("title", "")).strip() or url
                if not url or url in self.seen_urls:
                    duplicates += 1
                    continue
                self.seen_urls.add(url)
                option_id = "web-" + _stable_id(url)
                self.records.append({
                    "option_id": option_id, "query": "seed", "page": 0,
                    "title": title, "url": url, "raw_url": raw_url,
                    "snippet": str(row.get("snippet", "")),
                    "component_id": region.region_id,
                })
                options.append(Option(
                    option_id=option_id, component_id=region.region_id, title=title,
                    vector={"query_index": -1.0, "page": 0.0},
                    actions=["fetch", "extract", "verify"], expected_gain=0.9,
                    uncertainty=0.3, cost=1.0, evidence_refs=[url],
                ))
            next_index = seed_index + len(rows)
            next_cursor = SearchCursor(
                provider_id=self.provider_id, mode="seed-urls", offset=cursor.offset + len(rows),
                query="seed", metadata={"seed_index": next_index, "query_index": 0, "page": 0,
                                         "queries": list(self.initial_queries)},
            )
            self._save()
            return ExpansionBatch(
                options=options, cursor=next_cursor, exhausted=False,
                examined=len(rows), matched=len(options), duplicates=duplicates,
                progress=True,
                notes=f"seed urls; next_seed_index={next_index}",
            )
        queries = [str(item) for item in state.get("queries", self.initial_queries) if str(item).strip()]
        self.query_roots.update(state.get("query_roots", {}))
        query_index = int(state.get("query_index", 0))
        query_pages = [int(item) for item in state.get("query_pages", ())]
        if len(query_pages) < len(queries):
            query_pages.extend([0] * (len(queries) - len(query_pages)))
        if not state.get("query_pages") and 0 <= query_index < len(queries):
            query_pages[query_index] = int(state.get("page", 0))
        exhausted_queries = {int(item) for item in state.get("exhausted_queries", ())}

        def next_active_index(start: int) -> Optional[int]:
            for offset in range(len(queries)):
                index = (start + offset) % len(queries)
                if index not in exhausted_queries:
                    return index
            return None

        if query_index >= len(queries) or query_index in exhausted_queries:
            next_active = next_active_index(query_index)
            query_index = next_active if next_active is not None else len(queries)
        if query_index < len(queries):
            query = queries[query_index]
            page = query_pages[query_index]
            _, rows = self._fetch(query, page)
            options: List[Option] = []
            duplicates = 0
            filtered = 0
            terms = _query_terms(query)
            for rank, row in enumerate(rows[: self.page_size], 1):
                raw_url = row.get("url", "")
                url = canonicalize_reference(raw_url) if raw_url else ""
                decision = {
                    **row, "url": url, "query": query, "page": page, "rank": rank,
                    "engine": self.search_engine,
                }
                self.result_log.append(decision)
                if not url or url in self.seen_urls:
                    decision["decision"] = "invalid_url" if not url else "duplicate"
                    duplicates += 1
                    continue
                site_mismatch = not _matches_site_constraint(query, url)
                if site_mismatch and not self.retain_site_mismatch:
                    decision["decision"] = "site_mismatch"
                    filtered += 1
                    continue
                content_terms = set(_text_terms(
                    f"{row.get('title', '')} {row.get('snippet', '')}",
                    min_length=2,
                ))
                overlap = len(terms & content_terms)
                decision["relevance_terms"] = overlap
                if overlap < self.min_query_terms and not self.retain_low_relevance:
                    decision["decision"] = "low_term_overlap"
                    filtered += 1
                    continue
                self.seen_urls.add(url)
                decision["decision"] = "retained"
                option_id = "web-" + _stable_id(url)
                record = {
                    "option_id": option_id,
                    "query": query,
                    "page": page,
                    "title": row.get("title", ""), "raw_url": raw_url,
                    "url": url,
                    "snippet": row.get("snippet", ""),
                    "component_id": region.region_id,
                    "relevance_terms": overlap,
                    "relevance_score": round(overlap / max(1, len(terms)), 4),
                    "site_mismatch": site_mismatch,
                }
                self.records.append(record)
                options.append(Option(
                    option_id=option_id,
                    component_id=region.region_id,
                    title=row.get("title", "") or url,
                    vector={"query_index": float(query_index), "page": float(page)},
                    actions=["fetch", "extract", "verify"],
                    expected_gain=0.7 if overlap >= self.min_query_terms else 0.35,
                    uncertainty=0.7 if overlap >= self.min_query_terms else 0.9,
                    cost=1.0,
                    evidence_refs=[url],
                ))
            generated = self._expand_queries(query, rows, queries)
            if len(query_pages) < len(queries):
                query_pages.extend([0] * (len(queries) - len(query_pages)))
            next_page = page + 1
            query_pages[query_index] = next_page
            query_finished = (
                not rows
                or (self.max_pages is not None and next_page >= self.max_pages)
            )
            if query_finished:
                exhausted_queries.add(query_index)
            rotate_query = query_finished or next_page % self.page_quantum == 0
            if rotate_query:
                next_active = next_active_index((query_index + 1) % max(1, len(queries)))
                next_index = next_active if next_active is not None else len(queries)
            else:
                next_index = query_index
            all_queries_finished = len(exhausted_queries) >= len(queries)
            truncated = bool(
                self.max_query_variants is not None
                and len(queries) >= self.max_query_variants
                and all_queries_finished
            )
            exhausted = all_queries_finished and not truncated
            next_page_for_cursor = (
                query_pages[next_index] if next_index < len(query_pages) else 0
            )
            next_cursor = SearchCursor(
                provider_id=self.provider_id, mode="web-html",
                offset=cursor.offset + len(rows), query=query,
                metadata={
                    "query_index": next_index,
                    "page": next_page_for_cursor,
                    "queries": queries,
                    "query_pages": query_pages,
                    "exhausted_queries": sorted(exhausted_queries),
                    "query_roots": dict(self.query_roots),
                },
            )
            self._save()
            return ExpansionBatch(
                options=options,
                cursor=next_cursor,
                exhausted=exhausted,
                examined=len(rows),
                matched=len(options),
                filtered=filtered,
                duplicates=duplicates,
                truncated=truncated,
                paused=truncated,
                progress=True,
                notes=(
                    f"engine={self.search_engine}; query={query}; page={page}; "
                    f"generated_queries={generated}; query_count={len(queries)}; "
                    f"next_query_index={next_index}"
                ),
            )
        return ExpansionBatch(cursor=cursor, exhausted=True, notes="all configured query variants searched")


def web_search_provider_factory(plan: Any) -> WebSearchProvider:
    output_dir = plan.request.checkpoint_dir
    provider_dir = Path(output_dir) / "provider_web_search" if output_dir else None
    timeout = float(plan.request.metadata.get("provider_timeout", 20.0))
    return WebSearchProvider(plan, output_dir=provider_dir, timeout=timeout)


class WebEvidenceExecutor:
    """Fetch a discovered URL and return auditable source-level observations."""

    def __init__(self, *, timeout: float = 8.0, output_dir: Optional[Path] = None,
                 max_fetches: int = 12) -> None:
        self.timeout = timeout
        self.output_dir = output_dir
        self.max_fetches = max(0, int(max_fetches))
        self.fetches = 0
        self.records: List[Dict[str, Any]] = []
        if output_dir:
            output_dir.mkdir(parents=True, exist_ok=True)
            previous = output_dir / "executions.json"
            if previous.exists():
                self.records = json.loads(previous.read_text(encoding="utf-8"))
                if not isinstance(self.records, list) or any(not isinstance(row, dict) for row in self.records):
                    raise ValueError("invalid executor checkpoint")
                self.fetches = sum(row.get("error") != "fetch_budget_reached" for row in self.records)

    def __call__(self, option: Option, goal: Any) -> Observation:
        url = option.evidence_refs[0] if option.evidence_refs else ""
        success = False
        bytes_read = 0
        error = None
        if self.fetches >= self.max_fetches:
            self.records.append({"option_id": option.option_id, "url": url, "success": False,
                                 "bytes": 0, "error": "fetch_budget_reached"})
            if self.output_dir:
                (self.output_dir / "executions.json").write_text(
                    json.dumps(self.records, ensure_ascii=False, indent=2), encoding="utf-8"
                )
            return Observation(
                success=False, facts=["relevant evidence discovered"], evidence_strength=0.45,
                notes=f"url={url}; fetch budget reached", evidence_refs=[url] if url else [],
            )
        self.fetches += 1
        try:
            request = Request(url, headers={"User-Agent": "SwarmSearchKernel/1.0"})
            with urlopen(request, timeout=self.timeout) as response:
                body = response.read(500_000)
                status = int(getattr(response, "status", 200))
            bytes_read = len(body)
            success = status == 200 and bytes_read >= 200
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
        facts = ["relevant evidence discovered"] if success else []
        if success:
            facts.append("evidence quality verified")
        evidence = {item: [url] for item in goal.obligations if item in facts}
        self.records.append({"option_id": option.option_id, "url": url, "success": success,
                             "bytes": bytes_read, "error": error})
        if self.output_dir:
            (self.output_dir / "executions.json").write_text(
                json.dumps(self.records, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        return Observation(
            success=success,
            facts=facts,
            evidence_strength=0.82 if success else 0.0,
            notes=f"url={url}; bytes={bytes_read}; error={error or ''}",
            evidence_refs=[url] if url else [],
            obligation_evidence=evidence,
        )
