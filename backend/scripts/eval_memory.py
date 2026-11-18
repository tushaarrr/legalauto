"""How many questions does matter memory stop the firm asking again?

For each scenario in samples/repeat_clients.json, the first intake is processed by
the real graph and approved through /approve (the only way memory is written).
Then the client's second intake, which leaves out details they already gave, is
processed. A question is avoided when a field the extraction left missing was
filled from memory with the value from the approved first intake, and so is not
in the reply's list of details to request. Controls are new clients who share a
name part with an earlier client: anything recalled for them is a wrong recall.

    python -m scripts.eval_memory      # real LLM calls (2 per intake), small cost
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

os.environ["STORAGE_BACKEND"] = "csv"
os.environ["CRM_CSV_PATH"] = os.path.join(tempfile.mkdtemp(), "crm.csv")

from app.agents import process  # noqa: E402
from app.main import approve  # noqa: E402

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    scenarios = json.loads((BACKEND_ROOT / "samples" / "repeat_clients.json").read_text())
    approved = {}
    for s in scenarios:  # memory first, so controls are checked against all of it
        if s["first"]:
            approved[s["id"]] = approve(process(s["first"])).record

    rows: list[dict] = []
    expected = avoided = wrong = 0
    for s in scenarios:
        r = process(s["second"])
        first = approved.get(s["id"])
        correct = [f for f in r.recalled_fields if first and getattr(r, f) == getattr(first, f)]
        bad = [f for f in r.recalled_fields if f not in correct]
        expected += len(s["expect_recalled"])
        avoided += len(correct)
        wrong += len(bad)
        rows.append({"id": s["id"], "expected": s["expect_recalled"], "recalled": r.recalled_fields,
                     "correct": correct, "wrong": bad, "still_asked": r.missing_fields,
                     "client_name": r.client_name})
        print(f"{s['id']:<36} expected={s['expect_recalled']} recalled={r.recalled_fields} "
              f"still_asked={r.missing_fields}")

    print(f"\nQuestions avoided   : {avoided}/{expected} repeat questions")
    print(f"Wrong recalls       : {wrong}")
    path = BACKEND_ROOT / "eval_results" / f"memory_{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({"avoided": avoided, "expected": expected, "wrong_recalls": wrong,
                                "scenarios": rows}, indent=2))
    print(f"Full results written to {path}")


if __name__ == "__main__":
    main()
