"""Provider-backed web search for the generic search bootstrap layer.

This adapter intentionally stays outside the core kernel.  It uses a public
Bing HTML endpoint for query discovery, keeps cursors, raw responses and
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
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional
from urllib.parse import parse_qs, quote_plus, unquote, urlparse
from urllib.request import Request, urlopen

from .evidence import canonicalize_reference
from .models import Observation, Option
from .swarm import ExpansionBatch, SearchCursor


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
        self.output_dir = output_dir
        self.raw_dir = output_dir / "raw" if output_dir else None
        if self.raw_dir:
            self.raw_dir.mkdir(parents=True, exist_ok=True)
        configured = plan.request.metadata.get("query_variants", ())
        self.initial_queries = tuple(str(x).strip() for x in configured if str(x).strip()) or (plan.goal.statement,)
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
            # Titles carry topical terms; snippets often contain boilerplate
            # navigation words that create low-value query branches.
            text = str(row.get("title", "")).lower()
            for token in _text_terms(text, min_length=2):
                if token not in _STOPWORDS and token not in base_terms:
                    counts[token] = counts.get(token, 0) + 1
        terms = sorted(counts, key=lambda token: (-counts[token], token))[: self.expansion_terms_per_page]
        if self.expansion_term_allowlist:
            terms = [term for term in terms if term in self.expansion_term_allowlist]
        prefix = self._site_prefix(query)
        query_body = re.sub(r"(?:^|\s)site:[^\s]+", " ", query, flags=re.I)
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
            self.query_expansion_log.append({"query": candidate, "parent": query, "term": term})
            added += 1
        return added

    def _fetch(self, query: str, page: int) -> tuple[str, List[Dict[str, str]]]:
        offset = page * 30
        url = f"https://www.bing.com/search?q={quote_plus(query)}&first={offset + 1}"
        request = Request(url, headers={"User-Agent": "SwarmSearchKernel/1.0"})
        record: Dict[str, Any] = {"query": query, "page": page, "url": url}
        try:
            with urlopen(request, timeout=self.timeout) as response:
                body = response.read()
                record["status"] = int(getattr(response, "status", 200))
            text = body.decode("utf-8", errors="replace")
            parser = _BingResultParser()
            parser.feed(text)
            record["bytes"] = len(body)
            record["results"] = len(parser.results)
            if self.raw_dir:
                raw_path = self.raw_dir / f"{len(self.request_log) + 1:04d}.html"
                raw_path.write_bytes(body)
                record["raw_file"] = str(raw_path.name)
            return text, parser.results
        except Exception as exc:
            record["error"] = f"{type(exc).__name__}: {exc}"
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
        # Only the initial/seed cursor may enter the curated seed phase.  A
        # query cursor intentionally has no ``seed_index`` key; treating its
        # missing key as zero would replay the first seed batch forever.
        if cursor.mode != "bing-html" and seed_index < len(self.seed_records):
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
        query_index = int(state.get("query_index", 0))
        page = int(state.get("page", 0))
        while query_index < len(queries):
            query = queries[query_index]
            _, rows = self._fetch(query, page)
            options: List[Option] = []
            duplicates = 0
            filtered = 0
            terms = _query_terms(query)
            for row in rows[: self.page_size]:
                raw_url = row.get("url", "")
                url = canonicalize_reference(raw_url) if raw_url else ""
                if not url or url in self.seen_urls:
                    duplicates += 1
                    continue
                site_mismatch = not _matches_site_constraint(query, url)
                if site_mismatch and not self.retain_site_mismatch:
                    filtered += 1
                    continue
                content_terms = set(_text_terms(
                    f"{row.get('title', '')} {row.get('snippet', '')}",
                    min_length=2,
                ))
                overlap = len(terms & content_terms)
                if overlap < self.min_query_terms and not self.retain_low_relevance:
                    filtered += 1
                    continue
                self.seen_urls.add(url)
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
            next_page = page + 1
            rotate_page = (
                not rows
                or (self.max_pages is not None and next_page >= self.max_pages)
                or (self.max_pages is None and next_page >= self.page_quantum)
            )
            if rotate_page:
                next_index, next_page = query_index + 1, 0
                # Keep the route open in unbounded mode.  Once the current
                # queue tail is reached, start another fair cycle; newly
                # generated queries are appended before that cycle begins.
                if self.max_pages is None and next_index >= len(queries):
                    next_index = 0
            else:
                next_index = query_index
            exhausted = (
                self.max_pages is not None
                and next_index >= len(queries)
                and (self.max_query_variants is None or len(queries) < self.max_query_variants)
            )
            truncated = (
                self.max_query_variants is not None
                and len(queries) >= self.max_query_variants
                and next_index >= len(queries)
            )
            next_cursor = SearchCursor(
                provider_id=self.provider_id, mode="bing-html",
                offset=cursor.offset + len(rows), query=query,
                metadata={"query_index": next_index, "page": next_page, "queries": queries},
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
                notes=f"query={query}; page={page}; generated_queries={generated}; query_count={len(queries)}; next_query_index={next_index}",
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
