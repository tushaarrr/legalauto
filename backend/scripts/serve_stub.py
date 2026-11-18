"""Serve the real API with the three LLM calls replaced by fixed answers.

Used by the HTTP-level QA tools (Newman, Schemathesis, k6, ZAP) so CI needs no
OpenAI key and spends nothing. Routing, validation, auth, the conflict screen,
the reviewer and the CSV write are all real; only model output is canned.

    JWT_SECRET=... python -m scripts.serve_stub --port 8001
"""

from __future__ import annotations

import argparse
import os
import tempfile

os.environ.setdefault("STORAGE_BACKEND", "csv")
os.environ.setdefault("CRM_CSV_PATH", os.path.join(tempfile.mkdtemp(), "crm.csv"))
# A dummy key, set before .env loads (load_dotenv never overrides), so a call that
# slips past the stubs below fails with a 502 instead of spending real money.
os.environ["OPENAI_API_KEY"] = "sk-stub-server-makes-no-real-calls"

import uvicorn  # noqa: E402

from app import llm, main  # noqa: E402
from app.main import app  # noqa: E402
from app.schema import ExtractedRecord  # noqa: E402

llm.extract_fields = lambda text, feedback="": ExtractedRecord(
    client_name="Stub Client", client_email=None, client_phone=None, opposing_party=None,
    matter_type="Other", jurisdiction=None, summary="Canned extraction from the stub server.",
    missing_fields=[], matter_type_confidence="low")
llm.draft_reply = lambda record: "Thank you for contacting the firm."
# main.py imports answer_question by name, so patch it there, not only in llm.
main.answer_question = lambda record, memory, history, question: f"Stub answer ({len(history)} earlier turns)."

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8001)
    uvicorn.run(app, host="127.0.0.1", port=ap.parse_args().port, log_level="warning")
