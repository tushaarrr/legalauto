"""Matter memory: what the firm already knows about a returning client.

The store is the CRM itself. Every approved row already holds a one-sentence
summary per client and matter plus the client's contact details, and it is only
ever written by /approve. So memory obeys the same rule as everything else:
nothing an unapproved intake says is remembered.

Only client-level facts are recalled into a new record (email, phone). Matter-
level facts like jurisdiction can change between matters, so they are never
copied forward — the new intake must state them.
"""

from __future__ import annotations

from .conflicts import STRONG_MATCH, similarity
from .schema import ExtractedRecord
from .stats import _read_rows

RECALLABLE = ("client_email", "client_phone")


def recall(client_name: str | None) -> list[dict]:
    """Earlier approved matters for this client, newest first."""
    if not client_name:
        return []
    # ponytail: full CSV scan per intake, fine to ~10k rows; index by name if the CRM grows
    rows = [r for r in _read_rows() if r.get("status") == "approved"
            and similarity(client_name, r.get("client_name") or "") >= STRONG_MATCH]
    rows.sort(key=lambda r: r.get("approved_at") or "", reverse=True)
    return [{k: r.get(k) or None for k in
             ("intake_id", "approved_at", "client_name", "client_email", "client_phone",
              "matter_type", "jurisdiction", "summary")} for r in rows]


def apply_recall(record: ExtractedRecord, memory: list[dict]) -> tuple[list[str], list[str]]:
    """Fill missing client-level fields from memory so the reply does not ask again.

    Returns (fields filled, intake_ids they came from) for the reviewer to see.
    """
    filled, sources = [], []
    for field in RECALLABLE:
        if getattr(record, field) is not None:
            continue
        hit = next((m for m in memory if m.get(field)), None)
        if hit:
            setattr(record, field, hit[field])
            filled.append(field)
            if hit["intake_id"] not in sources:
                sources.append(hit["intake_id"])
    record.missing_fields = [f for f in record.missing_fields if f not in filled]
    return filled, sources
