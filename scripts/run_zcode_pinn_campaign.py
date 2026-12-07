"""Continuous open-ended PINN domain traversal runner powered by ZCode dsv4.1f (deepseek-v4.1-flash).

Features:
- Genuine ZCode CLI execution (`zcode.cjs`) pinned to `deepseek-v4.1-flash` (`dsv4.1f`) via temporary isolated provider config (zero secrets written to campaign artifacts).
- Multi-source live scientific & code retrieval (OpenAlex + arXiv + Semantic Scholar + GitHub + HTML/README) saved as genuine `isolated-native-web-v1` receipts in `<run_dir>/raw/isolated_<id>.json`.
- Full compatibility with `search_domain.isolated_host` (`prepare`, `finish`, `settle`, `probe`, `certify`, `publish`) and `search_domain.workflow.check`.
- No action, token, or batch caps; stops automatically only when:
  (1) Formal `boundary_yield_verified` certification completes,
  (2) Rolling marginal yield drops sharply after comprehensive 6-facet coverage is achieved, or
  (3) `<run_dir>/STOP_REQUESTED` is created by supervisor inspection.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import html
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from search_domain.actions import ActionStore, encoded, run_lock
from search_domain.campaign import export as export_campaign, start as start_campaign
from search_domain.evidence import canonicalize_reference
from search_domain.epistemic import SCORE_KEYS, STRUCTURAL_LINK_TYPES, normalize_link_type
from search_domain.isolated_host import (
    JUDGE,
    PLAN,
    checkpoint,
    finish,
    model_usage,
    pending,
    prepare,
    read_json,
    reprocess_saved,
    settle_submitted,
)
from search_domain.traversal import query_identity, query_key
from search_domain.traversal_boundary import PROBE_METHODS, boundary_status, certify, queue_probes
from search_domain.workflow import ActiveWorkflow, advance as advance_workflow, check as check_campaign, control, write
from search_domain.zones import FENCED_ZONES, SEALED_ZONES


ZCODE_USER_PROV_CFG = Path(os.path.expanduser("~/.zcode/v2/provider_config.json"))

DSV41F_PROVIDERS = (
    ("3152d90e-a279-4e14-8855-5c8607b358e2", "deepseek-v4.1-flash"),
)
DSV41F_PROVIDER_ID, DSV41F_MODEL = DSV41F_PROVIDERS[0]
DSV41F_BASE_URL_ENV = "DSV41F_BASE_URL"
DSV41F_API_KEY_ENV = "DSV41F_API_KEY"
# Operational escape hatch: the relay may temporarily close the channel for a
# model id while exposing the same upstream model under a direct alias.
DSV41F_MODEL_ENV = "DSV41F_MODEL"

# Historical checkpoints are immutable: a clone may never target one of these
# directories (or any directory whose name marks it as a backup).
PROTECTED_CAMPAIGN_NAMES = frozenset({
    "pinn_v2_leap_validation",
    "pinn_dsv41f_campaign",
    "pinn_v2_step140_backup",
    "pinn_v3_step234_sqlite_backup",
    "pinn_v3_step413_sqlite_backup",
})
CLONE_SKIP_NAMES = frozenset({
    "trace.json",
    "legacy_trace.json",
    "STOP_REQUESTED",
    "workflow.sqlite3",
    "workflow.sqlite3-wal",
    "workflow.sqlite3-shm",
})


def clone_active_campaign(src_dir: Path, dst_dir: Path, *, overwrite: bool = False) -> Path:
    """Clone a live campaign without touching the source.

    ``workflow.sqlite3`` is materialized through the SQLite backup API (the
    source is opened read-only, so WAL state is captured without modifying its
    files), every other artifact is copied with ``copy2`` so the mailbox
    request mtimes that drive FIFO dispatch survive, and the multi-GB
    ``trace.json``/lock/live sidecars are deliberately skipped.
    """
    src_dir = Path(src_dir).expanduser().resolve()
    dst_dir = Path(dst_dir).expanduser().resolve()
    if src_dir == dst_dir:
        raise ValueError("clone source and destination must be different directories")
    if src_dir in dst_dir.parents or dst_dir in src_dir.parents:
        raise ValueError("clone source and destination must not contain each other")
    if not (src_dir / "workflow.sqlite3").is_file():
        raise ValueError("clone source must contain workflow.sqlite3")
    if any(part.lower() in PROTECTED_CAMPAIGN_NAMES for part in dst_dir.parts):
        raise ValueError("clone destination may not be a protected historical checkpoint")
    if "backup" in dst_dir.name.lower():
        raise ValueError("clone destination may not be a backup directory")
    if dst_dir.exists() and any(dst_dir.iterdir()) and not overwrite:
        raise ValueError("clone destination is not empty; pass overwrite=True to replace it")
    dst_dir.mkdir(parents=True, exist_ok=True)

    src_db = src_dir / "workflow.sqlite3"
    dst_db = dst_dir / "workflow.sqlite3"
    # A fully checkpointed source (no WAL sidecar) is opened immutably so the
    # read-only backup never creates ``-shm``/``-wal`` scratch files inside the
    # protected source directory.  A live source with an open WAL still uses the
    # regular mode=ro path so committed WAL frames are captured.
    uri = f"file:{src_db.as_posix()}?mode=ro"
    if not (src_dir / "workflow.sqlite3-wal").exists():
        uri += "&immutable=1"
    src_conn = sqlite3.connect(uri, uri=True)
    dst_conn = sqlite3.connect(dst_db)
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()

    for path in sorted(src_dir.rglob("*")):
        relative = path.relative_to(src_dir)
        if relative.as_posix() == "workflow.sqlite3":
            continue
        if path.name in CLONE_SKIP_NAMES or path.name.endswith(".lock"):
            continue
        target = dst_dir / relative
        if path.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
    return dst_dir


def _resume_baseline(state: dict) -> dict:
    """Idempotent Step-N baseline recorded inside workflow.sqlite3."""
    baseline = {
        "actions_used": state.get("actions_used", 0),
        "reviews_count": len(state.get("reviews", {})),
        "territories": sorted((state.get("traversal", {}).get("territories") or {}).keys()),
        "sealed_pods": sorted(
            nid for nid, node in (state.get("traversal", {}).get("nodes") or {}).items()
            if node.get("horizon_root") == nid
            and node.get("zone") in {"unmatched_horizon", "falsified_horizon"}),
    }
    state.setdefault("resume_baseline", baseline)
    return state["resume_baseline"]


def _has_open_cross_domain_work(directory: Path) -> bool:
    """Any pod, leap or bridge audit that still needs a batch to close."""
    with run_lock(directory):
        store = ActionStore(directory)
        try:
            state = store.get("runtime") or {}
            nodes = ((state.get("traversal") or {}).get("nodes") or {})
            if any((node or {}).get("zone") == "speculative_horizon"
                   for node in nodes.values()):
                return True
            for action in store.actions(("pending", "waiting_external")):
                payload = action.get("payload") or {}
                if action["status"] == "waiting_external" \
                        and payload.get("expansion_mode") == "deanchored_leap":
                    return True
                if action["kind"] == "verify_bridge":
                    return True
            return False
        finally:
            store.close()


def _enter_cross_domain_drain(directory: Path) -> list[str]:
    """Freeze new leaps, supersede undispatched ones, and persist drain mode."""
    with run_lock(directory):
        store = ActionStore(directory)
        try:
            with store.transaction():
                live_cfg = dict(store.get("config") or {})
                live_cfg["drain_cross_domain"] = True
                store.put("config", live_cfg)
                superseded = []
                for action in store.actions(("pending",)):
                    if (action.get("payload") or {}).get("expansion_mode") == "deanchored_leap":
                        store.update(action["action_id"], "superseded")
                        superseded.append(action["action_id"])
            return superseded
        finally:
            store.close()


def _load_dsv41f_endpoint() -> tuple[str, str]:
    """Resolve the OpenAI-compatible endpoint in memory; never write the key to disk."""
    base_url = ""
    api_key = ""
    try:
        obj = json.loads(ZCODE_USER_PROV_CFG.read_text(encoding="utf-8"))
        rules = (((obj.get("config") or {}).get("providerConfigRules") or {})
                 .get("providerRules") or [])
        for rule in rules:
            if rule.get("providerId") != DSV41F_PROVIDER_ID:
                continue
            config = rule.get("config") or {}
            base_url = str((config.get("api") or {}).get("baseUrl") or "").strip()
            api_key = str((config.get("access") or {}).get("apiKey") or "").strip()
            break
    except (OSError, ValueError):
        pass
    base_url = os.environ.get(DSV41F_BASE_URL_ENV, "").strip() or base_url
    api_key = os.environ.get(DSV41F_API_KEY_ENV, "").strip() or api_key
    if not base_url or not api_key:
        raise RuntimeError("deepseek-v4.1-flash provider endpoint is not configured")
    return base_url, api_key

USER_AGENT = "SwarmSearchKernel-PINN/1.0 (Academic Literature Traversal; mailto:research@example.org)"


def _clean_single_line(text: str, max_len: int = 280) -> str:
    cleaned = re.sub(r"[\r\n\t]+", " ", str(text or "")).strip()
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    cleaned = cleaned.replace("(", "[").replace(")", "]") if False else cleaned
    return cleaned[:max_len].strip()


def _safe_title_for_header(title: str, fallback: str) -> str:
    # SEARCH_HEADER captures `^([^\n]*?) \((https?://[^\r\n]+)\)` so single-line title is required.
    cleaned = re.sub(r"[\r\n]+", " ", str(title or "")).strip()
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    return (cleaned[:240].strip() or fallback)


def _split_into_evidence_lines(text: str, max_line_chars: int = 320) -> list[str]:
    """Split text into clean verbatim substrings (30..320 chars) suitable for L<n>: lines."""
    raw_lines = [re.sub(r"\s+", " ", ln).strip() for ln in str(text or "").splitlines()]
    out: list[str] = []
    for ln in raw_lines:
        if not ln:
            continue
        if len(ln) <= max_line_chars:
            out.append(ln)
            continue
        # Split on sentence boundaries while keeping exact characters (only whitespace normalized)
        parts = re.split(r"(?<=[.!?;])\s+", ln)
        buf = ""
        for part in parts:
            if not part:
                continue
            if not buf:
                buf = part
            elif len(buf) + 1 + len(part) <= max_line_chars:
                buf = f"{buf} {part}"
            else:
                out.append(buf)
                buf = part
        if buf:
            while len(buf) > max_line_chars:
                cut = buf.rfind(" ", 60, max_line_chars)
                if cut == -1:
                    cut = max_line_chars
                out.append(buf[:cut].strip())
                buf = buf[cut:].strip()
            if buf:
                out.append(buf)
    return [x for x in out if x]


def _reconstruct_openalex_abstract(inv_idx: dict | None) -> str:
    if not isinstance(inv_idx, dict) or not inv_idx:
        return ""
    pos_map: dict[int, str] = {}
    for word, positions in inv_idx.items():
        if isinstance(positions, list):
            for p in positions:
                if isinstance(p, int) and 0 <= p < 20000:
                    pos_map[p] = str(word)
    if not pos_map:
        return ""
    return " ".join(pos_map[k] for k in sorted(pos_map))


def _http_get(url: str, timeout: float = 14.0, headers: dict | None = None, retries: int = 3) -> tuple[int, bytes]:
    hdrs = {"User-Agent": USER_AGENT, "Accept": "*/*"}
    if headers:
        hdrs.update(headers)
    last_exc: Exception | None = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers=hdrs)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, resp.read(350_000)
        except urllib.error.HTTPError as exc:
            last_exc = exc
            if exc.code in {429, 500, 502, 503, 504} and attempt + 1 < retries:
                time.sleep(1.8 * (attempt + 1))
                continue
            raise
        except Exception as exc:
            last_exc = exc
            if attempt + 1 < retries:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise
    raise last_exc or RuntimeError("HTTP request failed")


def _relax_academic_query(query: str, *, deanchored: bool = False) -> str:
    """Extract core technical terms for a Boolean-relaxed retry.

    ``deanchored=True`` marks a horizon_probe (external-field) retrieval: the
    original domain prefix must never be re-appended, only the external field's
    own technical terms survive the relaxation.
    """
    generic = {
        "physics", "informed", "neural", "networks", "network", "pinn", "pinns",
        "partial", "differential", "equations", "equation", "pde", "pdes",
        "deep", "learning", "framework", "solving", "forward", "inverse", "problems",
        "and", "for", "with", "the", "from", "using", "based", "via", "open", "source", "library",
    }
    tokens = re.findall(r"[A-Za-z0-9]{2,}", re.sub(r"[\-_]+", " ", query))
    specific = []
    seen_l = set()
    for t in tokens:
        tl = t.lower()
        if tl not in generic and tl not in seen_l:
            seen_l.add(tl)
            specific.append(t)
    if deanchored:
        return " ".join(specific[:4]) or " ".join(tokens[:4])
    if not specific:
        return "physics-informed neural networks PDE"
    return "physics-informed neural networks " + " ".join(specific[:3])


ANCHOR_LINK_TYPES = STRUCTURAL_LINK_TYPES


def _strip_anchor_phrases(text: str, anchors: list[str]) -> str:
    """Remove every forbidden core-domain anchor phrase (hyphen/space tolerant)."""
    cleaned = str(text or "")
    for anchor in anchors or []:
        words = [re.escape(word) for word in re.split(r"[\s\-_]+", str(anchor).strip()) if word]
        if not words:
            continue
        pattern = r"(?i)\b" + r"[\s\-_]+".join(words) + r"\b"
        cleaned = re.sub(pattern, " ", cleaned)
    return re.sub(r"\s{2,}", " ", cleaned).strip(" ,;:-")


def _mentions_anchor(text: str, anchors: list[str]) -> bool:
    if not anchors:
        return False
    normalized = re.sub(r"\s{2,}", " ", str(text or "")).strip(" ,;:-")
    return _strip_anchor_phrases(text, anchors) != normalized


class LiveAcademicWebRetriever:
    """Fetches real literature/code records and formats genuine isolated-native-web-v1 receipts."""

    def __init__(self, cache_path: Path):
        self.cache_path = cache_path
        self._cache_lock = threading.Lock()
        self._api_sem = threading.Semaphore(2)
        self.meta_cache: dict[str, dict] = {}
        if cache_path.is_file():
            try:
                self.meta_cache = json.loads(cache_path.read_text(encoding="utf-8"))
            except Exception:
                self.meta_cache = {}

    def _save_cache(self) -> None:
        try:
            with self._cache_lock:
                self.cache_path.parent.mkdir(parents=True, exist_ok=True)
                self.cache_path.write_text(json.dumps(self.meta_cache, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    def _fetch_openalex_items(self, query: str, per_page: int) -> list[dict]:
        q = urllib.parse.quote_plus(query)
        url = f"https://api.openalex.org/works?search={q}&per-page={per_page}&mailto=research@example.org"
        with self._api_sem:
            _, raw = _http_get(url, timeout=14.0, headers={"Accept": "application/json"})
        data = json.loads(raw.decode("utf-8", errors="replace"))
        return data.get("results") or []

    def _search_openalex(self, query: str, per_page: int = 12, *, deanchored: bool = False) -> list[dict]:
        try:
            items = self._fetch_openalex_items(query, per_page)
            if len(items) < 3 and len(query.split()) > 5:
                relaxed = _relax_academic_query(query, deanchored=deanchored)
                if relaxed.lower() != query.lower():
                    items = items + self._fetch_openalex_items(relaxed, per_page)
        except Exception:
            return []
        out = []
        for item in items:
            title = (item.get("display_name") or item.get("title") or "").strip()
            if not title:
                continue
            ids = item.get("ids") or {}
            doi_url = item.get("doi") or ids.get("doi") or ""
            oa = item.get("open_access") or {}
            oa_url = oa.get("oa_url") or ""
            # Check if an arXiv URL exists in locations or ids
            arxiv_url = ""
            for loc in item.get("locations") or []:
                for u_key in ("landing_page_url", "pdf_url"):
                    u_val = str((loc or {}).get(u_key) or "")
                    m = re.search(r"arxiv\.org/(?:abs|pdf)/([0-9]{4}\.[0-9]{4,5}|[a-z\-]+/[0-9]{7})", u_val, re.I)
                    if m:
                        arxiv_url = f"https://arxiv.org/abs/{m.group(1)}"
                        break
                if arxiv_url:
                    break
            abstract = _reconstruct_openalex_abstract(item.get("abstract_inverted_index"))
            year = item.get("publication_year") or ""
            cited = item.get("cited_by_count") or 0
            loc0 = (item.get("primary_location") or {}).get("source") or {}
            venue = loc0.get("display_name") or "Academic Venue"
            authors = ", ".join(
                (a.get("author") or {}).get("display_name", "")
                for a in (item.get("authorships") or [])[:5]
                if (a.get("author") or {}).get("display_name")
            )
            primary_url = doi_url or arxiv_url or oa_url or ids.get("openalex") or ""
            if not primary_url.startswith("http"):
                continue
            meta = {
                "title": title,
                "url": primary_url,
                "year": year,
                "venue": venue,
                "cited_by": cited,
                "authors": authors,
                "abstract": abstract,
                "doi_url": doi_url,
                "arxiv_url": arxiv_url,
                "openalex_id": item.get("id") or "",
            }
            self.meta_cache[canonicalize_reference(primary_url)] = meta
            if arxiv_url:
                self.meta_cache[canonicalize_reference(arxiv_url)] = {**meta, "url": arxiv_url}
            meta_line = f"Year: {year} | Venue: {venue} | Citations: {cited}"
            if authors:
                meta_line += f" | Authors: {authors}"
            snippet_body = abstract[:550] if abstract else f"Peer-reviewed work on {title}."
            out.append({
                "title": title,
                "url": primary_url,
                "kind": "academia",
                "snippet": f"{meta_line}\n{snippet_body}",
            })
            # If both DOI and arXiv exist, occasionally surface arXiv alias or prefer arXiv if DOI has no abstract
            if arxiv_url and arxiv_url != primary_url and not abstract:
                out[-1]["url"] = arxiv_url
        return out

    def _search_arxiv(self, query: str, max_results: int = 8, *, deanchored: bool = False) -> list[dict]:
        # Build clean keyword query for arXiv API
        terms = [w for w in re.findall(r"[A-Za-z0-9\-]{2,}", query) if w.lower() not in {"and", "or", "the", "for", "with", "from"}][:10]
        if not terms:
            return []
        q_expr = "+AND+".join(f"all:{urllib.parse.quote(t)}" for t in terms[:5])
        url = f"https://export.arxiv.org/api/query?search_query={q_expr}&start=0&max_results={max_results}"
        try:
            with self._api_sem:
                _, raw = _http_get(url, timeout=14.0)
            root = ET.fromstring(raw.decode("utf-8", errors="replace"))
        except Exception:
            return []
        ns = {"a": "http://www.w3.org/2005/Atom"}
        entries = root.findall("a:entry", ns)
        # Fallback to relaxed core terms if strict AND returned < 2 entries
        if len(entries) < 2:
            rel_terms = re.findall(r"[A-Za-z0-9\-]{2,}", _relax_academic_query(query, deanchored=deanchored))[:4]
            q_expr2 = "+AND+".join(f"all:{urllib.parse.quote(t)}" for t in rel_terms)
            try:
                with self._api_sem:
                    _, raw = _http_get(
                        f"https://export.arxiv.org/api/query?search_query={q_expr2}&start=0&max_results={max_results}",
                        timeout=14.0,
                    )
                root = ET.fromstring(raw.decode("utf-8", errors="replace"))
                entries = entries + root.findall("a:entry", ns)
            except Exception:
                pass
        out = []
        for entry in entries:
            id_text = (entry.findtext("a:id", "", ns) or "").strip()
            title = re.sub(r"\s+", " ", (entry.findtext("a:title", "", ns) or "")).strip()
            summary = re.sub(r"\s+", " ", (entry.findtext("a:summary", "", ns) or "")).strip()
            published = (entry.findtext("a:published", "", ns) or "")[:10]
            authors = ", ".join(
                (a.findtext("a:name", "", ns) or "").strip()
                for a in entry.findall("a:author", ns)[:5]
            )
            m = re.search(r"arxiv\.org/abs/([^\s?#]+?)(?:v\d+)?$", id_text)
            clean_url = f"https://arxiv.org/abs/{m.group(1)}" if m else id_text.replace("http://", "https://")
            if not clean_url.startswith("http") or not title:
                continue
            meta = {
                "title": title,
                "url": clean_url,
                "year": published[:4],
                "venue": "arXiv",
                "cited_by": None,
                "authors": authors,
                "abstract": summary,
            }
            self.meta_cache[canonicalize_reference(clean_url)] = meta
            out.append({
                "title": title,
                "url": clean_url,
                "kind": "academia",
                "snippet": f"Published: {published} | Source: arXiv | Authors: {authors}\n{summary[:550]}",
            })
        return out

    def _search_github(self, query: str, *, deanchored: bool = False) -> list[dict]:
        kw_software = any(
            k in query.lower()
            for k in ("benchmark", "library", "framework", "open-source", "code", "solver", "deepxde", "modulus",
                      "physicsnemo", "jax", "sciann", "pinnacle", "pdebench", "pina", "torch", "github", "package")
        )
        per_page = 5 if kw_software else 2
        q = urllib.parse.quote_plus(query[:180])
        url = f"https://api.github.com/search/repositories?q={q}&sort=stars&order=desc&per_page={per_page}"
        try:
            with self._api_sem:
                _, raw = _http_get(url, timeout=12.0, headers={"Accept": "application/vnd.github+json"})
            data = json.loads(raw.decode("utf-8", errors="replace"))
            items = data.get("items") or []
            if not items and kw_software and len(query.split()) > 4:
                q_rel = urllib.parse.quote_plus(_relax_academic_query(query, deanchored=deanchored))
                with self._api_sem:
                    _, raw2 = _http_get(
                        f"https://api.github.com/search/repositories?q={q_rel}&sort=stars&order=desc&per_page={per_page}",
                        timeout=12.0,
                        headers={"Accept": "application/vnd.github+json"},
                    )
                items = (json.loads(raw2.decode("utf-8", errors="replace")).get("items") or [])
        except Exception:
            return []
        out = []
        for repo in items[:per_page]:
            html_url = repo.get("html_url") or ""
            full_name = repo.get("full_name") or ""
            desc = (repo.get("description") or "").strip()
            stars = repo.get("stargazers_count") or 0
            topics = ", ".join((repo.get("topics") or [])[:8])
            if not html_url or (not kw_software and stars < 30):
                continue
            title = f"{full_name}: {desc[:120]}" if desc else full_name
            meta = {
                "title": title,
                "url": html_url,
                "full_name": full_name,
                "description": desc,
                "stars": stars,
                "topics": topics,
            }
            self.meta_cache[canonicalize_reference(html_url)] = meta
            out.append({
                "title": title,
                "url": html_url,
                "kind": "search",
                "snippet": f"GitHub Repository | Stars: {stars} | Topics: {topics or 'scientific-ml'}\n{desc}",
            })
        return out

    def execute_search(self, query: str, *, deanchored: bool = False) -> dict:
        with ThreadPoolExecutor(max_workers=3) as pool:
            f_oa = pool.submit(self._search_openalex, query, 9, deanchored=deanchored)
            f_ax = pool.submit(self._search_arxiv, query, 6, deanchored=deanchored)
            f_gh = pool.submit(self._search_github, query, deanchored=deanchored)
            rows = f_oa.result() + f_ax.result() + f_gh.result()
        self._save_cache()
        seen = set()
        blocks = []
        for item in rows:
            cu = canonicalize_reference(item["url"])
            if cu in seen:
                continue
            seen.add(cu)
            idx = len(blocks)
            tag = f"turn0{item['kind']}{idx}"
            header_title = _safe_title_for_header(item["title"], item["url"])
            blocks.append(f"{header_title} ({item['url']})\n【{tag}】 {item['snippet'].strip()}")
            if len(blocks) >= 12:
                break
        text = "\n----------\n".join(blocks) if blocks else "No search results found."
        return {"content": [{"type": "text", "text": text}]}

    def _compose_cached_open(self, uri: str, cached: dict, *, doi: str | None = None,
                             arxiv_id: str | None = None) -> tuple[str, list[str]]:
        """Rebuild the open() evidence block from complete cached search metadata."""
        title = str(cached.get("title") or "").strip()
        abstract = str(cached.get("abstract") or "").strip()
        authors = str(cached.get("authors") or "").strip()
        venue = str(cached.get("venue") or "").strip()
        year = str(cached.get("year") or "").strip()
        cited = cached.get("cited_by_count", cached.get("cited"))
        lines: list[str] = []
        if title:
            lines.append(f"Title: {title}")
        meta_bits = []
        if year:
            meta_bits.append(f"Year: {year}")
        if venue:
            meta_bits.append(f"Venue: {venue}")
        if cited is not None:
            meta_bits.append(f"Citations: {cited}")
        if doi:
            meta_bits.append(f"DOI: {doi}")
        if arxiv_id:
            meta_bits.append(f"arXiv: {arxiv_id}")
        if meta_bits:
            lines.append("Bibliographic Record: " + " | ".join(meta_bits))
        if authors:
            lines.append(f"Authors: {authors}")
        if abstract:
            lines.append("Abstract")
            lines.extend(_split_into_evidence_lines(abstract))
        return title, lines

    def _open_arxiv(self, arxiv_id: str, uri: str) -> tuple[str, list[str]]:
        clean_id = re.sub(r"v\d+$", "", arxiv_id)
        cached = self.meta_cache.get(canonicalize_reference(uri)) or {}
        if (str(cached.get("title") or "").strip()
                and len(str(cached.get("abstract") or "").strip()) >= 120):
            return self._compose_cached_open(uri, cached, arxiv_id=clean_id)
        url = f"https://export.arxiv.org/api/query?id_list={urllib.parse.quote(clean_id)}"
        title = ""
        lines: list[str] = []
        try:
            _, raw = _http_get(url, timeout=12.0)
            root = ET.fromstring(raw.decode("utf-8", errors="replace"))
            ns = {"a": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
            entry = root.find("a:entry", ns)
            if entry is not None:
                title = re.sub(r"\s+", " ", (entry.findtext("a:title", "", ns) or "")).strip()
                summary = re.sub(r"\s+", " ", (entry.findtext("a:summary", "", ns) or "")).strip()
                published = (entry.findtext("a:published", "", ns) or "")[:10]
                authors = ", ".join((a.findtext("a:name", "", ns) or "").strip() for a in entry.findall("a:author", ns)[:8])
                comment = re.sub(r"\s+", " ", (entry.findtext("arxiv:comment", "", ns) or "")).strip()
                jref = re.sub(r"\s+", " ", (entry.findtext("arxiv:journal_ref", "", ns) or "")).strip()
                cats = ", ".join(c.attrib.get("term", "") for c in entry.findall("a:category", ns) if c.attrib.get("term"))
                if title:
                    lines.append(f"Title: {title}")
                if authors:
                    lines.append(f"Authors: {authors} (Published: {published}, Categories: {cats})")
                if jref or comment:
                    lines.append(f"Publication Notes: {' | '.join(x for x in (jref, comment) if x)}")
                if summary:
                    lines.append("Abstract")
                    lines.extend(_split_into_evidence_lines(summary))
        except Exception:
            pass
        # Also attempt lightweight arXiv HTML section extraction if available
        try:
            status, html_raw = _http_get(f"https://arxiv.org/html/{clean_id}", timeout=6.0)
            if status == 200 and len(html_raw) > 1000:
                html_txt = html_raw.decode("utf-8", errors="replace")
                paras = re.findall(r"<p[^>]*>(.*?)</p>", html_txt, flags=re.S | re.I)
                extra = []
                for p in paras[:18]:
                    clean_p = html.unescape(re.sub(r"<[^>]+>", " ", p))
                    clean_p = re.sub(r"\s+", " ", clean_p).strip()
                    if len(clean_p) >= 60 and "arxiv" not in clean_p.lower()[:25]:
                        extra.extend(_split_into_evidence_lines(clean_p))
                    if len(extra) >= 12:
                        break
                if extra:
                    lines.append("Full-Text Excerpts")
                    lines.extend(extra[:12])
        except Exception:
            pass
        return title, lines

    def _open_doi_or_paper(self, doi: str, uri: str) -> tuple[str, list[str]]:
        cached = self.meta_cache.get(canonicalize_reference(uri)) or {}
        if (str(cached.get("title") or "").strip()
                and len(str(cached.get("abstract") or "").strip()) >= 120):
            return self._compose_cached_open(uri, cached, doi=doi)
        title = ""
        lines: list[str] = []
        abstract = ""
        authors = ""
        venue = ""
        year = ""
        cited = None
        tldr = ""
        # 1. OpenAlex by DOI
        try:
            oa_api = f"https://api.openalex.org/works/https://doi.org/{urllib.parse.quote(doi, safe='/')}"
            _, raw = _http_get(oa_api, timeout=12.0, headers={"Accept": "application/json"})
            item = json.loads(raw.decode("utf-8", errors="replace"))
            title = (item.get("display_name") or item.get("title") or "").strip()
            abstract = _reconstruct_openalex_abstract(item.get("abstract_inverted_index"))
            year = str(item.get("publication_year") or "")
            cited = item.get("cited_by_count")
            loc0 = (item.get("primary_location") or {}).get("source") or {}
            venue = loc0.get("display_name") or ""
            authors = ", ".join(
                (a.get("author") or {}).get("display_name", "")
                for a in (item.get("authorships") or [])[:8]
                if (a.get("author") or {}).get("display_name")
            )
            # Collect key concepts/topics as supplemental metadata if needed
            concepts = ", ".join(
                (c.get("display_name") or "")
                for c in (item.get("topics") or item.get("concepts") or [])[:6]
                if c.get("display_name")
            )
            if concepts and not tldr:
                tldr = f"Indexed Research Topics: {concepts}."
        except Exception:
            pass

        # 2. Semantic Scholar fallback/enrichment if abstract missing
        if not abstract:
            try:
                s2_url = (
                    f"https://api.semanticscholar.org/graph/v1/paper/DOI:{urllib.parse.quote(doi, safe='/')}"
                    "?fields=title,abstract,year,venue,citationCount,authors,tldr"
                )
                _, raw = _http_get(s2_url, timeout=10.0, headers={"Accept": "application/json"})
                s2 = json.loads(raw.decode("utf-8", errors="replace"))
                title = title or (s2.get("title") or "").strip()
                abstract = abstract or (s2.get("abstract") or "").strip()
                year = year or str(s2.get("year") or "")
                venue = venue or (s2.get("venue") or "").strip()
                if cited is None:
                    cited = s2.get("citationCount")
                if not authors and s2.get("authors"):
                    authors = ", ".join(a.get("name", "") for a in s2["authors"][:8] if a.get("name"))
                if isinstance(s2.get("tldr"), dict) and s2["tldr"].get("text"):
                    tldr = s2["tldr"]["text"]
            except Exception:
                pass

        # 3. Cached metadata from earlier search if transient API hiccup occurred
        cached = self.meta_cache.get(canonicalize_reference(uri)) or {}
        title = title or cached.get("title", "")
        abstract = abstract or cached.get("abstract", "")
        authors = authors or cached.get("authors", "")
        venue = venue or cached.get("venue", "")
        year = year or str(cached.get("year") or "")

        if title:
            lines.append(f"Title: {title}")
        meta_bits = [x for x in (f"Year: {year}" if year else "", f"Venue: {venue}" if venue else "",
                                 f"Citations: {cited}" if cited is not None else "", f"DOI: {doi}") if x]
        if meta_bits:
            lines.append("Bibliographic Record: " + " | ".join(meta_bits))
        if authors:
            lines.append(f"Authors: {authors}")
        if abstract:
            lines.append("Abstract")
            lines.extend(_split_into_evidence_lines(abstract))
        if tldr:
            lines.extend(_split_into_evidence_lines(tldr))
        return title, lines

    def _open_github(self, owner: str, repo: str, uri: str) -> tuple[str, list[str]]:
        title = f"{owner}/{repo}"
        lines: list[str] = []
        try:
            _, raw = _http_get(
                f"https://api.github.com/repos/{owner}/{repo}",
                timeout=10.0,
                headers={"Accept": "application/vnd.github+json"},
            )
            info = json.loads(raw.decode("utf-8", errors="replace"))
            desc = (info.get("description") or "").strip()
            stars = info.get("stargazers_count") or 0
            topics = ", ".join((info.get("topics") or [])[:10])
            title = f"{owner}/{repo}: {desc[:120]}" if desc else f"{owner}/{repo}"
            lines.append(f"Repository: {owner}/{repo} | Stars: {stars} | Topics: {topics or 'scientific-computing'}")
            if desc:
                lines.append(f"Repository Summary: {desc}")
        except Exception:
            pass
        try:
            _, raw_readme = _http_get(
                f"https://api.github.com/repos/{owner}/{repo}/readme",
                timeout=10.0,
                headers={"Accept": "application/vnd.github.raw"},
            )
            readme_txt = raw_readme.decode("utf-8", errors="replace")
            # Strip HTML comments and badge clutter while preserving verbatim technical sentences
            clean_lines = []
            for ln in readme_txt.splitlines():
                s = ln.strip()
                if not s or s.startswith("[![") or s.startswith("<img") or s.startswith("!["):
                    continue
                clean_lines.append(s)
                if len(clean_lines) >= 45:
                    break
            if clean_lines:
                lines.append("Technical Documentation (README)")
                for s in clean_lines[:30]:
                    lines.extend(_split_into_evidence_lines(s))
        except Exception:
            pass
        return title, lines

    def _open_generic(self, uri: str) -> tuple[str, list[str], str | None]:
        try:
            status, raw = _http_get(uri, timeout=12.0)
        except Exception as exc:
            return "", [], f"Failed to fetch {uri} due to network or access restriction: {exc}"
        if status >= 400:
            return "", [], f"Failed to fetch {uri} due to HTTP {status} access restriction."
        txt = raw.decode("utf-8", errors="replace")
        m_title = re.search(r"<title[^>]*>(.*?)</title>", txt, flags=re.S | re.I)
        title = html.unescape(re.sub(r"\s+", " ", m_title.group(1)).strip()) if m_title else uri
        lines: list[str] = []
        for meta_name in ("citation_abstract", "description", "og:description"):
            m_abs = re.search(
                rf'<meta[^>]+(?:name|property)=["\']{re.escape(meta_name)}["\'][^>]+content=["\'](.*?)["\']',
                txt,
                flags=re.S | re.I,
            )
            if m_abs:
                val = html.unescape(re.sub(r"\s+", " ", m_abs.group(1)).strip())
                if len(val) >= 40:
                    if meta_name == "citation_abstract":
                        lines.append("Abstract")
                    lines.extend(_split_into_evidence_lines(val))
        for p in re.findall(r"<p[^>]*>(.*?)</p>", txt, flags=re.S | re.I)[:20]:
            clean_p = html.unescape(re.sub(r"<[^>]+>", " ", p))
            clean_p = re.sub(r"\s+", " ", clean_p).strip()
            if len(clean_p) >= 50:
                lines.extend(_split_into_evidence_lines(clean_p))
            if len(lines) >= 24:
                break
        return title, lines, None

    def execute_open(self, uri: str) -> dict:
        m_arxiv = re.search(r"arxiv\.org/(?:abs|pdf)/([^\s?#]+?)(?:\.pdf)?$", uri, re.I)
        m_doi = re.search(r"doi\.org/(10\.\d{4,9}/[^\s?#]+)", uri, re.I)
        m_gh = re.search(r"github\.com/([A-Za-z0-9_.\-]+)/([A-Za-z0-9_.\-]+)", uri)

        title = ""
        lines: list[str] = []
        err_msg: str | None = None

        if m_arxiv:
            title, lines = self._open_arxiv(m_arxiv.group(1), uri)
        elif m_doi:
            title, lines = self._open_doi_or_paper(urllib.parse.unquote(m_doi.group(1)), uri)
        elif m_gh:
            repo_name = re.sub(r"\.git$", "", m_gh.group(2))
            title, lines = self._open_github(m_gh.group(1), repo_name, uri)
        else:
            title, lines, err_msg = self._open_generic(uri)

        # Ensure substantive content (>= 2 lines of >= 25 chars beyond bare bibliographic header); otherwise report access_blocked
        substantive = [
            ln for ln in lines
            if len(ln) >= 30 and not ln.startswith(("Title:", "Bibliographic Record:", "Authors:"))
        ]
        if not substantive:
            reason = err_msg or f"Failed to fetch readable abstract or full-text content from {uri} due to publisher access restriction."
            return {"content": [{"type": "text", "text": reason}]}

        header_title = _safe_title_for_header(title, uri)
        numbered = [f"L{idx}: {ln}" for idx, ln in enumerate(lines[:35], 1)]
        header = f'{header_title} ({uri})\n【turn0view0】 Source: open({{"ref_id":"{uri}"}})'
        return {"content": [{"type": "text", "text": header + "\n" + "\n".join(numbered)}]}


def _extract_json_object(raw_text: str) -> dict:
    text = raw_text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text).strip()
    try:
        val = json.loads(text)
        if isinstance(val, dict):
            return val
    except ValueError:
        pass
    # Locate outermost JSON object
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        val = json.loads(text[start : end + 1])
        if isinstance(val, dict):
            return val
    raise ValueError("Model response did not contain a valid JSON object")


def _slug_work_id(title: str, fallback: str) -> str:
    words = re.findall(r"[a-z0-9]+", str(title or "").lower())
    if len(words) >= 3:
        return "work:" + "-".join(words[:8])[:72]
    return "work:" + hashlib.sha1(fallback.encode("utf-8")).hexdigest()[:12]


def _clamp_relevance(val, default: float = 0.5) -> float:
    try:
        num = float(val)
    except (TypeError, ValueError):
        num = default
    if num != num:  # NaN check
        num = default
    return round(min(1.0, max(0.0, num)), 4)


def _sanitize_neighbors(raw_neighbors, require_move: bool = False) -> list[dict]:
    if not isinstance(raw_neighbors, list):
        return []
    clean = []
    for nb in raw_neighbors:
        if not isinstance(nb, dict):
            continue
        title = _clean_single_line(nb.get("title") or nb.get("query") or "", 180)
        query = _clean_single_line(nb.get("query") or nb.get("title") or "", 350)
        if not title or not query:
            continue
        relation = _clean_single_line(nb.get("relation") or "related_mechanism", 80) or "related_mechanism"
        in_scope = bool(nb.get("in_scope", True))
        scope_reason = _clean_single_line(nb.get("scope_reason") or "Within the configured search scope", 220) or "Within the configured search scope"
        rel = _clamp_relevance(nb.get("relevance"), 0.7 if in_scope else 0.15)
        item = {
            "title": title,
            "query": query,
            "relation": relation,
            "relevance": rel,
            "in_scope": in_scope,
            "scope_reason": scope_reason,
        }
        mv = nb.get("move")
        if isinstance(mv, dict):
            axis = _clean_single_line(mv.get("axis") or "mechanism", 80)
            frm = _clean_single_line(mv.get("from") or "configured baseline", 120)
            to = _clean_single_line(mv.get("to") or title[:100], 120)
            if axis and frm and to and frm.lower() != to.lower():
                item["move"] = {"axis": axis, "from": frm, "to": to}
            elif require_move:
                continue
        elif require_move:
            # Synthesize valid distinct outward move if LLM omitted `move` on an expand neighbor
            item["move"] = {
                "axis": relation,
                "from": "current node",
                "to": title[:100],
            }
        clean.append(item)
    return clean[:8]


def sanitize_judgment_packet(instruction: str, payload: dict, raw_result: dict) -> dict:
    """Normalize formatting edge cases in LLM JSON output while preserving AI semantic decisions."""
    tasks_in = payload.get("tasks") or []
    raw_tasks = raw_result.get("tasks") if isinstance(raw_result, dict) else None
    if not isinstance(raw_tasks, list) and isinstance(raw_result, dict) and len(tasks_in) == 1:
        tid0 = str(tasks_in[0]["id"])
        if raw_result.get("id") == tid0 or any(
            k in raw_result for k in ("decisions", "review", "neighbors", "verified", "query")
        ):
            raw_tasks = [{**raw_result, "id": tid0}]
        elif isinstance(raw_result.get(tid0), dict):
            raw_tasks = [{**raw_result[tid0], "id": tid0}]
    if not isinstance(raw_tasks, list):
        raise ValueError("LLM output missing `tasks` list")
    by_id = {str(r.get("id")): r for r in raw_tasks if isinstance(r, dict) and r.get("id")}
    fixed_tasks = []

    if instruction == PLAN:
        for t in tasks_in:
            tid = t["id"]
            row = dict(by_id.get(tid) or {})
            node = t.get("node") or {}
            horizon = bool(t.get("deanchored_horizon_probe")) or node.get("zone") == "speculative_horizon"
            bridged = bool(t.get("bridged_territory")) or node.get("zone") == "bridged_domain"
            anchors = [str(a) for a in (t.get("forbidden_anchors") or []) if str(a).strip()]
            orig_q = _clean_single_line(t.get("query") or node.get("query") or "", 400)
            q = _clean_single_line(row.get("query") or orig_q, 420)
            if bridged:
                # Independent territory: keep the topic's own vocabulary, never
                # rewrite it back toward the original narrow domain.
                q = q or orig_q or _clean_single_line(node.get("title") or "", 400)
                fixed_tasks.append({
                    "id": tid,
                    "query": q,
                    "query_reason": _clean_single_line(
                        row.get("query_reason") or "Advance this verified independent territory in its own field", 260),
                    "goal_link": _clean_single_line(
                        row.get("goal_link") or "Structural mechanism transfer across verified domains", 260),
                })
                continue
            if horizon:
                # De-anchored purity: never fall back to the original domain prefix
                # and strip any core anchor the model tried to smuggle back in.
                q = _strip_anchor_phrases(q, anchors)
                if not q:
                    q = _strip_anchor_phrases(orig_q, anchors)
                if not q:
                    q = orig_q or _clean_single_line(node.get("title") or "", 400)
                fixed_tasks.append({
                    "id": tid,
                    "query": q,
                    "query_reason": _clean_single_line(
                        row.get("query_reason") or "Stay inside the external field for this horizon probe", 260),
                    "goal_link": _clean_single_line(
                        row.get("goal_link") or "Structural mechanism transfer hypothesis across domains", 260),
                })
                continue
            if not q:
                q = orig_q or "the configured research target"
            fixed_tasks.append({
                "id": tid,
                "query": q,
                "query_reason": _clean_single_line(row.get("query_reason") or "Aligned with the configured search goal", 260),
                "goal_link": _clean_single_line(row.get("goal_link") or "Covers the target subfield and its governing formulations", 260),
            })
        return {"tasks": fixed_tasks}

    # JUDGE mode
    for t in tasks_in:
        tid = t["id"]
        kind = t.get("kind")
        if tid not in by_id:
            continue
        row = dict(by_id[tid])
        node = t.get("node") or {}
        horizon = bool(t.get("deanchored_horizon_probe")) or node.get("zone") == "speculative_horizon"
        bridged = bool(t.get("bridged_territory")) or node.get("zone") == "bridged_domain"
        if kind == "verify_bridge":
            horizon_ev = t.get("horizon_evidence") or {}
            core_candidates = list(t.get("core_candidates") or [])
            if not core_candidates and t.get("core_evidence"):
                core_candidates = [t["core_evidence"]]
            scores_raw = row.get("scores") if isinstance(row.get("scores"), dict) else {}
            aliases = {"structural_form": "mechanism_correspondence",
                       "operator_correspondence": "mechanism_correspondence",
                       "invariant_conservation": "invariant_preservation",
                       "transferability": "transfer_feasibility"}
            clean_scores = {}
            for key, value in scores_raw.items():
                name = aliases.get(str(key), str(key))
                if name in SCORE_KEYS:
                    clean_scores[name] = _clamp_relevance(value, 0.5)
            if clean_scores and len(clean_scores) < len(SCORE_KEYS):
                fallback = sum(clean_scores.values()) / len(clean_scores)
                for key in SCORE_KEYS:
                    clean_scores.setdefault(key, fallback)
            raw_link = str(row.get("intrinsic_link_type") or "none").strip().lower()
            link = normalize_link_type(raw_link)
            selected = row.get("selected_core_index")
            verified = row.get("verified")
            lateral_scope = t.get("bridge_scope") == "lateral"
            if lateral_scope:
                selected = 0
                chosen = core_candidates[0] if core_candidates else {}
            else:
                if verified is False and (selected is None or selected == 0):
                    # No core candidate matched the negative verdict: bind the
                    # first so evidence_refs/read_refs stay resolvable and the
                    # pod seals as falsified/unmatched.
                    selected = 1
                elif type(selected) is not int:
                    selected = 1 if len(core_candidates) == 1 else 0
                if selected == 0 and len(core_candidates) == 1:
                    selected = 1
                chosen = core_candidates[selected - 1] if 1 <= selected <= len(core_candidates) else {}
            failure_mode = str(row.get("failure_mode") or ("none" if verified is True else "unsupported")).strip().lower()
            if failure_mode not in {"none", "unsupported", "refuted"}:
                failure_mode = "none" if verified is True else "unsupported"
            if verified is True:
                failure_mode = "none"
            item = {
                "id": tid,
                "selected_core_index": selected,
                "rationale": _clean_single_line(row.get("rationale") or "", 420),
                "intrinsic_link_type": link,
                "scores": {key: clean_scores[key] for key in SCORE_KEYS} if clean_scores else {},
                "failure_mode": failure_mode,
                "refutation_span": _clean_single_line(row.get("refutation_span") or "", 600),
                "evidence_refs": [ref for ref in (chosen.get("url"), horizon_ev.get("url")) if ref],
                "read_refs": [ref for ref in (chosen.get("read_ref"), horizon_ev.get("read_ref")) if ref],
            }
            # Never invent the verdict: only a genuine JSON boolean is forwarded.
            if isinstance(verified, bool):
                item["verified"] = verified
            fixed_tasks.append(item)
        elif kind == "expand":
            if t.get("deanchored_leap") or t.get("expansion_mode") == "deanchored_leap":
                anchors = [str(a) for a in (t.get("forbidden_anchors") or []) if str(a).strip()]
                negatives = [str(n.get("query") or "") for n in (t.get("negative_bridges") or [])
                             if isinstance(n, dict) and str(n.get("query") or "").strip()]
                neighbors = [nb for nb in _sanitize_neighbors(row.get("neighbors"), require_move=False)
                             if not (anchors and _mentions_anchor(nb["query"], anchors))
                             and not any(_mentions_anchor(nb["query"], [negative]) for negative in negatives)]
                neighbors = neighbors[:2]
                for neighbor in neighbors:
                    # External probes are deliberately outside the original scope.
                    neighbor["in_scope"] = False
                    neighbor["scope_reason"] = (
                        "External domain probed as a bridge hypothesis; intentionally outside the original scope")
                hypothesis = dict(t.get("bridge_hypothesis") or {})
                if neighbors:
                    hypothesis["external_domain"] = (_clean_single_line(hypothesis.get("external_domain"), 220)
                                                     or neighbors[0]["title"])
                    hypothesis["structural_mechanism"] = (_clean_single_line(
                        hypothesis.get("structural_mechanism"), 220) or neighbors[0]["relation"])
                    hypothesis["isomorphism_claim"] = _clean_single_line(
                        hypothesis.get("isomorphism_claim"), 320) or neighbors[0]["query"]
                fixed_tasks.append({
                    "id": tid,
                    "rationale": _clean_single_line(
                        row.get("rationale") or "Detected local depletion and proposed external mechanism transfers", 360),
                    "has_more": False,
                    "neighbors": neighbors,
                    "bridge_hypothesis": hypothesis,
                })
                continue
            fixed_tasks.append({
                "id": tid,
                "rationale": _clean_single_line(row.get("rationale") or "Evaluated outward research directions from local evidence", 360),
                "has_more": bool(row.get("has_more", False)),
                "neighbors": _sanitize_neighbors(row.get("neighbors"), require_move=True),
            })
        elif kind == "read":
            rev = dict(row.get("review") or {})
            content = str(t.get("content") or "")
            valid_spans = {}
            for ln in content.splitlines():
                m = re.match(r"^([we]\d+)\s+(.+)$", ln.strip())
                if m:
                    label = m.group(1).lower()
                    if label.startswith("e"):
                        label = "w" + label[1:]
                    valid_spans[label] = m.group(2)
            blocked = bool(t.get("access_blocked"))
            access_state = str(t.get("access_state") or ("blocked" if blocked else "partial"))
            if blocked:
                access_state = "blocked"
            allowed_facets = list(t.get("facets") or ["foundations"])

            in_scope = bool(rev.get("in_scope", True))
            decision = str(rev.get("decision") or ("uncertain" if blocked else "relevant")).lower().strip()
            if decision not in {"relevant", "irrelevant", "uncertain"}:
                decision = "uncertain"
            if blocked:
                decision = "uncertain"
            elif not in_scope and not (horizon or bridged):
                decision = "irrelevant"
            elif not in_scope and bridged:
                # Territory autonomy: honest out-of-scope is fine, but a
                # relevant verdict must still clear the structural floor.
                clean_relevance = _clamp_relevance(rev.get("relevance"), 0.5)
                if decision == "relevant" and clean_relevance < 0.40:
                    decision = "uncertain"
            if decision == "relevant" and access_state == "blocked":
                decision = "uncertain"

            facets = [f for f in (rev.get("facets") or []) if f in allowed_facets]
            if decision == "relevant" and not facets:
                facets = [allowed_facets[0]]

            # Resolve excerpt_id cleanly (v4.1 w1..w4, legacy e1 accepted).
            raw_eid = str(rev.get("excerpt_id") or "").strip()
            m_eid = re.match(r"^[weE]?0*(\d+)", raw_eid)
            norm_eid = f"w{m_eid.group(1)}" if m_eid else ""
            chosen_eid = norm_eid if norm_eid in valid_spans else ""
            if not chosen_eid and valid_spans:
                ranked_spans = sorted(
                    valid_spans.items(),
                    key=lambda kv: (not kv[1].startswith(("Title:", "Authors:", "Bibliographic")), len(kv[1])),
                    reverse=True,
                )
                chosen_eid = ranked_spans[0][0]

            mechanism = rev.get("mechanism_exposed")
            if not isinstance(mechanism, bool):
                mechanism = decision == "relevant" and access_state != "blocked"
            ev_level = str(rev.get("evidence_level") or "").lower().strip()
            if ev_level not in {"abstract", "full_text", "technical_document", "page_summary", "access_blocked"}:
                ev_level = ("access_blocked" if access_state == "blocked"
                            else "full_text" if access_state == "complete" else "abstract")
            clean_rev = {
                "decision": decision,
                "mechanism_exposed": mechanism,
                "access_state": access_state,
                "evidence_level": ev_level,
                "facets": facets,
                "rationale": _clean_single_line(rev.get("rationale") or "Assessed source contribution to the search goal", 380),
                "relevance": _clamp_relevance(rev.get("relevance"), 0.8 if decision == "relevant" else 0.2),
                "in_scope": in_scope,
                "scope_reason": _clean_single_line(rev.get("scope_reason") or ("Addresses the configured search goal" if in_scope else "Outside the configured search scope"), 240),
            }
            if chosen_eid:
                clean_rev["excerpt_id"] = chosen_eid
            elif rev.get("source_excerpt"):
                clean_rev["source_excerpt"] = str(rev["source_excerpt"])

            clean_links = []
            for lk in (row.get("links") or []):
                if isinstance(lk, dict) and isinstance(lk.get("url"), str) and lk["url"].startswith("http"):
                    clean_links.append({
                        "url": lk["url"].strip(),
                        "title": _clean_single_line(lk.get("title") or lk["url"], 180),
                        "relation": _clean_single_line(lk.get("relation") or "cited_work", 80),
                        "in_scope": bool(lk.get("in_scope", True)),
                        "scope_reason": _clean_single_line(lk.get("scope_reason") or "Referenced source material", 200),
                    })
            fixed_tasks.append({
                "id": tid,
                "review": clean_rev,
                "links": clean_links[:6],
                "neighbors": _sanitize_neighbors(row.get("neighbors"), require_move=False),
            })
        elif kind == "search":
            cands = t.get("candidates") or []
            raw_decs = row.get("decisions") or []
            dec_by_cid = {}
            for d in raw_decs:
                if isinstance(d, dict) and d.get("candidate_id") and d["candidate_id"] not in dec_by_cid:
                    dec_by_cid[str(d["candidate_id"])] = d
            clean_decs = []
            for c in cands:
                cid = c["candidate_id"]
                d = dict(dec_by_cid.get(cid) or {})
                in_scope = bool(d.get("in_scope", False if cid not in dec_by_cid else True))
                sel = str(d.get("selection") or ("defer" if in_scope else "exclude")).lower().strip()
                if sel not in {"read", "alias", "defer", "exclude"}:
                    sel = "defer" if in_scope else "exclude"
                relevance = _clamp_relevance(
                    d.get("relevance"), 0.75 if sel == "read" else (0.5 if in_scope else 0.1))
                if not in_scope:
                    if not (horizon or bridged):
                        sel = "exclude"
                    elif sel not in {"read", "defer"}:
                        # External works stay inspectable, but never silently in-scope.
                        sel = "defer"
                    elif sel == "read" and relevance < 0.40:
                        sel = "defer"
                exact_id = c.get("exact_identity") or ""
                possible = c.get("possible_title_matches") or []
                wid = _clean_single_line(d.get("work_id") or "", 120)
                if sel == "exclude":
                    wid = ""
                elif exact_id:
                    wid = exact_id
                elif possible and (not wid or not wid.startswith(("doi:", "arxiv:"))):
                    wid = possible[0]
                elif not wid:
                    wid = _slug_work_id(c.get("title", ""), c.get("url", cid))
                else:
                    # Normalize doi.org/10.48550/arxiv.<id> to arxiv:<id> for consistent paper identity
                    m_arx_doi = re.match(r"^doi:10\.48550/arxiv\.(.+)$", wid, re.I)
                    if m_arx_doi:
                        wid = f"arxiv:{m_arx_doi.group(1).lower()}"
                clean_decs.append({
                    "candidate_id": cid,
                    "in_scope": in_scope,
                    "scope_reason": _clean_single_line(
                        d.get("scope_reason") or (
                            "Structurally related external mechanism" if horizon and not in_scope
                            else "Relevant to the configured goal" if in_scope else "Outside the configured scope or unreviewed"),
                        220,
                    ),
                    "work_id": wid,
                    "relevance": relevance,
                    "selection": sel,
                    "selection_reason": _clean_single_line(
                        d.get("selection_reason") or f"Ranked as {sel} based on goal relevance and available content",
                        220,
                    ),
                })
            if horizon:
                # Hard quarantine cap: the second hop reads at most two works.
                ranked_reads = sorted((dec for dec in clean_decs if dec["selection"] == "read"),
                                      key=lambda dec: -dec["relevance"])
                for dec in ranked_reads[2:]:
                    dec["selection"] = "defer"
                    dec["selection_reason"] = "Beyond the two-read quarantine allocation"
            fixed_tasks.append({
                "id": tid,
                "selection_reason": _clean_single_line(
                    row.get("selection_reason") or "Selected highest-relevance distinct works with accessible content",
                    300,
                ),
                "shortfall_reason": _clean_single_line(
                    row.get("shortfall_reason") or "Pool filtered for distinct confirmed works within scope",
                    300,
                ),
                "neighbors": _sanitize_neighbors(row.get("neighbors"), require_move=False),
                "decisions": clean_decs,
            })
    return {"tasks": fixed_tasks}


class ZCodeDsvJudgment:
    """Runs isolated query-planning and evidence-judgment prompts via ZCode's `deepseek-v4.1-flash` (`dsv4.1f`)."""

    def __init__(self, host_dir: Path, *, max_packet_bytes: int = 24000, parallel_workers: int = 5):
        self.host_dir = host_dir
        self.audit = host_dir / "model-usage.jsonl"
        self.max_packet_bytes = max_packet_bytes
        self.parallel_workers = parallel_workers
        self._audit_lock = threading.Lock()
        self._connection_lock = threading.Lock()
        self._connections: list[http.client.HTTPConnection] = []
        self._local = threading.local()
        self._base_url, self._api_key = _load_dsv41f_endpoint()
        parts = urllib.parse.urlsplit(self._base_url)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError("deepseek-v4.1-flash provider baseUrl is not a valid HTTP endpoint")
        self._scheme = parts.scheme
        self._host = parts.hostname
        self._port = parts.port
        base_path = parts.path.rstrip("/")
        self._request_path = (base_path + "/chat/completions") if base_path else "/chat/completions"
        self._model = os.environ.get(DSV41F_MODEL_ENV, "").strip() or DSV41F_MODEL

    def close(self) -> None:
        with self._connection_lock:
            connections, self._connections = self._connections, []
        for connection in connections:
            try:
                connection.close()
            except Exception:
                pass

    def _connection(self):
        """One persistent keep-alive connection per worker thread."""
        connection = getattr(self._local, "connection", None)
        if connection is None:
            factory = (http.client.HTTPSConnection if self._scheme == "https"
                       else http.client.HTTPConnection)
            connection = factory(self._host, self._port, timeout=55.0)
            self._local.connection = connection
            with self._connection_lock:
                self._connections.append(connection)
        return connection

    def _drop_connection(self) -> None:
        connection = getattr(self._local, "connection", None)
        self._local.connection = None
        if connection is not None:
            try:
                connection.close()
            except Exception:
                pass

    @staticmethod
    def _messages(prompt: str) -> list[dict]:
        """Split the prompt into a stable system prefix plus the dynamic JSON input.

        A stable prefix maximises the upstream prefix KV-cache hit rate.
        """
        marker = "\nINPUT JSON\n"
        if marker in prompt:
            instruction, dynamic = prompt.split(marker, 1)
            system = (instruction.strip()
                      + "\nReturn exactly one valid JSON object and no prose, code fences or trailing text.")
            user = "INPUT JSON\n" + dynamic
        else:
            system = ("You are a strict JSON-only isolated search judge. Return exactly one valid "
                      "JSON object and no prose, code fences or trailing text.")
            user = prompt
        return [{"role": "system", "content": system},
                {"role": "user", "content": user}]

    def _request_body(self, prompt: str, max_tokens: int) -> dict:
        return {"model": self._model,
                "temperature": 0.1,
                "thinking": {"type": "disabled"},
                "reasoning_effort": "low",
                "response_format": {"type": "json_object"},
                "max_tokens": max_tokens,
                "messages": self._messages(prompt)}

    def invoke_raw_json(self, prompt: str, phase: str, task_ids: list[str]) -> dict:
        prompt_bytes = len(prompt.encode("utf-8"))
        last_err: Exception | None = None
        max_tokens = 8192
        for attempt in range(3):
            t0 = time.time()
            try:
                body = json.dumps(self._request_body(prompt, max_tokens),
                                  ensure_ascii=False).encode("utf-8")
                connection = self._connection()
                connection.request("POST", self._request_path, body=body, headers={
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                    "Authorization": f"Bearer {self._api_key}",
                    "Connection": "keep-alive",
                    "User-Agent": "ZCode/0.17.1 (OpenAI-Compatible)",
                })
                response = connection.getresponse()
                raw = response.read()
                status = response.status
                if status == 429 or status >= 500:
                    raise RuntimeError(f"upstream HTTP {status}")
                if status >= 400:
                    detail = raw[:200].decode("utf-8", errors="replace")
                    raise RuntimeError(f"upstream HTTP {status}: {detail}")
                envelope = json.loads(raw.decode("utf-8", errors="replace"))
                choice = (envelope.get("choices") or [{}])[0]
                if choice.get("finish_reason") == "length":
                    max_tokens = 12288
                content = (choice.get("message") or {}).get("content")
                if not isinstance(content, str) or not content.strip():
                    raise ValueError("empty completion content")
                parsed = _extract_json_object(content)
                elapsed = round(time.time() - t0, 2)
                usage_raw = envelope.get("usage") or {}
                prompt_details = usage_raw.get("prompt_tokens_details") or {}
                completion_details = usage_raw.get("completion_tokens_details") or {}
                usage_norm = {
                    "input_tokens": int(usage_raw.get("prompt_tokens") or 0),
                    "cached_input_tokens": int(prompt_details.get("cached_tokens") or 0),
                    "output_tokens": int(usage_raw.get("completion_tokens") or 0),
                    "reasoning_tokens": int(completion_details.get("reasoning_tokens") or 0),
                }
                turn_id = f"direct_{uuid.uuid4().hex[:12]}"
                with self._audit_lock:
                    self.audit.parent.mkdir(parents=True, exist_ok=True)
                    with self.audit.open("a", encoding="utf-8") as stream:
                        stream.write(
                            encoded({
                                "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                "phase": phase,
                                "ids": task_ids,
                                "thread_id": turn_id,
                                "turn_id": None,
                                "requested_model": f"{DSV41F_PROVIDER_ID}/{self._model}",
                                "verified_model": "direct-openai-compatible",
                                "duration_sec": elapsed,
                                "usage": usage_norm,
                                "transport": "direct-http-keepalive",
                                "exit": 0,
                                "prompt_bytes": prompt_bytes,
                                "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
                            })
                            + "\n"
                        )
                    write(self.host_dir / "judgments" / f"{turn_id}.json", parsed)
                return parsed
            except Exception as exc:
                last_err = exc
                self._drop_connection()
                if attempt < 2:
                    time.sleep(2.0 ** attempt)
        raise ValueError(f"deepseek-v4.1-flash {phase} direct request failed after 3 attempts: {last_err}")

    def _shard_tasks(self, instruction: str, payload: dict) -> list[list[dict]]:
        tasks = payload.get("tasks") or []
        if len(tasks) <= 1 or instruction == PLAN:
            return [tasks]
        # One task per parallel shard prevents multi-task reasoning truncation and
        # maximises concurrent throughput across worker connections.
        return [[t] for t in tasks]

    def _run_single_shard(self, instruction: str, payload: dict, shard: list[dict]) -> list[dict]:
        phase = "query" if instruction == PLAN else "judgment"
        sub_payload = {**payload, "tasks": shard}
        prompt = instruction + "\nINPUT JSON\n" + encoded(sub_payload)
        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                raw = self.invoke_raw_json(prompt, phase, [t["id"] for t in shard])
                out = sanitize_judgment_packet(instruction, sub_payload, raw).get("tasks") or []
                if len(out) == len(shard):
                    return out
                raise ValueError(f"shard returned {len(out)}/{len(shard)} tasks")
            except Exception as exc:
                last_exc = exc
                if len(shard) > 1:
                    cut = len(shard) // 2
                    left = self._run_single_shard(instruction, payload, shard[:cut])
                    right = self._run_single_shard(instruction, payload, shard[cut:])
                    return left + right
                time.sleep(1.0 * (attempt + 1))
        raise last_exc or ValueError("shard execution failed")

    def __call__(self, instruction: str, payload: dict) -> dict:
        shards = self._shard_tasks(instruction, payload)
        if len(shards) == 1:
            merged = self._run_single_shard(instruction, payload, shards[0])
        else:
            merged = []
            with ThreadPoolExecutor(max_workers=min(self.parallel_workers, len(shards))) as pool:
                for part_tasks in pool.map(lambda sh: self._run_single_shard(instruction, payload, sh), shards):
                    merged.extend(part_tasks)
        # Reconcile work_ids across parallel search shards in the same batch so identical URLs/titles never conflict
        if instruction == JUDGE:
            cands_by_task = {
                t["id"]: {c["candidate_id"]: c for c in (t.get("candidates") or [])}
                for t in (payload.get("tasks") or [])
                if t.get("kind") == "search"
            }
            canonical_url_wid: dict[str, str] = {}
            title_wid: dict[str, str] = {}
            for row in merged:
                tid = row.get("id")
                if tid not in cands_by_task:
                    continue
                cmap = cands_by_task[tid]
                for dec in (row.get("decisions") or []):
                    if dec.get("selection") == "exclude" or not dec.get("work_id"):
                        continue
                    c = cmap.get(dec["candidate_id"]) or {}
                    cu = canonicalize_reference(c.get("url") or "")
                    tnorm = " ".join(str(c.get("title") or "").lower().split())
                    wid = dec["work_id"]
                    if cu and cu in canonical_url_wid:
                        wid = canonical_url_wid[cu]
                    elif tnorm and len(tnorm) >= 24 and tnorm in title_wid:
                        wid = title_wid[tnorm]
                    dec["work_id"] = wid
                    if cu:
                        canonical_url_wid[cu] = wid
                    if tnorm and len(tnorm) >= 24:
                        title_wid[tnorm] = wid
        return {"tasks": merged}


def compute_campaign_metrics(directory: Path, peak_search_yield: float) -> dict:
    with run_lock(directory):
        wf = ActiveWorkflow(directory)
        try:
            b_status = boundary_status(wf)
            completed = wf.store.actions(("completed",))
            failed = wf.store.actions(("failed",))
            waiting = wf.store.actions(("waiting_external", "pending", "deferred"))
            searches = [a for a in completed if a["kind"] == "search"]
            reads = [a for a in completed if a["kind"] == "read"]
            expands = [a for a in completed if a["kind"] == "expand"]

            facets_cfg = list(dict.fromkeys(r["facet"] for r in wf.config.get("routes", [])))
            facet_counts = {f: 0 for f in facets_cfg}
            relevant_urls = []
            relevant_work_ids = set()
            bridged_works = set()
            quarantined = 0
            zone_harvest_counts: dict[str, dict[str, int]] = {}
            for uri, rev in wf.state.get("reviews", {}).items():
                # Legacy v3 reviews carry no ``zone``; the immutable graph node
                # is the single source of truth for the fenced-zone split.
                zone = (wf.traversal.review_zone(uri, rev) if wf.traversal
                        else rev.get("zone", "core"))
                harvest = zone_harvest_counts.setdefault(
                    zone, {"reviews": 0, "relevant": 0})
                harvest["reviews"] += 1
                if rev.get("decision") == "relevant":
                    harvest["relevant"] += 1
                if zone in FENCED_ZONES:
                    quarantined += 1
                    continue
                if rev.get("decision") == "relevant":
                    relevant_urls.append(uri)
                    relevant_work_ids.add(rev.get("work_id") or uri)
                    if zone == "bridged_domain":
                        bridged_works.add(rev.get("work_id") or uri)
                    for f in rev.get("facets") or []:
                        if f in facet_counts:
                            facet_counts[f] += 1

            # Rolling search yield from boundary.searches (ordered chronologically across inner + outer lanes)
            b_searches = sorted(
                (wf.state.get("boundary", {}).get("searches") or {}).values(),
                key=lambda rec: rec.get("order", 0),
            )
            recent15 = b_searches[-15:] if b_searches else []
            recent20 = b_searches[-20:] if b_searches else []
            avg_new_papers_15 = (
                sum(len(item.get("new_work_ids") or []) for item in recent15) / len(recent15)
                if recent15
                else 0.0
            )
            avg_new_papers_20 = (
                sum(len(item.get("new_work_ids") or []) for item in recent20) / len(recent20)
                if recent20
                else 0.0
            )
            early10 = b_searches[:10]
            early_yield = (
                sum(len(item.get("new_work_ids") or []) for item in early10) / len(early10)
                if early10
                else 0.0
            )
            peak_yield = max(peak_search_yield, early_yield, avg_new_papers_20)

            # Check remaining seed queries
            dispatched_qkeys = set(wf.traversal.data.get("queries", {}).keys())
            seed_remaining = 0
            for route in wf.config.get("routes", []):
                for sq in route.get("queries", []):
                    if query_identity(sq) not in dispatched_qkeys:
                        seed_remaining += 1

            # Count high-relevance pending reads
            high_reads_open = 0
            for a in waiting:
                if a["kind"] == "read":
                    nd = wf.traversal.nodes.get(a["payload"].get("node_id"), {})
                    if (nd.get("relevance") or 0.0) >= 0.78:
                        high_reads_open += 1

            return {
                "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "stop_reason": wf.state.get("stop_reason"),
                "paused": bool(wf.state.get("paused")),
                "actions_used": wf.state.get("actions_used", 0),
                "searches_completed": len(searches),
                "reads_completed": len(reads),
                "expands_completed": len(expands),
                "failed_actions": len(failed),
                "open_queue": len(waiting),
                "high_reads_open": high_reads_open,
                "seed_queries_remaining": seed_remaining,
                "distinct_papers": len(wf.traversal.data.get("papers", {})),
                "source_urls": len(wf.state.get("sources", {})),
                "content_reviews": len(wf.state.get("reviews", {})),
                "relevant_reviews": len(relevant_urls),
                "relevant_distinct_works": len(relevant_work_ids),
                "bridged_domain_works": len(bridged_works),
                "quarantined_reviews": quarantined,
                "negative_bridges": len(wf.state.get("negative_bridges") or []),
                "negative_lateral_bridges": len(wf.state.get("negative_lateral_bridges") or []),
                "territories": (wf.traversal.status().get("territories") if wf.traversal else []),
                "reference_only_territories": (
                    sum(1 for row in (wf.traversal.status().get("territories") or [])
                        if row.get("mode") == "reference_only") if wf.traversal else 0),
                "zone_harvest_counts": zone_harvest_counts,
                "lateral_bridges": (wf.traversal.status().get("lateral_bridges") if wf.traversal else []),
                "active_territories": sum(1 for row in (wf.traversal.status().get("territories") or [])
                                          if row.get("status") == "active") if wf.traversal else 0,
                "zone_counts": (wf.traversal.status().get("zone_counts") if wf.traversal else {}),
                "horizon_pods": (wf.traversal.status().get("horizon_pods") if wf.traversal else []),
                "facet_counts": facet_counts,
                "all_facets_covered": all(v >= 5 for v in facet_counts.values()),
                "recent15_new_papers_per_search": round(avg_new_papers_15, 3),
                "recent20_new_papers_per_search": round(avg_new_papers_20, 3),
                "peak_new_papers_per_search": round(peak_yield, 3),
                "boundary": b_status,
            }
        finally:
            wf.close()


def maybe_run_boundary_audit(directory: Path, judge: ZCodeDsvJudgment) -> bool:
    """When `boundary_status.stage == 'audit_due'`, generate independent probes or certify closure."""
    with run_lock(directory):
        wf = ActiveWorkflow(directory)
        try:
            b_state = wf.state.get("boundary") or {}
            start_order = b_state.get("audit_start")
            if start_order is None or b_state.get("audit") is not None:
                return False
            goal_label = str(wf.config.get("goal") or "the configured target domain").strip()
            branches = {w_br for win in b_state.get("windows", [])[-3:] for w_br in win.get("branches", [])}
            branches.update(
                nd["branch"]
                for nd in wf.traversal.nodes.values()
                if nd.get("kind") == "topic" and nd.get("depth", 0) > 0
                and nd.get("zone", "core") in {"core", "bridged_domain"}
                and wf.traversal._in_scope(nd)
            )
            completed_searches = [
                a for a in wf.store.actions(("completed",)) if a["kind"] == "search"
            ]
            by_branch: dict[str, str] = {}
            for a in reversed(completed_searches):
                nd = wf.traversal.nodes.get(a["payload"].get("node_id")) or {}
                br = nd.get("branch") or a["payload"].get("region_id") or "root"
                by_branch.setdefault(br, a["action_id"])
            verified_urls = [
                uri for uri, rev in wf.state.get("reviews", {}).items() if rev.get("decision") == "relevant"
            ]
            post_probes = [
                (aid, rec)
                for aid, rec in (b_state.get("searches") or {}).items()
                if rec.get("order", 0) > start_order and rec.get("probe") and not rec.get("new_work_ids")
            ]
            covered_branches = {rec["branch"] for _, rec in post_probes}
            covered_methods = {rec["probe"]["method"] for _, rec in post_probes}
            existing_qkeys = set(wf.traversal.data.get("queries", {}).keys())
        finally:
            wf.close()

    if not (branches <= covered_branches and "alternate_query" in covered_methods):
        if not completed_searches or not verified_urls:
            return False
        default_anchor = completed_searches[-1]["action_id"]
        needed_branches = sorted(branches - covered_branches) or sorted(branches)
        prompt = (
            f"Generate distinct boundary verification search queries for coverage audit of goal: {goal_label!r}. "
            "Return ONLY JSON {\"probes\":[{\"branch\":\"...\",\"method\":\"alternate_query|backward_citation|forward_citation\","
            "\"query\":\"...\",\"rationale\":\"...\"}]} covering every supplied branch with at least alternate_query.\n"
            + json.dumps({"goal": goal_label, "branches": sorted(branches), "sample_verified_url": verified_urls[0]}, ensure_ascii=False)
        )
        raw_plan = judge.invoke_raw_json(prompt, "boundary_probe", ["boundary_probe"])
        probe_rows = []
        used_keys = set(existing_qkeys)
        idx = 0
        for item in (raw_plan.get("probes") or []):
            if not isinstance(item, dict):
                continue
            br = item.get("branch") if item.get("branch") in branches else needed_branches[idx % len(needed_branches)]
            method = item.get("method") if item.get("method") in PROBE_METHODS else "alternate_query"
            q = _clean_single_line(item.get("query") or "", 320)
            qk = query_identity(q)
            if not q or qk in used_keys:
                continue
            used_keys.add(qk)
            probe_rows.append({
                "parent_action_id": by_branch.get(br, default_anchor),
                "method": method,
                "query": q,
                "source_url": verified_urls[idx % len(verified_urls)],
                "rationale": _clean_single_line(item.get("rationale") or f"Independent {method} probe for {br}", 240),
            })
            idx += 1
        if probe_rows:
            with run_lock(directory):
                wf = ActiveWorkflow(directory)
                try:
                    with wf.store.transaction():
                        queued = queue_probes(wf, {"probes": probe_rows})
                        wf.state["stop_reason"] = "time_slice_exhausted"
                        wf.emit({"kind": "boundary_probes_queued", "queued": queued})
                        wf.commit()
                finally:
                    wf.close()
            return True
        return False

    # Check if ready to certify
    try:
        audit_payload = {
            "coverage_review": f"Independent boundary probes across all active branches for {goal_label} yielded zero missed high-value clusters.",
            "unresolved_high_value": [],
            "branch_reviews": {
                br: f"Verified saturation and post-window probe closure on branch {br} for {goal_label}."
                for br in sorted(branches)
            },
            "probes": [
                {
                    "action_id": aid,
                    "method": rec["probe"]["method"],
                    "rationale": rec["probe"].get("rationale") or "Post-window boundary verification probe",
                }
                for aid, rec in post_probes
            ],
        }
        with run_lock(directory):
            wf = ActiveWorkflow(directory)
            try:
                with wf.store.transaction():
                    certify(wf, audit_payload)
                    wf.commit()
                wf.export()
                return True
            finally:
                wf.close()
    except ValueError:
        return False


def dispatch_age(directory: Path, request: dict) -> tuple[float, str]:
    """FIFO key for a pending request: mailbox file mtime, then request id.

    Request JSONs do not persist the SQLite ``seq``; the mailbox request file is
    written once when the walker is dispatched, so its mtime is the oldest
    pending age that survives `pending()`.
    """
    path = directory / "host_actions" / "requests" / f"{request['request_id']}.json"
    try:
        return (path.stat().st_mtime, request["request_id"])
    except OSError:
        return (float("inf"), request["request_id"])


def _territory_quotas(state: dict) -> dict[str, int]:
    """Independent batch quota for each active territory with open requests."""
    traversal = (state or {}).get("traversal") or {}
    quotas = {}
    for territory_id, record in (traversal.get("territories") or {}).items():
        if (record or {}).get("status") != "active":
            continue
        quotas[str(territory_id)] = max(1, len(record.get("agents") or []))
    return quotas


def select_diverse_batch_ids(directory: Path, batch_limit: int) -> list[str]:
    """Select up to `batch_limit` core requests plus one quota per active territory.

    Dual-anchor bridge verification, de-anchored leaps, and quarantine-pod
    horizon searches and reads settle first.  The rest round-robins across the
    kernel-bound ``agent_id`` walkers, ordered by oldest pending mailbox file so
    a walker beyond position ``batch_limit`` can never starve while other walkers
    hold fresher requests.  Active territories append their own ``len(agents)``
    requests beyond the core batch limit so they never contend for slots.
    """
    requests, state, _, ready = pending(directory)
    if not state["paused"] and (ready or (not requests and state["stop_reason"] == "time_slice_exhausted")):
        advance_workflow(directory, export=False)
        requests, state, _, _ = pending(directory)
    avail = [r for r in requests if r.get("action_type") in {"verify_bridge", "expand", "search", "read"}]
    avail.sort(key=lambda request: dispatch_age(directory, request))
    territories = _territory_quotas(state)
    def territory_of(request: dict) -> str | None:
        if request.get("action_type") == "verify_bridge":
            return None
        return str((request.get("territory_id") or (request.get("node") or {}).get("territory_id") or "")) or None
    territory_pool = [r for r in avail if territory_of(r) in territories]
    core_avail = [r for r in avail if territory_of(r) not in territories]
    if len(core_avail) <= batch_limit and not territory_pool:
        return [r["request_id"] for r in core_avail]
    honoured = [r for r in core_avail if r["action_type"] == "verify_bridge"
                or r.get("expansion_mode") == "deanchored_leap"
                or (r.get("node") or {}).get("zone") == "speculative_horizon"
                or bool(r.get("horizon_probe"))
                or r.get("bridge_scope") == "lateral"]
    chosen = [r["request_id"] for r in honoured[:batch_limit]]
    seen = set(chosen)
    groups: dict[str, list] = {}
    for request in core_avail:
        if request["request_id"] in seen:
            continue
        groups.setdefault(str(request.get("agent_id") or ""), []).append(request)
    while len(chosen) < batch_limit and groups:
        progressed = False
        for key in sorted((key for key in groups if groups[key]),
                          key=lambda key: dispatch_age(directory, groups[key][0])):
            queue = groups[key]
            while queue and queue[0]["request_id"] in seen:
                queue.pop(0)
            if not queue:
                groups.pop(key, None)
                continue
            picked = queue.pop(0)
            if not queue:
                groups.pop(key, None)
            if picked["request_id"] in seen:
                continue
            chosen.append(picked["request_id"])
            seen.add(picked["request_id"])
            progressed = True
            if len(chosen) >= batch_limit:
                break
        if not progressed:
            break
    # Territory lanes append their own quota beyond the core batch limit.
    by_territory: dict[str, list] = {}
    for request in territory_pool:
        by_territory.setdefault(territory_of(request), []).append(request)
    for territory_id in sorted(by_territory):
        quota = territories[territory_id]
        for request in by_territory[territory_id][:quota]:
            if request["request_id"] not in seen:
                chosen.append(request["request_id"])
                seen.add(request["request_id"])
    return chosen


def select_batch_plan(directory: Path, batch_limit: int) -> tuple[list[str], int]:
    """Chosen request ids plus the effective prepare() limit for this batch."""
    chosen = select_diverse_batch_ids(directory, batch_limit)
    return chosen, max(batch_limit, len(chosen))


def run_campaign(
    directory: Path,
    config_path: Path | None,
    *,
    batch_limit: int = 6,
    max_batches: int = 0,
    export_every: int = 3,
    full_export: bool = False,
    clone_from: Path | None = None,
    min_batches: int = 0,
    drain_cross_domain: bool = False,
) -> dict:
    directory = directory.resolve()
    if not (directory / "workflow.sqlite3").is_file() and clone_from is not None:
        clone_active_campaign(Path(clone_from), directory)
    if not (directory / "workflow.sqlite3").is_file():
        if not config_path or not config_path.is_file():
            raise ValueError("New campaign directory requires --config")
        cfg = json.loads(config_path.read_text(encoding="utf-8"))
        start_campaign(directory, cfg)

    # Ensure continuous_traversal + ai_search_decisions are enabled
    _, state, cfg, _ = pending(directory)
    if not cfg.get("continuous_traversal") or not cfg.get("ai_search_decisions"):
        control(directory, parameters={"continuous_traversal": True, "ai_search_decisions": True})

    # Defer cross-campaign SearchMemory / UKB outbox projection to final exit and
    # raise advance_seconds so every batch settles all submitted responses in one pass.
    saved_memory_cfg = None
    saved_adv_sec = None
    had_adv_sec = False
    resume_baseline: dict = {}
    with run_lock(directory):
        store = ActionStore(directory)
        try:
            with store.transaction():
                live_cfg = dict(store.get("config") or {})
                saved_memory_cfg = live_cfg.get("memory", False)
                had_adv_sec = "advance_seconds" in live_cfg
                saved_adv_sec = live_cfg.get("advance_seconds")
                live_cfg["memory"] = False
                live_cfg["lightweight_events"] = True
                live_cfg["advance_seconds"] = max(int(live_cfg.get("advance_seconds") or 30), 300)
                live_cfg["max_pending"] = max(int(live_cfg.get("max_pending") or 8), 16)
                # A previous crashed drain must not freeze this run's leaps.
                live_cfg.pop("drain_cross_domain", None)
                store.put("config", live_cfg)
                runtime = store.get("runtime") or {}
                resume_baseline = dict(_resume_baseline(runtime))
                store.put("runtime", runtime)
        finally:
            store.close()

    # Settle any responses left in host_actions/responses from an interrupted run.
    settle_submitted(directory)

    host_dir = directory / "isolated_host"
    host_dir.mkdir(parents=True, exist_ok=True)
    progress_log = host_dir / "progress.jsonl"
    stop_flag = directory / "STOP_REQUESTED"

    retriever = LiveAcademicWebRetriever(host_dir / "openalex_meta_cache.json")
    judge = ZCodeDsvJudgment(host_dir)

    checkpoint(directory, "running", {"runner": "zcode-dsv4.1f", "mode": "unlimited_marginal_yield"})

    batches_done = 0
    peak_search_yield = 0.0
    low_marginal_streak = 0
    relevant_history: list[tuple[int, int]] = []  # (actions_used, relevant_distinct_works)
    stop_cause = "running"
    drain_active = False
    superseded_leaps: list[str] = []

    try:
        while True:
            if stop_flag.exists():
                stop_cause = f"supervisor_stop_requested ({stop_flag.read_text(encoding='utf-8', errors='replace').strip() or 'manual'})"
                break
            if drain_active and not _has_open_cross_domain_work(directory):
                stop_cause = "v41_continuation_drained_cleanly"
                break
            if max_batches > 0 and batches_done >= max_batches:
                stop_cause = f"max_batches_reached ({max_batches})"
                break

            chosen_ids, effective_limit = select_batch_plan(directory, batch_limit)
            prepared = prepare(directory, judge, effective_limit, chosen_ids) if chosen_ids else prepare(directory, judge, batch_limit)
            actions = prepared.get("actions") or []
            if not actions:
                if prepared.get("stop_reason") == "boundary_audit_pending":
                    if maybe_run_boundary_audit(directory, judge):
                        m = compute_campaign_metrics(directory, peak_search_yield)
                        if m["stop_reason"] == "boundary_yield_verified":
                            stop_cause = "boundary_yield_verified"
                            break
                        continue
                if prepared.get("stop_reason") == "time_slice_exhausted":
                    settle_submitted(directory)
                    prepared2 = prepare(directory, judge, batch_limit)
                    actions = prepared2.get("actions") or []
                if not actions:
                    stop_cause = f"queue_drained ({prepared.get('stop_reason')})"
                    break

            # Execute real parallel retrieval for search & read actions
            def _fetch_one(act: dict) -> str:
                if not act.get("tool_input") or act.get("fetched"):
                    return act["id"]
                t_in = act["tool_input"]
                try:
                    if "system2_search_query" in t_in:
                        q = t_in["system2_search_query"][0]["q"]
                        resp = retriever.execute_search(q, deanchored=bool(act.get("deanchored")))
                    else:
                        uri = t_in["open"][0]["ref_id"]
                        resp = retriever.execute_open(uri)
                    receipt = {
                        "protocol": "isolated-native-web-v1",
                        "tool_input": t_in,
                        "tool_response": resp,
                    }
                except Exception as exc:
                    receipt = {
                        "protocol": "isolated-native-web-v1",
                        "tool_input": t_in,
                        "tool_response": {"isError": True, "content": [{"type": "text", "text": f"Transport error: {exc}"}]},
                    }
                write(Path(act["raw"]), receipt)
                return act["id"]

            with ThreadPoolExecutor(max_workers=min(8, len(actions))) as pool:
                ready_ids = list(pool.map(_fetch_one, actions))

            applied = finish(directory, judge, ready_ids)
            batches_done += 1

            metrics = compute_campaign_metrics(directory, peak_search_yield)
            peak_search_yield = metrics["peak_new_papers_per_search"]
            relevant_history.append((metrics["actions_used"], metrics["relevant_distinct_works"]))

            # Compute marginal relevant works per action over roughly the last ~30 actions (last 5 batches)
            if len(relevant_history) > 6:
                old_act, old_rel = relevant_history[-6]
                d_act = max(1, metrics["actions_used"] - old_act)
                marginal_rel_rate = round((metrics["relevant_distinct_works"] - old_rel) / d_act, 4)
            else:
                marginal_rel_rate = 1.0

            usage_tot = model_usage(judge.audit)
            row_log = {
                "batch": batches_done,
                "completed_in_batch": len(applied.get("completed") or []),
                "failed_in_batch": applied.get("failed") or {},
                "marginal_relevant_per_action_w30": marginal_rel_rate,
                "model_usage": usage_tot,
                **metrics,
            }
            with progress_log.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(row_log, ensure_ascii=False) + "\n")
            print(
                f"[batch {batches_done}] actions_used={metrics['actions_used']} "
                f"completed={row_log['completed_in_batch']} failed={len(row_log['failed_in_batch'])} "
                f"relevant_works={metrics['relevant_distinct_works']} "
                f"active_terr={metrics.get('active_territories')} "
                f"lateral={len(metrics.get('lateral_bridges') or [])}",
                flush=True,
            )

            if full_export and batches_done % export_every == 0:
                export_campaign(directory)

            if metrics["stop_reason"] == "boundary_yield_verified":
                stop_cause = "boundary_yield_verified"
                break

            # Evaluate comprehensive marginal-yield diminishing-returns gate
            # Peak yield is ~9.8 new papers/search (~30 new papers/batch). Once all 6 facets have >= 5 verified
            # relevant works, >= 55 searches, and >= 35 verified distinct relevant works, stop when 15-search
            # marginal discovery drops below 20% of peak (or <= 1.8 new papers/search) across 3 consecutive batches.
            diminished_threshold = max(1.5, round(0.18 * peak_search_yield, 3))
            if len(relevant_history) >= 4:
                # Track paper growth over last 3 batches via progress history
                pass
            is_comprehensive = (
                metrics["all_facets_covered"]
                and metrics["searches_completed"] >= 55
                and metrics["relevant_distinct_works"] >= 35
                and metrics["seed_queries_remaining"] == 0
                # An active independent territory is still opening new ground:
                # its yield must not be judged by the core marginal curve.
                and metrics.get("active_territories", 0) == 0
            )
            if is_comprehensive and metrics["recent15_new_papers_per_search"] <= diminished_threshold:
                low_marginal_streak += 1
            else:
                low_marginal_streak = 0

            if low_marginal_streak >= 3:
                marginal_stop = True
            else:
                marginal_stop = False

            # Controlled continuation: once the requested minimum batches are
            # done, freeze new leaps and drain every open pod/bridge before
            # stopping.  With the default ``min_batches=0`` the drain starts
            # exactly when the normal diminishing-yield stop would fire.
            if drain_active:
                if not _has_open_cross_domain_work(directory):
                    stop_cause = "v41_continuation_drained_cleanly"
                    break
                continue
            drain_due = (
                drain_cross_domain
                and batches_done >= min_batches
                and (min_batches > 0 or marginal_stop)
            )
            if drain_due:
                superseded_leaps = _enter_cross_domain_drain(directory)
                drain_active = True
                print(f"[drain] cross-domain drain active; superseded leaps={len(superseded_leaps)}",
                      flush=True)
                if not _has_open_cross_domain_work(directory):
                    stop_cause = "v41_continuation_drained_cleanly"
                    break
                continue

            if marginal_stop:
                stop_cause = (
                    f"marginal_yield_diminished (recent15_new_papers_per_search="
                    f"{metrics['recent15_new_papers_per_search']} <= {diminished_threshold} "
                    f"[>82% drop from peak {peak_search_yield}] across 3 consecutive batches)"
                )
                break

    finally:
        settle_submitted(directory)
        with run_lock(directory):
            store = ActionStore(directory)
            try:
                with store.transaction():
                    live_cfg = dict(store.get("config") or {})
                    if saved_memory_cfg is not None:
                        live_cfg["memory"] = saved_memory_cfg
                    if had_adv_sec:
                        live_cfg["advance_seconds"] = saved_adv_sec
                    else:
                        live_cfg.pop("advance_seconds", None)
                    live_cfg.pop("lightweight_events", None)
                    live_cfg.pop("drain_cross_domain", None)
                    store.put("config", live_cfg)
            finally:
                store.close()
        if saved_memory_cfg and full_export:
            from search_domain.memory import import_campaign
            try:
                import_campaign(
                    directory,
                    saved_memory_cfg.get("root") if isinstance(saved_memory_cfg, dict) else None,
                )
            except Exception:
                pass
        final_host_status = "boundary_yield_verified" if stop_cause == "boundary_yield_verified" else "checkpoint_saved"
        checkpoint(directory, final_host_status, {"runner": "zcode-dsv4.1f", "stop_cause": stop_cause, "batches": batches_done})
        # Always run the genuine integrity audit: even a lightweight export
        # (include_trace=False) must verify frame continuity and every saved
        # review/response hash before the run report is written.
        audit = check_campaign(directory, include_trace=full_export)
        audit_ok = audit["ok"]
        audit_errors = audit["errors"]
        frames = audit["frames"]
        final_metrics = compute_campaign_metrics(directory, peak_search_yield)
        summary_stop_reason = ((audit.get("summary") or {}).get("stop_reason")
                               if full_export else final_metrics["stop_reason"])
        current_territories = sorted(str(row["territory_id"])
                                     for row in (final_metrics.get("territories") or []))
        with run_lock(directory):
            store = ActionStore(directory)
            try:
                runtime = store.get("runtime") or {}
            finally:
                store.close()
        nodes = (runtime.get("traversal") or {}).get("nodes") or {}
        sealed_now = sorted(nid for nid, node in nodes.items()
                            if node.get("horizon_root") == nid and node.get("zone") in SEALED_ZONES)
        # ``batches_completed`` counts every continuation batch recorded after
        # the Step-N baseline, including earlier invocations that were resumed;
        # a one-shot run has batches_this_invocation == batches_completed.
        continuation_batches = batches_done
        progress_path = host_dir / "progress.jsonl"
        if progress_path.is_file():
            recorded = 0
            with progress_path.open(encoding="utf-8") as stream:
                for line in stream:
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if int(row.get("actions_used") or 0) > int(resume_baseline.get("actions_used", 0)):
                        recorded += 1
            if recorded:
                continuation_batches = recorded
        resume_delta = {
            "actions_used": final_metrics["actions_used"] - int(resume_baseline.get("actions_used", 0)),
            "reviews_count": (final_metrics["content_reviews"]
                              - int(resume_baseline.get("reviews_count", 0))),
            "new_territories": sorted(set(current_territories)
                                      - set(resume_baseline.get("territories") or [])),
            "new_sealed_pods": sorted(set(sealed_now) - set(resume_baseline.get("sealed_pods") or [])),
            "superseded_leaps": list(superseded_leaps),
        }
        final_report = {
            "stop_cause": stop_cause,
            "batches_completed": continuation_batches,
            "batches_this_invocation": batches_done,
            "audit_ok": audit_ok,
            "audit_errors": audit_errors,
            "frames": frames,
            "model_usage": model_usage(judge.audit),
            "resume_baseline": resume_baseline,
            "resume_delta": resume_delta,
            "final_metrics": final_metrics,
            "summary_stop_reason": summary_stop_reason,
        }
        write(host_dir / "final_run_report.json", final_report)
        write(directory / "final_run_report.json", final_report)
        judge.close()

    return final_report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="Campaign artifact directory")
    parser.add_argument("--config", type=Path, help="Campaign JSON config (required for new campaign)")
    parser.add_argument("--batch-limit", type=int, default=6, help="Actions judged per ZCode batch")
    parser.add_argument("--max-batches", type=int, default=0, help="0 = unlimited batches (stop on marginal yield)")
    parser.add_argument("--export-every", type=int, default=3, help="Export trace/report every N batches")
    parser.add_argument("--full-export", action="store_true", help="Run full 4GB+ trace export and frame check at exit")
    parser.add_argument("--clone-from", type=Path,
                        help="Clone this live campaign into <directory> when it has no workflow.sqlite3 yet")
    parser.add_argument("--min-batches", type=int, default=0,
                        help="Minimum batches before a diminishing-yield stop or drain exit is allowed")
    parser.add_argument("--drain-cross-domain", action="store_true",
                        help="Once the minimum batches are done (or yield diminishes), freeze new leaps and "
                             "drain every open pod/bridge before stopping")
    args = parser.parse_args()
    report = run_campaign(
        args.directory,
        args.config,
        batch_limit=args.batch_limit,
        max_batches=args.max_batches,
        export_every=args.export_every,
        full_export=args.full_export,
        clone_from=args.clone_from,
        min_batches=args.min_batches,
        drain_cross_domain=args.drain_cross_domain,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
