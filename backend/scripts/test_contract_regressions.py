"""Regression tests for the bugs Schemathesis found (see QA_RESULTS.md).

    python -m scripts.test_contract_regressions      # no network, no API key
"""

from __future__ import annotations

import os
import tempfile
import time

os.environ["JWT_SECRET"] = "test-secret-at-least-32-bytes-long!!"
os.environ["STORAGE_BACKEND"] = "csv"
os.environ["CRM_CSV_PATH"] = os.path.join(tempfile.mkdtemp(), "crm.csv")

from fastapi.testclient import TestClient  # noqa: E402

from app.agents import review  # noqa: E402
from app.auth import mint  # noqa: E402
from app.main import app  # noqa: E402
from app.schema import ExtractedRecord  # noqa: E402

client = TestClient(app)
AUTH = {"Authorization": f"Bearer {mint('t', 'approver')}"}
RECORD = {"intake_id": "LF-reg0001", "received_at": "2026-01-01", "draft_reply": "",
          "matter_type": "Other", "matter_type_confidence": "low", "summary": "x"}


def main() -> None:
    # 1. ReDoS: the reviewer's email regex was quadratic on a long run with no "@".
    #    200k chars took minutes before the fix.
    r = ExtractedRecord(client_name="A B", matter_type="Other", summary="x", matter_type_confidence="low")
    for text in ("a" * 200_000, "1." * 100_000):
        t0 = time.perf_counter()
        review(text, r, None)
        assert time.perf_counter() - t0 < 1.0, "reviewer regex is super-linear again"

    # 2. Unbounded intake text: now capped by the schema.
    assert client.post("/process", json={"text": "x" * 20_001}, headers=AUTH).status_code == 422

    # 3. Blank input was a 400 the contract did not describe (ST202). Now it is a
    #    schema rule, so it is a documented 422.
    assert client.post("/process", json={"text": "   "}, headers=AUTH).status_code == 422
    assert client.post("/ask", json={"record": RECORD, "question": " "}, headers=AUTH).status_code == 422

    # 4. Lax coercion: `false` was accepted as the integer 0 (ST201).
    bad = {**RECORD, "conflict": {"status": "CLEAR", "checked_against": False}}
    assert client.post("/approve", json=bad, headers=AUTH).status_code == 422

    # 5. Malformed JSON returns 400, which every POST route must document (ST103).
    spec = client.get("/openapi.json").json()["paths"]
    for path, ops in spec.items():
        if "post" in ops:
            assert "400" in ops["post"]["responses"], f"{path} does not document 400"
            raw = client.post(path, content=b"{not json", headers={**AUTH, "Content-Type": "application/json"})
            assert raw.status_code in (400, 422), (path, raw.status_code)
    print("ok — 5 Schemathesis regressions covered")


if __name__ == "__main__":
    main()
