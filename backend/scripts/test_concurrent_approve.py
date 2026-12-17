"""Check that approving the same intake from several threads at once saves one row.

Usage (from backend/):
    python -m scripts.test_concurrent_approve

No network, no LLM. Writes to a throwaway CSV.
"""

from __future__ import annotations

import csv
import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

os.environ["STORAGE_BACKEND"] = "csv"
os.environ["CRM_CSV_PATH"] = os.path.join(tempfile.mkdtemp(), "crm.csv")

from app.schema import CRMRecord  # noqa: E402
from app.storage import _csv_path, save_record  # noqa: E402

INTAKES, CLICKS = 20, 8


def main() -> None:
    for i in range(INTAKES):
        record = CRMRecord(
            intake_id=f"LF-race{i:04d}", received_at="2026-01-01T00:00:00+00:00",
            status="approved", draft_reply="", matter_type="Other",
            matter_type_confidence="low", summary="race", conflict=None,
        )
        start = Barrier(CLICKS)  # release every click at the same instant

        def click(_):
            start.wait()
            return save_record(record)

        with ThreadPoolExecutor(CLICKS) as pool:
            results = list(pool.map(click, range(CLICKS)))
        assert sum(not r.already_saved for r in results) == 1, f"{record.intake_id} saved more than once"

    with _csv_path().open(newline="", encoding="utf-8") as fh:
        ids = [row["intake_id"] for row in csv.DictReader(fh)]
    assert len(ids) == INTAKES == len(set(ids)), f"{len(ids)} rows for {INTAKES} intakes"
    print(f"ok — {INTAKES} intakes x {CLICKS} simultaneous approvals -> {INTAKES} rows")


if __name__ == "__main__":
    main()
