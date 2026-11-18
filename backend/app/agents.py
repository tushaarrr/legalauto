"""The intake pipeline as agents coordinated by a LangGraph orchestrator.

    extraction ──► conflict ──► reviewer ──┬─ flagged, first pass ──► extraction (retry once)
                                           └─ otherwise ──► draft ──► END (needs_review)

The graph has no storage node. It ends with a record awaiting human approval;
/approve in main.py is still the only code path that writes anything.

  * extraction agent — LLM extraction, server-side missing-field reconcile, then
    matter memory fills client-level fields the firm already has on file.
  * conflict agent   — the existing deterministic screen (conflicts.py), unchanged.
  * reviewer agent   — deterministic checks of both outputs against the intake
    text: every extracted value must be grounded in what the client wrote.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from typing import TypedDict

from langgraph.graph import END, StateGraph

from . import llm
from .conflicts import STRONG_MATCH, _normalize, check_conflicts, similarity
from .memory import apply_recall, recall
from .prompts import EXTRACTION_REVIEW_FEEDBACK
from .schema import ConflictResult, CRMRecord, ExtractedRecord

MAX_EXTRACTIONS = 2  # the first pass plus one retry on a reviewer flag

# The lookbehind lets a match start only at the beginning of a run, so a long run
# with no "@" is scanned once, not once per character (was quadratic: ReDoS).
_EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE = re.compile(r"\+?\d[\d\s().-]{6,}\d")


class State(TypedDict, total=False):
    text: str
    record: ExtractedRecord
    memory: list[dict]
    recalled_fields: list[str]
    recalled_from: list[str]
    conflict: ConflictResult
    flags: list[dict]
    attempts: int
    reply: str


# --- reviewer ----------------------------------------------------------------


def _phones(text: str) -> list[str]:
    return [re.sub(r"\D", "", p) for p in _PHONE.findall(text)]


def review(text: str, record: ExtractedRecord, conflict: ConflictResult | None,
           skip: tuple[str, ...] | list[str] = ()) -> list[dict]:
    """Flag likely errors in the extraction and conflict outputs, each with a reason.

    `skip` lists fields filled from matter memory: those are not in this intake's
    text by design, so grounding them against it would be a false alarm.
    """
    flags: list[dict] = []
    words = set(re.findall(r"\w+", text.lower()))

    def flag(field: str, reason: str) -> None:
        flags.append({"field": field, "reason": reason})

    email = record.client_email
    if "client_email" not in skip:
        if email and (not _EMAIL.fullmatch(email) or email.lower() not in text.lower()):
            flag("client_email", f"\"{email}\" does not appear in the intake.")
        elif not email and _EMAIL.search(text):
            flag("client_email", "The intake contains an email address but none was extracted.")

    phone = record.client_phone
    if "client_phone" not in skip:
        digits = re.sub(r"\D", "", phone or "")
        if phone and not any(digits and (p.endswith(digits) or digits.endswith(p)) for p in _phones(text)):
            flag("client_phone", f"\"{phone}\" does not match any phone number in the intake.")
        elif not phone and any(len(p) >= 10 for p in _phones(text)):
            flag("client_phone", "The intake contains a phone number but none was extracted.")

    # Names and places are copied verbatim per the extraction prompt, so every
    # word of the value must appear in the intake (titles/legal suffixes aside).
    for field in ("client_name", "opposing_party", "jurisdiction"):
        value = getattr(record, field)
        missing = [w for w in _normalize(value or "").split() if w not in words]
        if missing:
            flag(field, f"\"{value}\" contains words not in the intake: {', '.join(missing)}.")

    if record.client_name and record.opposing_party and \
            similarity(record.client_name, record.opposing_party) >= STRONG_MATCH:
        flag("opposing_party", "Client and opposing party are the same name; the conflict screen cannot check both sides.")

    # The conflict agent's verdict must be for the names actually on the record.
    if conflict is not None and conflict.status != check_conflicts(record.client_name, record.opposing_party).status:
        flag("conflict", "The conflict verdict does not match the names on the record.")
    return flags


# --- agents (graph nodes) ----------------------------------------------------


def extraction_agent(state: State) -> State:
    feedback = ""
    if state.get("flags"):
        feedback = EXTRACTION_REVIEW_FEEDBACK.format(
            flags="\n".join(f"- {f['field']}: {f['reason']}" for f in state["flags"]))
    record = llm._reconcile_missing_fields(llm.extract_fields(state["text"], feedback))
    memory = recall(record.client_name)
    filled, sources = apply_recall(record, memory)
    return {"record": record, "memory": memory, "recalled_fields": filled,
            "recalled_from": sources, "attempts": state.get("attempts", 0) + 1}


def conflict_agent(state: State) -> State:
    r = state["record"]
    return {"conflict": check_conflicts(r.client_name, r.opposing_party)}


def reviewer_agent(state: State) -> State:
    return {"flags": review(state["text"], state["record"], state["conflict"],
                            state.get("recalled_fields", []))}


def draft_agent(state: State) -> State:
    return {"reply": llm.draft_reply(state["record"])}


def route_after_review(state: State) -> str:
    if state["flags"] and state["attempts"] < MAX_EXTRACTIONS:
        return "extraction"
    return "draft"


_graph = StateGraph(State)
_graph.add_node("extraction", extraction_agent)
_graph.add_node("conflict", conflict_agent)
_graph.add_node("reviewer", reviewer_agent)
_graph.add_node("draft", draft_agent)
_graph.set_entry_point("extraction")
_graph.add_edge("extraction", "conflict")
_graph.add_edge("conflict", "reviewer")
_graph.add_conditional_edges("reviewer", route_after_review, ["extraction", "draft"])
_graph.add_edge("draft", END)  # END = awaiting human approval; nothing saved
GRAPH = _graph.compile()


def run(text: str) -> State:
    return GRAPH.invoke({"text": text})


def process(text: str) -> CRMRecord:
    """Run the graph and return a reviewable record. Persists nothing."""
    s = run(text)
    return CRMRecord(
        **s["record"].model_dump(),
        intake_id=f"LF-{uuid.uuid4().hex[:8]}",
        received_at=datetime.now(timezone.utc).isoformat(),
        status="needs_review",  # approval gate: nothing is "approved" yet
        draft_reply=s["reply"],
        conflict=s["conflict"],
        review_flags=s["flags"],
        recalled_fields=s["recalled_fields"],
        recalled_from=s["recalled_from"],
    )
