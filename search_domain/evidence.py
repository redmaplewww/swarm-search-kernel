"""Source, hit, and observation ledgers for auditable open-world search.

The search frontier may deduplicate a candidate, but evidence accounting must
preserve the distinction between a canonical source, the routes that found it,
and the observations made when it was executed.  This module is deliberately
domain-neutral; adapters provide source type, content hashes, and independent
source groups when they know them.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, Mapping, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .utils import stable_id


_TRACKING_PARAMS = {
    "fbclid", "gclid", "mc_cid", "mc_eid", "ref", "ref_", "source",
    "utm_campaign", "utm_content", "utm_medium", "utm_source", "utm_term",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def canonicalize_reference(reference: str) -> str:
    """Normalize a URL or opaque source reference for source identity."""
    value = str(reference or "").strip()
    if not value:
        raise ValueError("source reference is required")
    parsed = urlsplit(value)
    if not parsed.scheme or not parsed.netloc:
        return re.sub(r"\s+", " ", value)
    host = (parsed.hostname or "").lower().rstrip(".")
    try:
        port = parsed.port
    except ValueError:
        # Keep malformed but auditable references as opaque identities instead
        # of allowing a provider row to crash the search loop.
        return re.sub(r"\s+", " ", value)
    netloc = host
    if port and not ((parsed.scheme.lower() == "http" and port == 80) or
                     (parsed.scheme.lower() == "https" and port == 443)):
        netloc = f"{host}:{port}"
    query = urlencode(sorted(
        (key, item) for key, item in parse_qsl(parsed.query, keep_blank_values=True)
        if key.lower() not in _TRACKING_PARAMS and not key.lower().startswith("utm_")
    ))
    path = parsed.path or "/"
    if path != "/":
        path = path.rstrip("/")
    return urlunsplit((parsed.scheme.lower(), netloc, path, query, ""))


@dataclass
class CanonicalSource:
    source_id: str
    canonical_uri: str
    source_type: str = "unknown"
    title: str = ""
    host: str = ""
    document_id: Optional[str] = None
    content_hash: Optional[str] = None
    first_seen_at: str = field(default_factory=_now)
    last_seen_at: str = field(default_factory=_now)
    status: str = "discovered"
    independent_group: Optional[str] = None
    relation_type: Optional[str] = None
    parent_source_id: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class SourceHit:
    hit_id: str
    source_id: str
    provider_id: str
    region_id: str
    query_id: Optional[str] = None
    query_text: Optional[str] = None
    cursor_snapshot: Dict[str, Any] = field(default_factory=dict)
    agent_id: Optional[str] = None
    rank: Optional[int] = None
    relevance_features: Dict[str, Any] = field(default_factory=dict)
    raw_response_ref: Optional[str] = None
    discovered_at: str = field(default_factory=_now)


@dataclass
class ObservationRecord:
    observation_id: str
    source_ids: list[str]
    option_id: str
    agent_id: Optional[str]
    executor_id: str
    started_at: str
    finished_at: str
    status: str
    facts: list[str] = field(default_factory=list)
    evidence_refs: list[str] = field(default_factory=list)
    evidence_strength: float = 0.0
    independent_group: Optional[str] = None
    obligation_matches: list[str] = field(default_factory=list)
    extracted_claims: list[Dict[str, Any]] = field(default_factory=list)
    content_hash: Optional[str] = None
    error: Optional[str] = None
    notes: str = ""
    superseded_by: Optional[str] = None


class EvidenceLedger:
    """Append-friendly source, hit, and observation indexes."""

    schema_version = "1.0"

    def __init__(self) -> None:
        self.sources: Dict[str, CanonicalSource] = {}
        self.source_keys: Dict[str, str] = {}
        self.hits: Dict[str, SourceHit] = {}
        self.observations: Dict[str, ObservationRecord] = {}

    def upsert_source(
        self,
        reference: str,
        *,
        source_type: str = "unknown",
        title: str = "",
        document_id: Optional[str] = None,
        content_hash: Optional[str] = None,
        metadata: Optional[Mapping[str, Any]] = None,
        independent_group: Optional[str] = None,
        relation_type: Optional[str] = None,
        parent_source_id: Optional[str] = None,
    ) -> str:
        canonical_uri = canonicalize_reference(reference)
        source_id = self.source_keys.get(canonical_uri)
        if source_id is None:
            source_id = stable_id("source", canonical_uri)
            parsed = urlsplit(canonical_uri)
            source = CanonicalSource(
                source_id=source_id,
                canonical_uri=canonical_uri,
                source_type=str(source_type or "unknown"),
                title=str(title or ""),
                host=(parsed.hostname or "").lower(),
                document_id=document_id,
                content_hash=content_hash,
                independent_group=independent_group,
                relation_type=relation_type,
                parent_source_id=parent_source_id,
                metadata=dict(metadata or {}),
            )
            self.sources[source_id] = source
            self.source_keys[canonical_uri] = source_id
            return source_id
        source = self.sources[source_id]
        source.last_seen_at = _now()
        if title and not source.title:
            source.title = str(title)
        if source_type and source.source_type == "unknown":
            source.source_type = str(source_type)
        if document_id and not source.document_id:
            source.document_id = document_id
        if content_hash:
            source.content_hash = content_hash
        if metadata:
            source.metadata.update(dict(metadata))
        if independent_group:
            source.independent_group = independent_group
        if relation_type:
            source.relation_type = relation_type
        if parent_source_id:
            source.parent_source_id = parent_source_id
        return source_id

    def record_hit(
        self,
        *,
        reference: str,
        provider_id: str,
        region_id: str,
        query_id: Optional[str] = None,
        query_text: Optional[str] = None,
        cursor_snapshot: Optional[Mapping[str, Any]] = None,
        agent_id: Optional[str] = None,
        rank: Optional[int] = None,
        relevance_features: Optional[Mapping[str, Any]] = None,
        raw_response_ref: Optional[str] = None,
        source_type: str = "unknown",
        title: str = "",
        independent_group: Optional[str] = None,
        relation_type: Optional[str] = None,
        parent_source_id: Optional[str] = None,
    ) -> str:
        source_id = self.upsert_source(
            reference,
            source_type=source_type,
            title=title,
            independent_group=independent_group,
            relation_type=relation_type,
            parent_source_id=parent_source_id,
        )
        hit_id = stable_id(
            "hit", source_id, provider_id, region_id, query_id, query_text,
            dict(cursor_snapshot or {}), agent_id, rank, raw_response_ref,
        )
        if hit_id not in self.hits:
            self.hits[hit_id] = SourceHit(
                hit_id=hit_id,
                source_id=source_id,
                provider_id=str(provider_id),
                region_id=str(region_id),
                query_id=query_id,
                query_text=query_text,
                cursor_snapshot=dict(cursor_snapshot or {}),
                agent_id=agent_id,
                rank=rank,
                relevance_features=dict(relevance_features or {}),
                raw_response_ref=raw_response_ref,
            )
        return hit_id

    def record_observation(
        self,
        *,
        option_id: str,
        source_references: Iterable[str],
        agent_id: Optional[str],
        executor_id: str,
        status: str,
        facts: Iterable[str] = (),
        evidence_refs: Iterable[str] = (),
        evidence_strength: float = 0.0,
        independent_group: Optional[str] = None,
        obligation_matches: Iterable[str] = (),
        extracted_claims: Iterable[Mapping[str, Any]] = (),
        content_hash: Optional[str] = None,
        error: Optional[str] = None,
        notes: str = "",
        observation_id: Optional[str] = None,
    ) -> str:
        references = [str(item).strip() for item in source_references if str(item).strip()]
        source_ids = [self.upsert_source(item, content_hash=content_hash) for item in references]
        observation_id = observation_id or stable_id(
            "observation", option_id, agent_id, executor_id,
            tuple(source_ids), content_hash, status,
        )
        if observation_id not in self.observations:
            self.observations[observation_id] = ObservationRecord(
                observation_id=observation_id,
                source_ids=sorted(set(source_ids)),
                option_id=str(option_id),
                agent_id=agent_id,
                executor_id=str(executor_id),
                started_at=_now(),
                finished_at=_now(),
                status=str(status),
                facts=sorted(set(str(item) for item in facts)),
                evidence_refs=sorted(set(str(item) for item in evidence_refs if str(item).strip())),
                evidence_strength=max(0.0, min(1.0, float(evidence_strength))),
                independent_group=independent_group,
                obligation_matches=sorted(set(str(item) for item in obligation_matches)),
                extracted_claims=[dict(item) for item in extracted_claims],
                content_hash=content_hash,
                error=error,
                notes=str(notes or ""),
            )
        return observation_id

    def independent_groups(self, source_id: Optional[str] = None) -> set[str]:
        values = self.observations.values()
        groups: set[str] = set()
        for item in values:
            if item.superseded_by is not None:
                continue
            if source_id is not None and source_id not in item.source_ids:
                continue
            if item.independent_group:
                groups.add(item.independent_group)
            elif item.source_ids:
                groups.add(self._source_independence_group(item.source_ids[0]))
            else:
                groups.add("unknown")
        return groups

    def _source_independence_group(self, source_id: str, seen: Optional[set[str]] = None) -> str:
        """Resolve independence through explicit derived-source lineage.

        A reprint, mirror, or other derived source is not independent merely
        because it has a different URL or host. Adapters can point it at the
        originating source with ``parent_source_id``; the lineage then inherits
        the parent's group. Cycles and incomplete metadata remain auditable by
        falling back to the current source identity.
        """
        source = self.sources.get(source_id)
        if source is None:
            return f"source:{source_id}"
        relation = (source.relation_type or "").strip().lower()
        derived_relations = {
            "derived",
            "derived_from",
            "derived_from_existing_source",
            "mirror",
            "reprint",
            "转载",
            "syndicated",
        }
        seen = set() if seen is None else seen
        if relation in derived_relations and source.parent_source_id:
            if source.source_id not in seen and source.parent_source_id not in seen:
                return self._source_independence_group(
                    source.parent_source_id,
                    seen | {source.source_id},
                )
        return source.independent_group or f"source:{source.source_id}"

    def stats(self) -> Dict[str, int]:
        return {
            "unique_sources": len(self.sources),
            "source_hits": len(self.hits),
            "observations": len(self.observations),
            "verified_observations": sum(item.status == "verified" and item.superseded_by is None for item in self.observations.values()),
            "blocked_observations": sum(item.status == "blocked" and item.superseded_by is None for item in self.observations.values()),
        }

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "sources": {key: asdict(value) for key, value in self.sources.items()},
            "source_keys": dict(self.source_keys),
            "hits": {key: asdict(value) for key, value in self.hits.items()},
            "observations": {key: asdict(value) for key, value in self.observations.items()},
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "EvidenceLedger":
        ledger = cls()
        ledger.sources = {
            key: CanonicalSource(**item) for key, item in value.get("sources", {}).items()
        }
        ledger.source_keys = dict(value.get("source_keys", {}))
        if not ledger.source_keys:
            ledger.source_keys = {item.canonical_uri: key for key, item in ledger.sources.items()}
        ledger.hits = {key: SourceHit(**item) for key, item in value.get("hits", {}).items()}
        ledger.observations = {
            key: ObservationRecord(**item) for key, item in value.get("observations", {}).items()
        }
        return ledger

    def save(self, path: Any) -> None:
        path.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")

