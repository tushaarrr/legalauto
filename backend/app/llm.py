"""The ONLY module that talks to the LLM provider.

Everything provider-specific (the SDK client, model id, structured-output
config, retry logic) is quarantined here so the rest of the app depends on plain
Python objects. Swapping providers means rewriting this file and nothing else —
this OpenAI implementation replaced an Anthropic one with zero changes to
schema.py, prompts.py, or main.py.

Flow for one intake:
    extract_fields()  -> strict JSON, parsed + validated, one stricter retry
    draft_reply()     -> logistics-only confirmation email
    answer_question() -> follow-up Q&A over one matter (the /ask endpoint)
The agents in agents.py orchestrate these.
"""

from __future__ import annotations

import json
import os

from openai import APIError, OpenAI

from . import config  # noqa: F401  — imported for its side effect: loads .env
from .conflicts import is_generic_party_reference
from .prompts import (
    ASK_SYSTEM_PROMPT,
    DRAFT_SYSTEM_PROMPT,
    EXTRACTION_RETRY_SUFFIX,
    EXTRACTION_SYSTEM_PROMPT,
    build_draft_user_prompt,
)
from .schema import (
    EXTRACTION_JSON_SCHEMA,
    NULLABLE_FIELDS,
    ExtractedRecord,
)

# Default to a cheap, widely-available model that supports strict Structured
# Outputs. Override via env — e.g. LLM_MODEL=gpt-4o for higher classification
# accuracy on the Phase 4 sweep.
MODEL = os.environ.get("LLM_MODEL", "gpt-4o-mini")

# Lazily-constructed module-level client. The zero-arg constructor resolves
# OPENAI_API_KEY from the environment.
_client: OpenAI | None = None


class LLMError(RuntimeError):
    """Raised when the model refuses/truncates, or when extraction can't be
    parsed even after the one allowed stricter retry. Surfaced as a 502."""


def _get_client() -> OpenAI:
    global _client
    if _client is None:
        # The SDK default is a 10-minute timeout; a reviewer is waiting on this.
        _client = OpenAI(timeout=60.0)
    return _client


def _chat(**kwargs):
    """One chat completion. An outage, rate limit or bad key becomes an LLMError,
    so the API answers 502 as its contract says, not a bare 500."""
    try:
        return _get_client().chat.completions.create(**kwargs)
    except APIError as exc:
        raise LLMError(f"The LLM provider call failed: {exc}") from exc


def _parse_and_validate(raw: str) -> ExtractedRecord:
    """Parse model output into a validated ExtractedRecord.

    Tolerates a stray ```json fence just in case a future model/config emits one,
    then validates against the Pydantic model (enums, types). Any failure raises
    and triggers the single stricter retry in extract_fields().
    """
    cleaned = (raw or "").strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("```", 2)[1]
        if cleaned.lstrip().lower().startswith("json"):
            cleaned = cleaned.lstrip()[4:]
        cleaned = cleaned.strip().rstrip("`").strip()
    data = json.loads(cleaned)  # raises json.JSONDecodeError on bad JSON
    return ExtractedRecord.model_validate(data)  # raises on schema mismatch


def _extract_once(text: str, system_prompt: str) -> ExtractedRecord:
    response = _chat(
        model=MODEL,
        max_completion_tokens=2000,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": text},
        ],
        # Structured Outputs (strict): the strongest lever for requirement #1.
        # `strict: True` constrains the model to the exact JSON schema, so parse
        # failures are rare — but we still validate + retry below in case this is
        # swapped for a model/config without it.
        response_format={
            "type": "json_schema",
            "json_schema": {
                "name": "intake_extraction",
                "strict": True,
                "schema": EXTRACTION_JSON_SCHEMA,
            },
        },
    )
    choice = response.choices[0]
    if getattr(choice.message, "refusal", None):
        raise LLMError(f"The model declined this intake: {choice.message.refusal}")
    if choice.finish_reason == "length":
        raise LLMError("Extraction was truncated before completing (hit token cap).")
    return _parse_and_validate(choice.message.content or "")


def extract_fields(text: str, feedback: str = "") -> ExtractedRecord:
    """Extract structured fields, retrying ONCE with a stricter instruction.

    Requirement #1: parse on failure, retry once stricter, then surface an error.
    `feedback` carries the reviewer agent's flags on an orchestrator retry.
    """
    prompt = EXTRACTION_SYSTEM_PROMPT + feedback
    try:
        return _extract_once(text, prompt)
    except (json.JSONDecodeError, ValueError):
        # One stricter retry before giving up.
        try:
            return _extract_once(text, prompt + EXTRACTION_RETRY_SUFFIX)
        except (json.JSONDecodeError, ValueError) as exc:
            raise LLMError(
                f"Could not parse a valid structured record after a retry: {exc}"
            ) from exc


def _reconcile_missing_fields(record: ExtractedRecord) -> ExtractedRecord:
    """Guarantee every null identity field is flagged as missing.

    Enforces requirement #2 server-side, independent of the model: if a contact
    field came back null, its name MUST appear in missing_fields so the human
    reviewer sees the gap. Additive only — we never drop what the model flagged.
    """
    # "my employer" / "the other driver" identify nobody. The prompt asks for null
    # in that case; when the model returns the phrase anyway, drop it here — a
    # role-shaped string would otherwise pass as a screened party and suppress the
    # conflict check's "only one side was checked" warning.
    if is_generic_party_reference(record.opposing_party):
        record.opposing_party = None

    missing = list(record.missing_fields)
    for field in NULLABLE_FIELDS:
        if getattr(record, field) is None and field not in missing:
            missing.append(field)
    record.missing_fields = missing
    return record


def draft_reply(record: ExtractedRecord) -> str:
    """Draft the logistics-only confirmation reply under the no-advice guardrail."""
    response = _chat(
        model=MODEL,
        max_completion_tokens=800,
        messages=[
            {"role": "system", "content": DRAFT_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": build_draft_user_prompt(record.model_dump()),
            },
        ],
    )
    choice = response.choices[0]
    if getattr(choice.message, "refusal", None):
        raise LLMError(
            f"The model declined to draft a reply: {choice.message.refusal}"
        )
    return (choice.message.content or "").strip()


def answer_question(record: dict, memory: list[dict], history: list[dict], question: str) -> str:
    """Answer a follow-up about one matter, using the earlier turns of the session."""
    context = (
        f"CURRENT INTAKE RECORD:\n{json.dumps(record, indent=1)}\n\n"
        f"EARLIER APPROVED MATTERS FOR THIS CLIENT:\n{json.dumps(memory, indent=1) if memory else '(none)'}"
    )
    response = _chat(
        model=MODEL,
        max_completion_tokens=500,
        messages=[
            {"role": "system", "content": ASK_SYSTEM_PROMPT},
            {"role": "system", "content": context},
            *history,
            {"role": "user", "content": question},
        ],
    )
    choice = response.choices[0]
    if getattr(choice.message, "refusal", None):
        raise LLMError(f"The model declined to answer: {choice.message.refusal}")
    return (choice.message.content or "").strip()
