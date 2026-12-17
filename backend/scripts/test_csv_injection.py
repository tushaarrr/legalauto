"""Check that the CSV CRM cannot carry a spreadsheet formula, and reads back exactly.

Usage (from backend/):
    python -m scripts.test_csv_injection

No network, no LLM. Writes to a throwaway CSV.
"""

from __future__ import annotations

import csv
import os
import tempfile

os.environ["STORAGE_BACKEND"] = "csv"
os.environ["CRM_CSV_PATH"] = os.path.join(tempfile.mkdtemp(), "crm.csv")

from app.schema import CRMRecord  # noqa: E402
from app.stats import _read_rows  # noqa: E402
from app.storage import _csv_path, save_record  # noqa: E402

VALUES = {
    "client_name": '=HYPERLINK("http://evil.example","click")',
    "client_phone": "+1 415 555 0198",
    "opposing_party": "@SUM(A1)",
    "summary": "'quoted already",
    "jurisdiction": "California",
}


def main() -> None:
    save_record(CRMRecord(
        intake_id="LF-csv0001", received_at="2026-01-01T00:00:00+00:00",
        status="approved", draft_reply="-1+1", matter_type="Other",
        matter_type_confidence="low", conflict=None, **VALUES,
    ))
    with _csv_path().open(newline="", encoding="utf-8") as fh:
        raw = next(csv.DictReader(fh))
    for col in (*VALUES, "draft_reply"):
        if col != "jurisdiction":
            assert raw[col].startswith("'"), f"{col} written unescaped: {raw[col]!r}"
    assert raw["jurisdiction"] == "California", "plain text was altered"

    back = _read_rows()[0]
    for col, value in {**VALUES, "draft_reply": "-1+1"}.items():
        assert back[col] == value, f"{col} did not round-trip: {back[col]!r}"
    print("ok — formula-leading cells are escaped on disk and read back unchanged")


if __name__ == "__main__":
    main()
