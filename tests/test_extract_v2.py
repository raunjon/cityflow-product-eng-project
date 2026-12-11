"""Task B (docs/fixes-plan.md): extract/v2. F5 (ongoing includes recurring exposure to risk), F6
(recurring_issue separated from references_prior_contact; both extend the related-ticket window),
journey_date_reference, and backward compatibility with extract/v1 recordings.
The model itself can't be unit-tested: these check the contract, the validator and the rules."""
from __future__ import annotations

import json
from datetime import timedelta

from cityflo_triage import recordings
from cityflo_triage.claude_client import ReplayExtractor, fingerprint
from cityflo_triage.domain import Intent, Priority
from cityflo_triage.extraction import (FACTS_BY_VERSION, FACT_DEFINITIONS, FLAG_FACTS, OUTPUT_SCHEMA,
                                       PROMPT_VERSION, SYSTEM_PROMPT, validate)
from cityflo_triage.related import UncertainJudge
from cityflo_triage.triage import triage_all, view_of
from tests.helpers import ScriptedExtractor, make_ticket, output

V1_FACTS = FACTS_BY_VERSION["extract/v1"]


def v1_output(**kw) -> dict:
    """The exact shape extract/v1 recordings have: no recurring_issue, booking_date_reference."""
    o = output(**kw)
    o["facts"] = {f: o["facts"][f] for f in V1_FACTS}
    o["booking_date_reference"] = o.pop("journey_date_reference")
    return o


# --- the contract ---------------------------------------------------------------------------

def test_v2_is_the_current_version_and_adds_only_recurring_issue():
    assert PROMPT_VERSION == "extract/v2"
    assert set(FLAG_FACTS) - set(V1_FACTS) == {"recurring_issue"} and set(V1_FACTS) <= set(FLAG_FACTS)
    assert "recurring_issue" in OUTPUT_SCHEMA["properties"]["facts"]["required"]
    assert "journey_date_reference" in OUTPUT_SCHEMA["required"]
    assert "booking_date_reference" not in OUTPUT_SCHEMA["properties"]


def test_definitions_separate_contact_from_recurrence_and_widen_ongoing():
    prior, recurring, ongoing = (FACT_DEFINITIONS[k] for k in ("references_prior_contact", "recurring_issue", "ongoing"))
    assert "support" in prior and "recurring" not in prior
    assert "happened before" in recurring
    assert "recurring exposure" in ongoing and "even if" in ongoing
    for text in (prior, recurring, ongoing):
        assert text in SYSTEM_PROMPT
    assert "journey_date_reference" in SYSTEM_PROMPT and "yesterday" in SYSTEM_PROMPT


# --- F6: both facts, separately, and both extend the window ----------------------------------

def _pair(later_facts):
    early = make_ticket("TCK-T-1", body="The bus skipped my stop.", rider="R-1")
    late = make_ticket("TCK-T-2", body="It skipped my stop again. I wrote to you about this already.", rider="R-1",
                       minutes=60 * 24 * 5)  # 5 days later: outside the 72 h window unless extended
    outs = {early.ticket_id: output(intent_quote="The bus skipped my stop."),
            late.ticket_id: output(intent_quote="It skipped my stop again.", facts=later_facts)}
    res = triage_all([early, late], ScriptedExtractor(outs), judge=UncertainJudge())
    return {o.ticket.ticket_id: o for o in res}


def test_recurring_issue_without_prior_contact():
    o = _pair({"recurring_issue": "skipped my stop again"})["TCK-T-2"]
    assert o.validated.has("recurring_issue") and not o.validated.has("references_prior_contact")
    assert o.links, "a recurring issue extends the related-ticket window"


def test_prior_contact_without_recurring_issue():
    o = _pair({"references_prior_contact": "I wrote to you about this already."})["TCK-T-2"]
    assert o.validated.has("references_prior_contact") and not o.validated.has("recurring_issue")
    assert o.links


def test_both_and_neither():
    both = _pair({"recurring_issue": "skipped my stop again",
                  "references_prior_contact": "I wrote to you about this already."})["TCK-T-2"]
    assert both.validated.has("recurring_issue") and both.validated.has("references_prior_contact") and both.links
    neither = _pair({})["TCK-T-2"]
    assert not neither.links, "without either fact (or ongoing) the 72 h window applies"


def test_recurring_issue_alone_never_changes_priority():
    t = make_ticket(body="The AC is weak again, second time this week.")
    v = validate(t, output(intent_quote="The AC is weak again", facts={"recurring_issue": "second time this week"}))
    res = triage_all([t], ScriptedExtractor({t.ticket_id: output(intent_quote="The AC is weak again",
                                                             facts={"recurring_issue": "second time this week"})}))
    assert v.complete and res[0].final.priority is Priority.P3


# --- F5: ongoing as recurring exposure keeps P1 ordering semantics ---------------------------

def test_recurring_exposure_marked_ongoing_orders_first_within_p1():
    body = "My son takes this bus alone every morning and the driver left him at the wrong stop today."
    t = make_ticket(body=body)
    o = triage_all([t], ScriptedExtractor({t.ticket_id: output(
        intent_quote="the driver left him at the wrong stop today",
        facts={"minor_involved": "My son", "ongoing": "takes this bus alone every morning"})}))[0]
    assert o.final.priority is Priority.P1 and o.final.ongoing


# --- journey_date_reference and backward compatibility --------------------------------------

def test_v2_journey_date_is_read():
    t = make_ticket(body="I left my umbrella on the bus yesterday.")
    v = validate(t, output(intent="lost_item", intent_quote="I left my umbrella", booking_date="yesterday",
                           booking_quote="yesterday"))
    assert v.journey_date_reference == "yesterday" and v.booking_date_reference == "yesterday"


def test_v1_recordings_validate_completely_without_recurring_issue():
    t = make_ticket(body="Is my booking for tomorrow confirmed?")
    v = validate(t, v1_output(intent="booking_status_query", intent_quote="Is my booking for tomorrow confirmed?",
                              booking_date="tomorrow", booking_quote="tomorrow"), "extract/v1")
    assert v.complete, v.problems
    assert v.booking_date_reference == "tomorrow" and not v.has("recurring_issue")


def test_a_v2_output_missing_recurring_issue_is_incomplete():
    t = make_ticket(body="The AC was weak today.")
    o = output(intent_quote="The AC was weak today.")
    del o["facts"]["recurring_issue"]
    assert not validate(t, o).complete


def test_booking_status_automation_works_from_both_versions():
    from cityflo_triage.automation.handlers import resolve_date
    t = make_ticket(body="Is my booking for tomorrow confirmed?")
    for parsed, version in ((v1_output(intent="booking_status_query", intent_quote="Is my booking for tomorrow confirmed?",
                                       booking_date="tomorrow", booking_quote="tomorrow"), "extract/v1"),
                            (output(intent="booking_status_query", intent_quote="Is my booking for tomorrow confirmed?",
                                    booking_date="tomorrow", booking_quote="tomorrow"), "extract/v2")):
        v = validate(t, parsed, version)
        assert v.intent is Intent.BOOKING_STATUS_QUERY
        assert resolve_date(v.booking_date_reference, t.created_at) == (t.created_at + timedelta(days=1)).date()


def test_baseline_v1_recordings_replay_through_the_v1_reader(tmp_path):
    t = make_ticket(body="Is my booking for tomorrow confirmed?")
    rec = {"ticket_id": t.ticket_id, "ticket_fingerprint": fingerprint(t), "status": "OK", "model": "m",
           "prompt_version": "extract/v1", "raw_output": "{}", "error": None,
           "parsed": v1_output(intent="booking_status_query", intent_quote="Is my booking for tomorrow confirmed?",
                               booking_date="tomorrow", booking_quote="tomorrow")}
    p = recordings.paths(tmp_path, extract="extract/v1", claims="claims/v1")["extractions"]
    p.write_text(json.dumps(rec) + "\n")
    v1 = triage_all([t], ReplayExtractor(p, "extract/v1"))[0]
    assert v1.validated.complete and view_of(v1).booking_date_reference == "tomorrow"
    v2_reader = triage_all([t], ReplayExtractor(p))[0]  # a v2 reader never reuses a v1 reading
    assert v2_reader.final.priority is Priority.UNASSESSED


def test_pipeline_replays_the_frozen_baseline_by_version(tmp_path, monkeypatch):
    from cityflo_triage import pipeline
    from cityflo_triage.pipeline import Mode, run
    from tests.test_workspace import write_dataset
    import pytest
    data = tmp_path / "data"
    write_dataset(data, {"TCK-T-1": "Is my booking for tomorrow confirmed?"})
    # Hermetic: no key from the shell or from a developer's .env; the version is refused regardless.
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(pipeline, "load_dotenv", lambda *a, **k: None)
    with pytest.raises(ValueError):
        run(Mode.LIVE, data, tmp_path / "runs", extract_version="extract/v1")
    with pytest.raises(ValueError):
        run(Mode.LIVE, data, tmp_path / "runs", claims_version="claims/v1")
    res = run(Mode.REPLAY, data, tmp_path / "runs", extract_version="extract/v1", claims_version="claims/v1")
    started = json.loads((tmp_path / "runs" / "audit" / f"{res.run_id}.jsonl").read_text().splitlines()[0])
    assert started["payload"]["prompt_versions"] == {"extract": "extract/v1", "claims": "claims/v1"}
