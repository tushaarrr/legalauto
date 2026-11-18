"""LegalFlow API.

Two endpoints, split by the approval gate:

  * POST /process — raw intake text -> structured, human-reviewable record +
    drafted reply. Persists NOTHING. Status comes back "needs_review".
  * POST /approve — takes the (possibly human-edited) record, forces its status
    to "approved", and writes it to the CRM. This is the ONLY path that persists.

Keeping the LLM call (/process) and the CRM write (/approve) as separate steps
is the approval gate: nothing reaches storage until a human has reviewed it and
clicked Approve.
"""

from __future__ import annotations

import os

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from . import agents
from .auth import require
from .conflicts import check_conflicts
from .llm import LLMError, answer_question
from .memory import recall
from .schema import (
    ApproveResponse, AskRequest, AskResponse, ConflictCheckRequest, ConflictResult,
    CRMRecord, ProcessRequest, ProcessResponse,
)
from .stats import compute_stats
from .storage import StorageError, save_record

# Interactive docs are off unless asked for: the Swagger page loads scripts from a
# CDN without integrity hashes and cannot carry a strict CSP (ZAP 10038, 10020,
# 90003, 10017). /openapi.json stays public for Schemathesis and Postman.
_docs = os.environ.get("API_DOCS") == "1"
app = FastAPI(title="LegalFlow API", version="0.1.0",
              docs_url="/docs" if _docs else None, redoc_url="/redoc" if _docs else None)


@app.middleware("http")
async def security_headers(request, call_next):
    """A JSON API serves nothing to render, frame or sniff (ZAP 10021, 10020, 10038)."""
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    if request.url.path not in ("/docs", "/redoc"):
        response.headers.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
    return response

ANYONE = [Depends(require("intake", "approver"))]
APPROVER = [Depends(require("approver"))]


def _errors(*codes: int) -> dict:
    """Document the error statuses a route can return, so the OpenAPI contract is true."""
    text = {400: "Malformed JSON body", 401: "Missing, expired or invalid token", 403: "Wrong role",
            500: "Server misconfigured", 502: "LLM or CRM call failed"}
    return {c: {"description": text[c]} for c in sorted({401, 403, 500, *codes})}

# The Next.js review page (Phase 2) calls this API from the browser. Allow any
# localhost/127.0.0.1 port so the demo still works when Next falls back from a
# busy :3000 to :3001, etc. Local origins only — this is a synthetic-data demo,
# not a production service.
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"http://(localhost|127\.0\.0\.1):\d+",
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/stats", dependencies=ANYONE, responses=_errors())
def stats() -> dict:
    """Dashboard aggregates, derived only from records a human actually approved."""
    return compute_stats()


@app.post("/process", response_model=ProcessResponse, dependencies=ANYONE, responses=_errors(400, 502))
def process(req: ProcessRequest) -> ProcessResponse:
    """Turn raw intake text into a reviewable record + draft reply.

    The record comes back with status="needs_review". It is NOT stored anywhere;
    persistence happens only after a human approves it (Phase 3).
    """
    text = req.text.strip()  # non-blank and size-capped by the schema (422 otherwise)

    try:
        # Extraction -> conflict -> reviewer (one retry on a flag) -> draft.
        # The graph ends awaiting approval; it has no storage step.
        record = agents.process(text)
    except LLMError as exc:
        # Extraction/draft failed even after the stricter retry, or the model
        # refused. Surface it rather than returning a half-baked record.
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return ProcessResponse(record=record)


@app.post("/conflicts/check", response_model=ConflictResult, dependencies=ANYONE, responses=_errors(400))
def conflicts_check(req: ConflictCheckRequest) -> ConflictResult:
    """Screen two names against the matter history. Deterministic and local: no LLM."""
    return check_conflicts(req.client_name, req.opposing_party)


@app.post("/approve", response_model=ApproveResponse, dependencies=APPROVER, responses=_errors(400, 502))
def approve(record: CRMRecord) -> ApproveResponse:
    """The approval gate. Persist a human-reviewed record to the CRM.

    The client sends back the record from /process, including any edits the
    reviewer made (requirement #5). We do NOT trust the incoming status — the
    server is the authority that flips it to "approved" — then hand it to the
    isolated storage layer. No LLM is involved; this step only persists.

    The conflict verdict is re-screened here for the same reason the status is
    re-forced: the reviewer is invited to correct client_name and opposing_party,
    and the verdict that arrives was computed from the names BEFORE those edits.
    Persisting it would file a CLEAR against names that now match a former
    client. The screen is deterministic and local, so re-running it is free.
    """
    approved = record.model_copy(update={
        "status": "approved",
        "conflict": check_conflicts(record.client_name, record.opposing_party),
    })
    try:
        result = save_record(approved)
    except StorageError as exc:
        # The write failed; report it so the record stays reviewable instead of
        # being silently dropped. The UI can let the user retry Approve.
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return ApproveResponse(record=approved, storage=result)


@app.post("/ask", response_model=AskResponse, dependencies=ANYONE, responses=_errors(400, 502))
def ask(req: AskRequest) -> AskResponse:
    """Answer a follow-up question about a matter, using the session's earlier turns.

    Stateless: the page sends the earlier turns back each time, so nothing about
    an unapproved intake is stored. Matter memory is read from approved records only.
    """
    question = req.question.strip()  # non-blank by the schema
    try:
        answer = answer_question(
            req.record.model_dump(exclude={"draft_reply"}),
            recall(req.record.client_name),
            [t.model_dump() for t in req.history],
            question,
        )
    except LLMError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return AskResponse(answer=answer)
