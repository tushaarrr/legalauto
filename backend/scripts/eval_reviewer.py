"""How many planted extraction errors does the reviewer agent catch?

Each of the 18 hand-labeled intakes is turned into its correct (gold) record, then
one error at a time is planted in it. The reviewer sees the intake text plus the
corrupted record, exactly as it would inside the graph. A catch means it flagged
the field that was corrupted. False alarms are measured on the 18 clean records.

Some error types are planted knowing the reviewer has no rule for them (a value
dropped to null with nothing in the text that pattern-matches it). They stay in:
leaving them out would only flatter the number.

    python -m scripts.eval_reviewer      # no LLM calls, free, deterministic
"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from app.agents import review
from app.conflicts import check_conflicts
from app.schema import ExtractedRecord

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def gold(sample: dict) -> ExtractedRecord:
    return ExtractedRecord(**sample["expected"], matter_type=sample["matter_type"],
                           summary="-", matter_type_confidence="high")


def _drop_middle_char(s: str) -> str:
    parts = s.split()
    i = max(range(len(parts)), key=lambda k: len(parts[k]))
    w = parts[i]
    parts[i] = w[: len(w) // 2] + w[len(w) // 2 + 1:]
    return " ".join(parts)


def plant(r: ExtractedRecord, text: str) -> list[tuple[str, str, dict]]:
    """(error_type, field_expected_to_be_flagged, overrides) for each applicable error."""
    out = []
    if r.client_email:
        local, domain = r.client_email.split("@")
        out += [("email_typo", "client_email", {"client_email": f"{local[:-1]}@{domain}"}),
                ("email_dropped", "client_email", {"client_email": None})]
    else:
        out.append(("email_invented", "client_email", {"client_email": "client@example.com"}))
    if r.client_phone:
        last = r.client_phone.rstrip()[-1]
        out += [("phone_digit", "client_phone", {"client_phone": r.client_phone[:-1] + str((int(last) + 1) % 10)}),
                ("phone_dropped", "client_phone", {"client_phone": None})]
    else:
        out.append(("phone_invented", "client_phone", {"client_phone": "(555) 555-0100"}))
    if r.client_name:
        out += [("name_typo", "client_name", {"client_name": _drop_middle_char(r.client_name)}),
                ("name_wrong", "client_name", {"client_name": r.client_name.split()[0] + " Whitaker"}),
                ("name_dropped", "client_name", {"client_name": None}),
                ("opposing_is_client", "opposing_party", {"opposing_party": r.client_name})]
    if r.jurisdiction:
        wrong = "Nevada" if "nevada" not in text.lower() else "Oregon"
        out += [("jurisdiction_wrong", "jurisdiction", {"jurisdiction": wrong}),
                ("jurisdiction_dropped", "jurisdiction", {"jurisdiction": None})]
    return out


def main() -> None:
    samples = json.loads((BACKEND_ROOT / "samples" / "intakes.json").read_text())
    by_type: dict[str, list[bool]] = defaultdict(list)
    clean_alarms, misses = [], []

    for s in samples:
        g = gold(s)
        flags = review(s["text"], g, check_conflicts(g.client_name, g.opposing_party))
        if flags:
            clean_alarms.append({"id": s["id"], "flags": flags})
        for kind, field, overrides in plant(g, s["text"]):
            bad = g.model_copy(update=overrides)
            flags = review(s["text"], bad, check_conflicts(bad.client_name, bad.opposing_party))
            hit = any(f["field"] == field for f in flags)
            by_type[kind].append(hit)
            if not hit:
                misses.append({"id": s["id"], "type": kind, "flags": flags})

    caught = sum(sum(v) for v in by_type.values())
    total = sum(len(v) for v in by_type.values())
    print(f"Planted errors caught : {caught}/{total}")
    for kind, hits in sorted(by_type.items()):
        print(f"    - {kind:<20}: {sum(hits)}/{len(hits)}")
    print(f"False alarms on clean : {len(clean_alarms)}/{len(samples)} records flagged")

    out = BACKEND_ROOT / "eval_results"
    out.mkdir(exist_ok=True)
    path = out / f"reviewer_{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.json"
    path.write_text(json.dumps({
        "caught": caught, "total": total,
        "by_type": {k: {"caught": sum(v), "total": len(v)} for k, v in by_type.items()},
        "clean_records": len(samples), "clean_false_alarms": clean_alarms, "misses": misses,
    }, indent=2))
    print(f"Full results written to {path}")


if __name__ == "__main__":
    main()
