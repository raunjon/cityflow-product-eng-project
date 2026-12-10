"""U5: refund reconciliation panel and decision controls. Synthetic tickets and hand-built outcomes."""
from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from cityflo_triage.audit import EventKind, read_log
from cityflo_triage.domain import Priority
from cityflo_triage.extraction import ExtractionStatus
from cityflo_triage.pipeline import Mode, run
from cityflo_triage.refunds import RefundAssessment
from cityflo_triage.refunds.claims import Claim, ClaimRecord, ClaimSet, ClaimType
from cityflo_triage.refunds.reconcile import BookingEntry, ClaimOutcome, Flag, FlagNote, Outcome, Verification
from cityflo_triage.web import create_app
from cityflo_triage.workspace import Workspace
from tests.test_claims_alerts import FakeClock
from tests.test_workspace import SAFETY, write_dataset

BODIES = {
    "TCK-F-1": "Bus was 20 min late, refund ₹150 please.",
    "TCK-F-2": f"{SAFETY} Also refund my fare.",
    "TCK-F-3": "The AC was weak.",
}
EVIDENCE = {"fare_inr": 150.0, "scheduled_pickup": "2026-06-09T08:00:00+05:30",
            "actual_pickup": "2026-06-09T08:20:00+05:30", "boarding_scan": "Y",
            "invalidated_fields": ["boarding_scan"], "pickup_deviation_min": 20.0}
CASES = {  # outcome → (reason, clause, verification, amount, other failures)
    Outcome.ROUTE_TO_FINANCE: ("payment dispute: DOUBLE_CHARGE", None, None, None, ()),
    Outcome.NEEDS_HUMAN_VERIFICATION: ("SCANNER_OVERLAP on actual_pickup", None, Verification.EVIDENCE_UNRELIABLE,
                                       None, ()),
    Outcome.RECORDS_CONTRADICT_CLAIM: ("actual pickup recorded (+1 min), scan Y", None, Verification.CONTRADICTED,
                                       None, ("LATE_PICKUP: +20 min",)),
    Outcome.OUT_OF_POLICY_SCOPE: ("no v0 clause for OVERCROWDING", None, Verification.UNVERIFIABLE, None, ()),
    Outcome.CRITERIA_NOT_MET: ("pickup +14 min, below 15", "LATE_PICKUP", Verification.SUPPORTED, None, ()),
    Outcome.CRITERIA_MET_AMOUNT_TO_AGENT: ("pickup +20 min", "LATE_PICKUP", Verification.SUPPORTED, None, ()),
    Outcome.RECOMMEND_APPROVE: ("pickup +20 min; 150 ≤ fare 150", "LATE_PICKUP", Verification.SUPPORTED, 150.0, ()),
}


@pytest.fixture
def ws(tmp_path):
    data = tmp_path / "data"
    write_dataset(data, BODIES)
    with Workspace(run(Mode.OFFLINE, data_dir=data, runs_dir=tmp_path / "runs"), tmp_path / "a.jsonl",
                   FakeClock()) as w:
        yield w


def assessment(tid, outcome, booking="BK-90001", status="ACTIVE", trigger="first ticket on booking"):
    reason, clause, ver, amount, others = CASES[outcome]
    claim = Claim(ClaimType.LATE_PICKUP, "Bus was 20 min late, refund <b>₹150</b>", 150.0, "quoted in text")
    o = ClaimOutcome(tid, claim, outcome, reason, clause, ver, amount, others, dict(EVIDENCE),
                     (FlagNote(Flag.FIELD_BLANK, ("boarding_scan",), "trips.csv:2"),), "refund-policy/v0")
    return RefundAssessment(tid, "ticket has booking_ref",
                            ClaimRecord(tid, ExtractionStatus.OK, "scripted", "claims/v1"),
                            ClaimSet((claim,), booking, "ticket.booking_ref", False), [o],
                            BookingEntry(tid, [o], status, trigger))


def put(ws, a):
    ws.run.refunds[a.ticket_id] = a


def page(c, tid):
    r = c.get(f"/tickets/{tid}")
    assert r.status_code == 200
    return r.text


def section(html, slot):
    start = html.index(f'data-slot="{slot}"')
    return html[start:html.index("</section>", start)]


def client(ws, name=None):
    c = TestClient(create_app(ws), follow_redirects=False)
    if name:
        c.cookies.set("agent", name)
    return c


# --- the seven outcomes ------------------------------------------------------------------------

@pytest.mark.parametrize("outcome", list(Outcome))
def test_every_outcome_renders_with_its_evidence_and_never_a_rejection(ws, outcome):
    put(ws, assessment("TCK-F-1", outcome))
    html = section(page(client(ws), "TCK-F-1"), "refund")
    article = html[html.index("<article"):html.index("</article>")]
    reason = CASES[outcome][0]
    assert f'data-outcome="{outcome.value}"' in article and reason.replace("≤", "≤") in article
    assert "&lt;b&gt;₹150&lt;/b&gt;" in article and "<b>₹150</b>" not in article  # rider quote escaped
    assert "Evidence used" in article and "unreliable" in article  # invalidated field marked
    assert "FIELD_BLANK" in article
    outside_form = html.split('<form class="decide"')[0].lower()
    assert not re.search(r"\b(reject|deny|denied|decline)", outside_form.replace("not a rejection", ""))
    if outcome is Outcome.RECOMMEND_APPROVE:
        assert "Recommend approve</strong> ₹150" in article
    if outcome is Outcome.RECORDS_CONTRADICT_CLAIM:
        assert "LATE_PICKUP: +20 min" in article and "not applied automatically" in article


@pytest.mark.parametrize("outcome", [Outcome.CRITERIA_NOT_MET, Outcome.RECORDS_CONTRADICT_CLAIM])
def test_no_recommendation_outcomes_say_so(ws, outcome):
    put(ws, assessment("TCK-F-1", outcome))
    article = section(page(client(ws), "TCK-F-1"), "refund")
    assert "No recommendation — evidence shown." in article and 'class="outcome outcome-none"' in article


# --- safety first ------------------------------------------------------------------------------

def test_the_safety_tier_renders_above_the_refund_outcome(ws):
    assert ws.state("TCK-F-2").priority is Priority.P1
    put(ws, assessment("TCK-F-2", Outcome.RECOMMEND_APPROVE))
    html = page(client(ws), "TCK-F-2")
    refund = section(html, "refund")
    assert refund.index("data-safety-tier") < refund.index("<article")
    assert "handle the safety issue first" in refund and 'prio-p1">P1</strong>' in refund
    assert html.index('data-slot="message"') < html.index('data-slot="refund"')  # safety panels come first
    put(ws, assessment("TCK-F-1", Outcome.RECOMMEND_APPROVE))
    assert ws.state("TCK-F-1").priority is Priority.UNASSESSED  # offline: no model, handled as possible P1
    assert "handle the safety issue first" in section(page(client(ws), "TCK-F-1"), "refund")
    ws.change_priority("TCK-F-1", "lead.a", Priority.P3.value, "no_safety_issue", "read it: a late bus")
    refund = section(page(client(ws), "TCK-F-1"), "refund")
    assert "handle the safety issue first" not in refund and 'prio-p3">P3</strong>' in refund


# --- booking history ---------------------------------------------------------------------------

def test_booking_history_shows_superseded_and_linked_entries(ws):
    put(ws, assessment("TCK-F-1", Outcome.NEEDS_HUMAN_VERIFICATION, status="SUPERSEDED"))
    put(ws, assessment("TCK-F-2", Outcome.RECOMMEND_APPROVE, trigger="new evidence"))
    put(ws, assessment("TCK-F-3", Outcome.RECOMMEND_APPROVE, status="LINKED_NO_NEW_EVIDENCE",
                       trigger="same evidence as TCK-F-2"))
    html = section(page(client(ws), "TCK-F-3"), "refund")
    hist = html[html.index("Booking BK-90001: history"):]
    for row in ('class="hist-superseded"', 'class="hist-active"', 'class="hist-linked_no_new_evidence this"'):
        assert row in hist, row
    assert "same evidence as TCK-F-2" in hist and '<a href="/tickets/TCK-F-1">' in hist
    assert "TCK-F-3 (this ticket)" in hist


def test_no_history_for_a_lone_booking_and_no_panel_without_reconciliation(ws):
    put(ws, assessment("TCK-F-1", Outcome.RECOMMEND_APPROVE))
    ws.run.refunds.pop("TCK-F-2")  # the only other ticket on this booking
    assert "history" not in section(page(client(ws), "TCK-F-1"), "refund")
    ws.run.refunds.pop("TCK-F-3", None)
    html = section(page(client(ws), "TCK-F-3"), "refund")
    assert "No refund reconciliation" in html and "<form" not in html


# --- decisions ---------------------------------------------------------------------------------

def test_a_decision_without_a_reason_is_refused(ws):
    put(ws, assessment("TCK-F-1", Outcome.RECOMMEND_APPROVE))
    c = client(ws, "priya.s")
    for reason in ("", "   "):
        r = c.post("/tickets/TCK-F-1/refund", data={"decision": "approve", "amount": "150", "reason": reason})
        assert r.status_code == 400 and "needs a reason" in r.text
    assert c.post("/tickets/TCK-F-1/refund", data={"decision": "reject", "reason": "x"}).status_code == 400
    assert c.post("/tickets/TCK-F-1/refund", data={"decision": "approve", "amount": "lots", "reason": "x"}
                  ).status_code == 400
    assert c.post("/tickets/TCK-F-1/refund", data={"decision": "approve", "amount": "-5", "reason": "x"}
                  ).status_code == 400
    assert client(ws).post("/tickets/TCK-F-1/refund", data={"decision": "approve", "reason": "x"}).status_code == 403
    assert not [r for r in read_log(ws.actions_path) if r["kind"] == EventKind.REFUND_DECIDED.value]


def test_an_amount_above_the_fare_is_warned_about_then_allowed(ws):
    put(ws, assessment("TCK-F-1", Outcome.RECOMMEND_APPROVE))
    c = client(ws, "priya.s")
    form = {"decision": "approve", "amount": "200", "reason": "fare plus taxi <i>costs</i>"}
    r = c.post("/tickets/TCK-F-1/refund", data=form)
    assert r.status_code == 200 and "above the verified fare of ₹150" in r.text
    assert "fare plus taxi &lt;i&gt;costs&lt;/i&gt;" in r.text
    assert not [x for x in read_log(ws.actions_path) if x["kind"] == EventKind.REFUND_DECIDED.value]
    r = c.post("/tickets/TCK-F-1/refund", data={**form, "confirm_above_fare": "yes"})
    assert r.status_code == 303
    rec = [x for x in read_log(ws.actions_path) if x["kind"] == EventKind.REFUND_DECIDED.value][-1]
    assert (rec["actor"], rec["payload"]["amount_inr"], rec["payload"]["above_fare"]) == ("priya.s", 200.0, True)


def test_a_decision_within_the_fare_is_recorded_directly(ws):
    put(ws, assessment("TCK-F-1", Outcome.CRITERIA_NOT_MET))
    r = client(ws, "priya.s").post("/tickets/TCK-F-1/refund",
                                   data={"decision": "deny", "amount": "", "reason": "14 min, rider agreed"})
    assert r.status_code == 303
    rec = [x for x in read_log(ws.actions_path) if x["kind"] == EventKind.REFUND_DECIDED.value][-1]
    assert rec["payload"]["decision"] == "deny" and rec["payload"]["amount_inr"] is None


def test_decisions_appear_in_the_timeline_and_on_the_panel(ws):
    put(ws, assessment("TCK-F-1", Outcome.RECOMMEND_APPROVE))
    ws.clock.advance(minutes=3)
    client(ws, "priya.s").post("/tickets/TCK-F-1/refund", data={"decision": "approve", "amount": "150",
                                                                "reason": "late, verified"})
    entry = [e for e in ws.state("TCK-F-1").timeline if e["kind"] == EventKind.REFUND_DECIDED.value][-1]
    assert (entry["actor"], entry["at"], entry["payload"]["decision"]) == ("priya.s", ws.clock.now().isoformat(),
                                                                            "approve")
    html = section(page(client(ws), "TCK-F-1"), "refund")
    assert "<strong>approve</strong> ₹150" in html and "by priya.s" in html and "late, verified" in html
    local = ws.clock.now().astimezone(ws.config.tz).strftime("%Y-%m-%d %H:%M")
    assert f"by priya.s at <time>{local}</time>" in html


def test_a_decision_made_on_older_evidence_is_marked_stale(ws):
    put(ws, assessment("TCK-F-1", Outcome.RECOMMEND_APPROVE))
    client(ws, "priya.s").post("/tickets/TCK-F-1/refund", data={"decision": "approve", "reason": "ok"})
    put(ws, assessment("TCK-F-1", Outcome.NEEDS_HUMAN_VERIFICATION))  # the evidence has since changed
    assert "stale: refund evidence changed since this decision" in section(page(client(ws), "TCK-F-1"), "refund")


def test_the_form_is_disabled_without_a_name(ws):
    put(ws, assessment("TCK-F-1", Outcome.RECOMMEND_APPROVE))
    assert '<fieldset disabled title="Enter your name first">' in section(page(client(ws), "TCK-F-1"), "refund")
    assert "<fieldset >" in section(page(client(ws, "priya.s"), "TCK-F-1"), "refund")


# --- review round 1: a fare the reconciliation marked unreliable is never a "verified fare" ------

def unreliable_fare(ws, tid="TCK-F-1"):
    """Duplicate trip rows disagree on the fare: the first row's value stays in the summary, but
    reconciliation lists fare_inr as invalidated."""
    a = assessment(tid, Outcome.NEEDS_HUMAN_VERIFICATION)
    a.outcomes[0].evidence_summary["invalidated_fields"] = ["boarding_scan", "fare_inr"]
    put(ws, a)


def test_an_unreliable_fare_is_not_shown_as_verified(ws):
    unreliable_fare(ws)
    html = section(page(client(ws, "priya.s"), "TCK-F-1"), "refund")
    form = html[html.index('<form class="decide"'):]
    assert "verified fare" not in form and "fare 150" not in form
    assert "fare is unreliable" in form


def test_an_unreliable_fare_triggers_no_above_fare_check_and_is_recorded_as_unknown(ws):
    unreliable_fare(ws)
    r = client(ws, "priya.s").post("/tickets/TCK-F-1/refund",
                                   data={"decision": "approve", "amount": "200", "reason": "rows disagree; checked"})
    assert r.status_code == 303  # no confirmation screen against an untrusted fare
    rec = [x for x in read_log(ws.actions_path) if x["kind"] == EventKind.REFUND_DECIDED.value][-1]
    assert rec["payload"]["above_fare"] is None  # not compared, rather than "not above"
    assert "fare unreliable: not compared" in section(page(client(ws), "TCK-F-1"), "refund")


def test_the_workspace_never_compares_against_an_unreliable_fare(ws):
    unreliable_fare(ws)
    rec = ws.decide_refund("TCK-F-1", "priya.s", "approve", "checked by phone", 999.0)
    assert rec["payload"]["above_fare"] is None
    put(ws, assessment("TCK-F-1", Outcome.RECOMMEND_APPROVE))  # a reliable fare is still compared
    assert ws.decide_refund("TCK-F-1", "priya.s", "approve", "ok", 999.0)["payload"]["above_fare"] is True
