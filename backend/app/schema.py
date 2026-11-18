"""Data model for LegalFlow.

The extracted record is the single source of truth that flows:
    LLM extraction -> human review/edit -> (on approval) CRM storage.

Two representations live here on purpose:
  * EXTRACTION_JSON_SCHEMA  -> handed to the LLM provider (currently OpenAI, see
                               llm.py) as a strict output contract (structured
                               outputs). The model is constrained to emit exactly
                               these fields/types.
  * ExtractedRecord (Pydantic) -> validated server-side after parsing. This is
                               the belt-and-suspenders check behind requirement
                               #1 (strict structured output): even if the model
                               call is later swapped for one WITHOUT structured
                               outputs, we still parse + validate + retry.
"""

from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel as _PydanticModel, ConfigDict, Field


class BaseModel(_PydanticModel):
    # Strict: the API accepts exactly what its OpenAPI contract says. Lax mode let
    # `false` through as the integer 0 (found by Schemathesis, ST201).
    model_config = ConfigDict(strict=True)


# Request text caps. Unbounded input let one request pin a CPU in the reviewer's
# regexes (found by Schemathesis as a 10s timeout) and would bill any size to the LLM.
# The pattern makes "non-blank" part of the contract, so blank input is a 422.
NonBlank = Field(min_length=1, max_length=20_000, pattern=r"\S")

# Fixed matter-type taxonomy. The model may ONLY classify into this list;
# anything ambiguous must land in "Other" with low confidence (requirement #2:
# no invented categories).
MATTER_TYPES = [
    "Family",
    "Real Estate",
    "Employment",
    "Wills & Estates",
    "Civil Litigation",
    "Other",
]

# Contact/identity fields that must never be guessed. If absent from the intake
# they are null AND their name is reconciled into missing_fields server-side.
# opposing_party is here because a conflict check can only clear the side it was
# actually given — a missing one must be visible to the reviewer, never assumed.
NULLABLE_FIELDS = [
    "client_name", "client_email", "client_phone", "jurisdiction", "opposing_party",
]


# --- Strict output contract handed to the LLM provider ------------------------
# Structured outputs require every property listed in `required` and
# `additionalProperties: false`. Nullable fields use the ["string", "null"] type
# union so the model can (and must) return null rather than hallucinating.
EXTRACTION_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "client_name": {"type": ["string", "null"]},
        "client_email": {"type": ["string", "null"]},
        "client_phone": {"type": ["string", "null"]},
        # The party on the other side, if the intake names one. Drives the
        # conflict check, so it must be extracted verbatim and never guessed.
        "opposing_party": {"type": ["string", "null"]},
        "matter_type": {"type": "string", "enum": MATTER_TYPES},
        "jurisdiction": {"type": ["string", "null"]},
        "key_dates": {"type": "array", "items": {"type": "string"}},
        "summary": {"type": "string"},
        "missing_fields": {"type": "array", "items": {"type": "string"}},
        "matter_type_confidence": {"type": "string", "enum": ["high", "low"]},
    },
    "required": [
        "client_name",
        "client_email",
        "client_phone",
        "opposing_party",
        "matter_type",
        "jurisdiction",
        "key_dates",
        "summary",
        "missing_fields",
        "matter_type_confidence",
    ],
    "additionalProperties": False,
}


class ExtractedRecord(BaseModel):
    """The structured fields the LLM pulls out of a raw intake."""

    client_name: Optional[str] = None
    client_email: Optional[str] = None
    client_phone: Optional[str] = None
    opposing_party: Optional[str] = None
    matter_type: Literal[
        "Family",
        "Real Estate",
        "Employment",
        "Wills & Estates",
        "Civil Litigation",
        "Other",
    ]
    jurisdiction: Optional[str] = None
    key_dates: List[str] = Field(default_factory=list)
    summary: str
    missing_fields: List[str] = Field(default_factory=list)
    matter_type_confidence: Literal["high", "low"]


class ConflictMatch(BaseModel):
    """One past matter that triggered the conflict screen, with the reason.

    The reviewing lawyer needs to see *why* a flag fired, not just a verdict —
    a bare "CONFLICT" is not something anyone can act on or overrule.
    """

    matter_id: str
    score: float  # 0.0-1.0 name-similarity confidence
    kind: Literal["opposing_party_is_former_client", "client_is_former_opposing_party"]
    reason: str
    past_client: str
    past_opposing: str
    matter_type: str


class ConflictResult(BaseModel):
    """Outcome of screening an intake against the firm's matter history.

    `limitations` is load-bearing: a CLEAR result on an intake that never named
    an opposing party has only screened one side, and saying so is the difference
    between an honest check and a false assurance.
    """

    status: Literal["CLEAR", "POTENTIAL", "CONFLICT"]
    matches: List[ConflictMatch] = Field(default_factory=list)
    returning_client_matters: List[str] = Field(default_factory=list)
    checked_against: int = 0
    limitations: List[str] = Field(default_factory=list)


class SourceResult(BaseModel):
    """One external source's contribution to an enrichment run.

    Every source returns one of these, including when it fails. `status` is the
    source of truth for what actually happened:

      ok          - the call succeeded and `data` holds the result
      unavailable - the source was tried and failed, or has no credentials
      skipped     - the source was deliberately not called (see `error` for why)

    A source that failed still produces a row. Nothing about a run is inferred
    from silence, and no claim is made about a source that did not return data.
    """

    source: str
    status: Literal["ok", "unavailable", "skipped"]
    data: Optional[dict] = None
    error: Optional[str] = None
    latency_ms: int = 0
    attempts: int = 0
    cached: bool = False
    query: Optional[str] = None


class ReviewFlag(BaseModel):
    """A likely error the reviewer agent found, with the reason, for the human."""

    field: str
    reason: str


class CRMRecord(ExtractedRecord):
    """Full record as it will be reviewed and (later) written to the CRM.

    Adds workflow/generated fields on top of the extracted ones. `status` starts
    at "needs_review" and only becomes "approved" after the human clicks Approve
    (requirement #4, the approval gate).
    """

    intake_id: str
    received_at: str
    status: Literal["needs_review", "approved"] = "needs_review"
    draft_reply: str
    conflict: Optional[ConflictResult] = None
    # Set by the agent graph (agents.py). Not CRM columns — storage writes a fixed
    # column list, so these never change the CSV/Airtable shape.
    review_flags: List[ReviewFlag] = Field(default_factory=list)
    recalled_fields: List[str] = Field(default_factory=list)  # filled from matter memory
    recalled_from: List[str] = Field(default_factory=list)  # intake_ids they came from


class ChatTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=20_000)


class AskRequest(BaseModel):
    """A follow-up question about a matter. The page sends the earlier turns back
    each time, so the server keeps no conversation state before approval."""

    record: CRMRecord
    history: List[ChatTurn] = Field(default_factory=list, max_length=50)
    question: str = Field(min_length=1, max_length=2_000, pattern=r"\S")


class AskResponse(BaseModel):
    answer: str


class ConflictCheckRequest(BaseModel):
    client_name: Optional[str] = Field(default=None, max_length=300)
    opposing_party: Optional[str] = Field(default=None, max_length=300)


class ProcessRequest(BaseModel):
    text: str = NonBlank


class ProcessResponse(BaseModel):
    record: CRMRecord


class SaveResult(BaseModel):
    """Outcome of persisting an approved record to the CRM (see storage.py).

    Returned to the UI so it can show where the record landed. `already_saved`
    is True when an idempotent re-approve found the row already present.
    """

    backend: Literal["csv", "airtable"]
    location: str  # CSV file path, or "<base>/<table>" for Airtable
    record_id: str  # the record's intake_id
    approved_at: str
    external_ref: Optional[str] = None  # Airtable record id, when applicable
    already_saved: bool = False


class ApproveResponse(BaseModel):
    record: CRMRecord
    storage: SaveResult
