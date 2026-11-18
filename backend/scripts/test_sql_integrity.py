"""SQL integrity checks on the CRM after approval.

The CRM is a CSV (or Airtable), not a SQL database, so the checks load it into an
in-memory SQLite database alongside the matter history and query it there:

  * the saved row equals what was approved, column for column
  * no intake_id appears twice
  * no orphans: every row is approved, and every matter the conflict screen
    cites exists in the matter history (a foreign key the CSV cannot enforce)

    python -m scripts.test_sql_integrity                 # approve via the API, then check
    python -m scripts.test_sql_integrity data/crm.csv    # check an existing CRM file
"""

from __future__ import annotations

import csv
import os
import re
import shutil
import sqlite3
import sys
import tempfile

os.environ.setdefault("JWT_SECRET", "test-secret-at-least-32-bytes-long!!")
os.environ["STORAGE_BACKEND"] = "csv"
if len(sys.argv) < 2:
    os.environ["CRM_CSV_PATH"] = os.path.join(tempfile.mkdtemp(), "crm.csv")

from app.conflicts import load_history  # noqa: E402
from app.storage import _CSV_COLUMNS, _csv_path, _csv_row  # noqa: E402
from app.schema import CRMRecord  # noqa: E402


def load(csv_path: str) -> sqlite3.Connection:
    db = sqlite3.connect(":memory:")
    db.execute(f"CREATE TABLE crm ({', '.join(f'{c} TEXT' for c in _CSV_COLUMNS)})")
    db.execute("CREATE TABLE matters (matter_id TEXT PRIMARY KEY)")
    db.execute("CREATE TABLE crm_match (intake_id TEXT, matter_id TEXT)")
    with open(csv_path, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    db.executemany(f"INSERT INTO crm VALUES ({', '.join('?' * len(_CSV_COLUMNS))})",
                   [[r.get(c) for c in _CSV_COLUMNS] for r in rows])
    db.executemany("INSERT INTO matters VALUES (?)", [(m["matter_id"],) for m in load_history()])
    # "M-0001(0.98) | M-0007(0.88)" -> one child row per cited matter.
    db.executemany("INSERT INTO crm_match VALUES (?, ?)",
                   [(r["intake_id"], m) for r in rows
                    for m in re.findall(r"([^\s|()]+)\(", r.get("conflict_matched_matters") or "")])
    return db


QUERIES = {
    "duplicate intake_id":
        "SELECT intake_id, COUNT(*) FROM crm GROUP BY intake_id HAVING COUNT(*) > 1",
    "row not approved":
        "SELECT intake_id, status FROM crm WHERE status != 'approved' OR COALESCE(approved_at, '') = ''",
    "conflict cites a matter not in the history":
        "SELECT c.intake_id, c.matter_id FROM crm_match c "
        "LEFT JOIN matters m ON m.matter_id = c.matter_id WHERE m.matter_id IS NULL",
    "unknown conflict status":
        "SELECT intake_id, conflict_status FROM crm "
        "WHERE conflict_status NOT IN ('CLEAR', 'POTENTIAL', 'CONFLICT')",
}


def problems(db: sqlite3.Connection) -> dict[str, list]:
    return {name: rows for name, q in QUERIES.items() if (rows := db.execute(q).fetchall())}


def saved_matches(db: sqlite3.Connection, record: CRMRecord) -> list[str]:
    """Columns where the saved row differs from the approved record (empty = match)."""
    cols = [c for c in _CSV_COLUMNS if c != "approved_at"]
    row = db.execute(f"SELECT {', '.join(cols)} FROM crm WHERE intake_id = ?", (record.intake_id,)).fetchall()
    assert len(row) == 1, f"{record.intake_id}: {len(row)} rows"
    expected = _csv_row(record, "")
    return [c for c, v in zip(cols, row[0]) if v != str(expected[c] if expected[c] is not None else "")]


def main() -> None:
    from fastapi.testclient import TestClient

    from app.auth import mint
    from app.main import app

    client = TestClient(app)
    auth = {"Authorization": f"Bearer {mint('t', 'approver')}"}
    adverse = load_history()[0]["client_name"]  # a former client, as the other side
    bodies = [
        {"intake_id": "LF-sql0001", "client_name": "Nobody Whatsoever", "opposing_party": adverse,
         "client_email": "n@example.com", "key_dates": ["2026-03-01", "2026-04-02"],
         "missing_fields": ["client_phone"], "summary": "Comma, \"quote\" and\nnewline survive."},
        {"intake_id": "LF-sql0002", "client_name": "Plain Client", "summary": "No opposing party."},
    ]
    approved = []
    for b in bodies:
        body = {"received_at": "2026-01-01", "draft_reply": "Thanks.", "matter_type": "Other",
                "matter_type_confidence": "low", **b}
        r = client.post("/approve", json=body, headers=auth)
        assert r.status_code == 200, r.text
        approved.append(CRMRecord(**r.json()["record"]))
    # Re-approving must not create a second row.
    assert client.post("/approve", json=body, headers=auth).json()["storage"]["already_saved"]

    db = load(str(_csv_path()))
    for rec in approved:
        assert saved_matches(db, rec) == [], (rec.intake_id, saved_matches(db, rec))
    assert problems(db) == {}, problems(db)
    assert db.execute("SELECT COUNT(*) FROM crm").fetchone()[0] == 2
    assert db.execute("SELECT COUNT(*) FROM crm_match WHERE intake_id='LF-sql0001'").fetchone()[0] >= 1

    # Negative control: each check must actually fire on a broken file.
    broken = os.path.join(tempfile.mkdtemp(), "broken.csv")
    shutil.copy(_csv_path(), broken)
    with open(broken, "a", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=_CSV_COLUMNS)
        w.writerow({**_csv_row(approved[1], "2026-01-02")})  # duplicate
        w.writerow({**_csv_row(approved[1], ""), "intake_id": "LF-orphan", "status": "needs_review",
                    "conflict_status": "MAYBE", "conflict_matched_matters": "M-9999(0.95)"})
    assert set(problems(load(broken))) == set(QUERIES), problems(load(broken))
    print(f"ok — saved rows match approved records; {len(QUERIES)} integrity queries clean, "
          f"and each fires on a planted fault")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        found = problems(load(sys.argv[1]))
        for name, rows in found.items():
            print(f"{name}: {len(rows)} -> {rows[:5]}")
        sys.exit(1 if found else 0)
    main()
