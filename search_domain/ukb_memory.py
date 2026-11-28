"""Deliver search-memory snapshots through the pinned UKB public write API."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from .actions import run_lock
from ._vendor.ukb.ukb.api import UKB
from ._vendor.ukb.ukb.core.errors import UKBError


DOMAIN_PACK = Path(__file__).with_name("data") / "search_memory"


def sync_ukb(memory, limit=100):
    if type(limit) is not int or limit < 1:
        raise ValueError("UKB sync limit must be positive")
    delivered = 0
    try:
        with run_lock(memory.root / "ukb_sync"):
            root = memory.root / "ukb"
            if (root / "ukb.sqlite").is_file():
                kb = UKB(str(root))
            else:
                kb = UKB.init(str(root))
            try:
                specs = [json.loads(path.read_text(encoding="utf-8")) for path in sorted((DOMAIN_PACK / "types").glob("*.json"))]
                current = {row["type_id"]: json.loads(row["schema_json"]) for row in kb.conn.execute(
                    "SELECT t.type_id,v.schema_json FROM reg_type t JOIN reg_type_version v "
                    "ON v.type_id=t.type_id AND v.version=t.current_version")}
                if any(current.get(spec["type_id"]) != spec["spec"] for spec in specs):
                    kb.load_pack(str(DOMAIN_PACK), "swarm-memory-bootstrap")
                rows = list(memory.conn.execute("SELECT * FROM ukb_outbox WHERE entry_id IS NULL ORDER BY rowid LIMIT ?", (limit,)))
                for row in rows:
                    origin = f"search-memory:{row['id']}"
                    try:
                        # A previous process may have committed propose before
                        # acknowledging this outbox row in the second database.
                        prior = kb.conn.execute("SELECT t.entry_id,t.task_id FROM intake i JOIN review_task t "
                            "ON t.intake_id=i.intake_id WHERE i.submitter='swarm-memory' "
                            "AND json_extract(i.context_json,'$.ref')=? ORDER BY i.received_at LIMIT 1", (origin,)).fetchone()
                        if prior:
                            entry_id, task_id = prior["entry_id"], prior["task_id"]
                        else:
                            fields = json.loads(row["fields"])
                            submitted = kb.propose({"mode": "new", "type_id": row["type_id"], "title": row["title"],
                                "fields": fields, "tags": [{"facet": "topic", "tag": "search_memory"}],
                                "sources": [{"source_type": "search_record", "title": row["title"],
                                    "locator": origin, "role": "derived_from", "independence_key": fields["record_id"]}],
                                "origin": {"kind": "run", "ref": origin,
                                    "summary_of_evidence": "Search execution snapshot or evidence-linked candidate lesson. Approval status is candidate."}},
                                "api", "swarm-memory")
                            entry_id, task_id = submitted["entry_id"], submitted["task_id"]
                        memory.conn.execute("UPDATE ukb_outbox SET entry_id=?,task_id=?,error=NULL WHERE id=?",
                                            (entry_id, task_id, row["id"]))
                        delivered += 1
                    except (UKBError, ValueError) as exc:
                        memory.conn.execute("UPDATE ukb_outbox SET error=? WHERE id=?", (str(exc), row["id"]))
            finally:
                kb.close()
    except (ValueError, OSError, sqlite3.Error, UKBError) as exc:
        return {"delivered": delivered, "pending": memory.status()["ukb_pending"], "error": str(exc)}
    return {"delivered": delivered, "pending": memory.status()["ukb_pending"]}
