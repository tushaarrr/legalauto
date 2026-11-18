"""Checks for the agent graph, matter memory and conversation memory.

Usage (from backend/):
    python -m scripts.test_agents

No network, no API key: the two LLM calls are stubbed, everything else is real.
Writes to a throwaway CSV.
"""

from __future__ import annotations

import os
import tempfile
from types import SimpleNamespace

os.environ["STORAGE_BACKEND"] = "csv"
os.environ["CRM_CSV_PATH"] = os.path.join(tempfile.mkdtemp(), "crm.csv")

from app import agents, llm, storage  # noqa: E402
from app.conflicts import check_conflicts  # noqa: E402
from app.main import approve  # noqa: E402
from app.memory import recall  # noqa: E402
from app.schema import CRMRecord, ExtractedRecord  # noqa: E402

TEXT = ("Hi, I'm Katherine Hall (kate.hall@example.com, 415-555-0101). My landlord "
        "Brightwater Homes LLC in Oakland, California is withholding my deposit.")


def rec(**kw) -> ExtractedRecord:
    base = dict(client_name="Katherine Hall", client_email="kate.hall@example.com",
                client_phone="415-555-0101", opposing_party="Brightwater Homes LLC",
                matter_type="Real Estate", jurisdiction="Oakland, California",
                summary="Deposit dispute.", matter_type_confidence="high")
    return ExtractedRecord(**{**base, **kw})


def fields(flags) -> set[str]:
    return {f["field"] for f in flags}


def test_reviewer() -> None:
    good = rec()
    ok = check_conflicts(good.client_name, good.opposing_party)
    assert agents.review(TEXT, good, ok) == [], agents.review(TEXT, good, ok)
    assert fields(agents.review(TEXT, rec(client_email="kate.hal@example.com"), ok)) == {"client_email"}
    assert fields(agents.review(TEXT, rec(client_email=None), ok)) == {"client_email"}
    assert fields(agents.review(TEXT, rec(client_phone="415-555-0110"), ok)) == {"client_phone"}
    assert fields(agents.review(TEXT, rec(client_phone=None), ok)) == {"client_phone"}
    assert fields(agents.review(TEXT, rec(jurisdiction="Oakland, Nevada"), ok)) == {"jurisdiction"}
    assert "client_name" in fields(agents.review(TEXT, rec(client_name="Katherine Hill"), ok))
    same = rec(opposing_party="Katherine Hall")
    assert "opposing_party" in fields(agents.review(TEXT, same, check_conflicts(same.client_name, same.opposing_party)))
    stale = ok.model_copy(update={"status": "CONFLICT" if ok.status != "CONFLICT" else "CLEAR"})
    assert fields(agents.review(TEXT, good, stale)) == {"conflict"}
    # A field filled from memory is not in this intake's text by design.
    assert agents.review("I'm Katherine Hall, landlord Brightwater Homes LLC in Oakland, California.",
                         good, ok, skip=["client_email", "client_phone"]) == []


def test_conflict_agent() -> None:
    r = rec(opposing_party="Elizabeth Stein")
    out = agents.conflict_agent({"record": r})["conflict"]
    assert out == check_conflicts(r.client_name, r.opposing_party)


def _approved(intake_id: str, **kw) -> None:
    r = rec(**kw)
    approve(CRMRecord(**r.model_dump(), intake_id=intake_id, received_at="2026-01-01",
                      draft_reply="", conflict=None))


def test_memory_and_extraction_agent() -> None:
    _approved("LF-mem00001")
    _approved("LF-mem00002", client_name="Omar Haddad", client_email="omar@example.com")
    # Retrieval: same client under a nickname is found; a different client is not.
    assert [m["intake_id"] for m in recall("Kate Hall")] == ["LF-mem00001"]
    assert recall("Priya Menon") == [] and recall(None) == []

    second = rec(client_email=None, client_phone=None, missing_fields=["client_email", "client_phone"])
    llm.extract_fields = lambda text, feedback="": second.model_copy(deep=True)
    out = agents.extraction_agent({"text": "Katherine Hall again, new lease issue in Oakland, California."})
    r = out["record"]
    assert r.client_email == "kate.hall@example.com" and r.client_phone == "415-555-0101"
    assert out["recalled_fields"] == ["client_email", "client_phone"]
    assert out["recalled_from"] == ["LF-mem00001"]
    assert "client_email" not in r.missing_fields and "client_phone" not in r.missing_fields
    # Matter-level facts are never recalled: jurisdiction stays missing.
    llm.extract_fields = lambda text, feedback="": rec(jurisdiction=None, client_email=None)
    r = agents.extraction_agent({"text": "x"})["record"]
    assert r.jurisdiction is None and "jurisdiction" in r.missing_fields


def test_orchestrator_retry_and_gate() -> None:
    calls: list[str] = []

    def extract(text, feedback=""):
        calls.append(feedback)
        return rec(client_email="kate.hal@example.com") if len(calls) == 1 else rec()

    llm.extract_fields = extract
    llm.draft_reply = lambda record: "Thanks."
    saves = []
    storage.save_record = lambda *a: saves.append(a)  # must never be reached
    before = open(os.environ["CRM_CSV_PATH"]).read()

    s = agents.run(TEXT)
    assert s["attempts"] == 2 and s["flags"] == [], s
    assert calls[0] == "" and "client_email" in calls[1]  # flags fed back on retry

    calls.clear()
    llm.extract_fields = lambda text, feedback="": calls.append(1) or rec(client_email="x@nowhere.com")
    s = agents.run(TEXT)
    assert len(calls) == 2, "retries exactly once, then stops"
    assert fields(s["flags"]) == {"client_email"}  # surfaced to the human, not dropped

    out = agents.process(TEXT)
    assert out.status == "needs_review" and out.review_flags
    assert saves == [] and open(os.environ["CRM_CSV_PATH"]).read() == before, "graph wrote before approval"


def test_conversation_memory() -> None:
    sent = {}

    def create(**kw):
        sent.update(kw)
        return SimpleNamespace(choices=[SimpleNamespace(
            message=SimpleNamespace(content="Oakland, California.", refusal=None), finish_reason="stop")])

    llm._client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    history = [{"role": "user", "content": "Who is the landlord?"},
               {"role": "assistant", "content": "Brightwater Homes LLC."}]
    ans = llm.answer_question(rec().model_dump(), recall("Katherine Hall"), history, "Where are they based?")
    msgs = sent["messages"]
    assert ans == "Oakland, California."
    assert msgs[2:4] == history and msgs[-1]["content"] == "Where are they based?"
    assert "LF-mem00001" in msgs[1]["content"]  # matter memory is in context


if __name__ == "__main__":
    for t in (test_reviewer, test_conflict_agent, test_memory_and_extraction_agent,
              test_orchestrator_retry_and_gate, test_conversation_memory):
        t()
        print(f"ok — {t.__name__}")
