"""U0.1: persistent agent state and the tamper-evident actions log. Synthetic data only."""
from __future__ import annotations

import json

import pytest

from cityflo_triage.audit import AuditError, AuditLog, EventKind, read_log
from cityflo_triage.domain import Priority
from cityflo_triage.pipeline import Mode, run
from cityflo_triage.workspace import Delivery, Workspace
from tests.test_audit import TRIP_HEADER

SAFETY = "Someone touched me on the bus."


def write_dataset(d, bodies, trips=""):
    d.mkdir(exist_ok=True)
    rows = [{"ticket_id": tid, "channel": "app", "created_at": "2026-06-10T09:00:00+05:30", "rider_id": "R-9001",
             "rider_name": "Test Rider", "contact": "x@example.test", "subject": "", "body": b,
             **({"booking_ref": "BK-90001"} if "refund" in b.lower() else {})}
            for tid, b in bodies.items()]
    (d / "tickets.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    (d / "trips.csv").write_text(TRIP_HEADER + "\n" + trips)


@pytest.fixture
def env(tmp_path):
    data = tmp_path / "data"
    write_dataset(data, {"TCK-S-1": "The AC was weak.", "TCK-S-2": SAFETY})
    runs = tmp_path / "runs"
    actions = tmp_path / "state" / "actions.jsonl"
    opened = []

    def start():  # a restart: the previous server's Workspace is closed first (one writer per log)
        if opened:
            opened[-1].close()
        opened.append(Workspace(run(Mode.OFFLINE, data_dir=data, runs_dir=runs), actions))
        return opened[-1]
    yield start, data, actions
    for w in opened:
        w.close()


def test_actions_survive_a_rerun_and_restart(env):
    start, _, actions = env
    w = start()
    w.acknowledge("TCK-S-2", "agent.a")
    w.add_note("TCK-S-1", "agent.a", "called the rider")
    restarted = start()  # new run, new assessment log, same actions log
    assert restarted.run.run_id != w.run.run_id
    s2, s1 = restarted.state("TCK-S-2"), restarted.state("TCK-S-1")
    assert s2.acknowledged_by == "agent.a"
    assert [n.payload["text"] for n in s1.notes] == ["called the rider"]
    assert s1.notes[0].run_id == w.run.run_id and not s1.notes[0].stale


def test_override_changes_projection_never_the_assessment(env):
    start, _, _ = env
    w = start()
    before = read_log(w.run.audit_path)
    w.change_priority("TCK-S-1", "agent.a", "P1")  # raising needs no reason
    s = w.state("TCK-S-1")
    assert s.priority is Priority.P1 and s.assessed_priority is Priority.UNASSESSED and s.overridden
    assert read_log(w.run.audit_path) == before  # assessment log untouched
    rec = w.change_priority("TCK-S-1", "agent.b", "P3", reason_code="no_safety_issue")
    assert rec["payload"]["from"] == "P1"  # taken from current state, not from the caller
    assert w.state("TCK-S-1").priority is Priority.P3


def test_override_rules(env):
    start, _, _ = env
    w = start()
    with pytest.raises(AuditError):  # lowering needs a reason code
        w.change_priority("TCK-S-2", "agent.a", "P3")
    with pytest.raises(AuditError):
        w.change_priority("TCK-S-2", "agent.a", "P1")  # already P1
    with pytest.raises(AuditError):
        w.change_priority("TCK-S-2", "agent.a", "P0")
    with pytest.raises(AuditError):
        w.change_priority("TCK-NOPE", "agent.a", "P1")
    with pytest.raises(AuditError):
        w.add_note("TCK-S-1", "  ", "text")  # no actor
    with pytest.raises(AuditError):
        w.acknowledge("TCK-S-1", "agent.a")  # not P1


def test_acknowledge_once(env):
    start, _, _ = env
    w = start()
    w.acknowledge("TCK-S-2", "agent.a")
    with pytest.raises(AuditError):
        w.acknowledge("TCK-S-2", "agent.b")


def test_action_on_changed_ticket_is_marked_stale(env, tmp_path):
    start, data, _ = env
    w = start()
    w.add_note("TCK-S-1", "agent.a", "looked at it")
    write_dataset(data, {"TCK-S-1": "The AC was weak. Update: also the seat was broken.", "TCK-S-2": SAFETY})
    note = start().state("TCK-S-1").notes[0]
    assert note.stale and note.run_id == w.run.run_id


def test_edited_or_deleted_action_is_detected(env):
    start, _, actions = env
    w = start()
    w.add_note("TCK-S-1", "agent.a", "first")
    w.add_note("TCK-S-1", "agent.a", "second")
    w.add_note("TCK-S-1", "agent.a", "third")
    assert w.integrity()["actions"][0]
    lines = actions.read_text().splitlines()
    rec = json.loads(lines[1])
    rec["payload"]["text"] = "edited"
    actions.write_text("\n".join([lines[0], json.dumps(rec), lines[2]]) + "\n")
    ok, msg = w.integrity()["actions"]
    assert not ok and "content changed" in msg
    actions.write_text("\n".join([lines[0], lines[2]]) + "\n")
    ok, msg = w.integrity()["actions"]
    assert not ok and "broken link" in msg


def test_timeline_has_system_and_human_events_in_order(env):
    start, _, _ = env
    w = start()
    w.acknowledge("TCK-S-2", "agent.a")
    w.add_note("TCK-S-2", "agent.b", "escalated to lead by phone")
    tl = w.state("TCK-S-2").timeline
    assert [(e["kind"], e["actor"]) for e in tl] == [("TICKET_ASSESSED", "system"), ("P1_ALERT_RAISED", "system"),
                                                     ("P1_ACKNOWLEDGED", "agent.a"), ("NOTE_ADDED", "agent.b")]
    assert "context" not in tl[-1]["payload"]


def test_delivery_is_separate_from_recorded_reply(tmp_path):
    from types import MappingProxyType

    from cityflo_triage.automation.framework import AutomationRecord, Eligibility, Resolution
    from cityflo_triage.automation.templates import RenderedReply
    data = tmp_path / "data"
    write_dataset(data, {"TCK-S-1": "Great driver today, thank you!", "TCK-S-2": "The AC was weak."})
    r = run(Mode.OFFLINE, data_dir=data, runs_dir=tmp_path / "runs")
    # Offline runs answer nothing automatically; mark one outcome as auto-responded to test the projection.
    o = next(x for x in r.triage if x.ticket.ticket_id == "TCK-S-1")
    o.automation = AutomationRecord("TCK-S-1", o.final.priority, Eligibility(True, "test"), Resolution.AUTO_RESPONDED,
                                    reply=RenderedReply("positive_feedback_ack", "v1", "Thank you", MappingProxyType({})))
    w = Workspace(r, tmp_path / "actions.jsonl")
    s = w.state("TCK-S-1")
    assert s.reply_recorded and s.delivery == Delivery.NOT_DELIVERED and "no outbound channel" in s.delivery_detail
    assert w.state("TCK-S-2").delivery == Delivery.NOT_APPLICABLE
    with pytest.raises(AuditError):  # no human can claim delivery
        w.log.human_action(EventKind.REPLY_DELIVERED, "TCK-S-1", "agent.a")
    w.log.append(EventKind.REPLY_DELIVERED, {"channel": "sms"}, "TCK-S-1", actor="channel:sms")
    assert w.state("TCK-S-1").delivery == Delivery.DELIVERED


def test_refund_decisions_need_a_reconciliation(env):
    start, _, _ = env
    w = start()
    with pytest.raises(AuditError):
        w.decide_refund("TCK-S-1", "agent.a", "approve", "looks fine", 100)


def test_refund_decision_is_recorded_with_the_system_outcome(tmp_path):
    data = tmp_path / "data"
    trip = ("BK-90001,R-9001,RT-900,A → B,2026-06-09,2026-06-09T08:00:00+05:30,2026-06-09T08:20:00+05:30,"
            "2026-06-09T08:45:00+05:30,2026-06-09T09:05:00+05:30,Y,60,150,none,0,D-90\n")
    write_dataset(data, {"TCK-S-1": "Bus was late, please refund Rs 100"}, trip)
    w = Workspace(run(Mode.OFFLINE, data_dir=data, runs_dir=tmp_path / "runs"), tmp_path / "actions.jsonl")
    with pytest.raises(AuditError):
        w.decide_refund("TCK-S-1", "agent.a", "approve", "  ")  # reason required
    with pytest.raises(AuditError):
        w.decide_refund("TCK-S-1", "agent.a", "approve", "ok", -5)
    rec = w.decide_refund("TCK-S-1", "agent.a", "approve", "rider confirmed by phone", 200)
    p = rec["payload"]
    assert p["above_fare"] and p["system_outcomes"] == ["NEEDS_HUMAN_VERIFICATION"]  # offline: no claim extracted
    assert p["policy_version"] == "refund-policy/v0.1-assumed"
    assert w.state("TCK-S-1").refund_decisions[0].payload["decision"] == "approve"


# --- review fixes (PR #1): staleness covers structured fields and refund evidence; finite amounts ---

TRIP = ("BK-90001,R-9001,RT-900,A → B,2026-06-09,2026-06-09T08:00:00+05:30,{actual},"
        "2026-06-09T08:45:00+05:30,2026-06-09T09:05:00+05:30,Y,60,150,none,0,D-90\n")


def _set_ticket_field(data, tid, **fields):
    rows = [json.loads(line) for line in (data / "tickets.jsonl").read_text().splitlines()]
    for r in rows:
        if r["ticket_id"] == tid:
            r.update(fields)
    (data / "tickets.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")


@pytest.fixture
def refund_env(tmp_path):
    data = tmp_path / "data"
    write_dataset(data, {"TCK-S-1": "Bus was late, please refund Rs 100"},
                  TRIP.format(actual="2026-06-09T08:20:00+05:30"))
    actions = tmp_path / "actions.jsonl"
    opened = []

    def start():  # a restart: the previous Workspace is closed first (one writer per log)
        if opened:
            opened[-1].close()
        opened.append(Workspace(run(Mode.OFFLINE, data_dir=data, runs_dir=tmp_path / "runs"), actions))
        return opened[-1]
    yield start, data
    for w in opened:
        w.close()


@pytest.mark.parametrize("field,value", [("booking_ref", "BK-90002"), ("claimed_amount_inr", 999),
                                         ("rider_id", "R-1111"), ("created_at", "2026-06-11T09:00:00+05:30")])
def test_structured_field_change_marks_actions_stale(refund_env, field, value):
    start, data = refund_env
    w = start()
    w.decide_refund("TCK-S-1", "agent.a", "approve", "late per records", 100)
    w.add_note("TCK-S-1", "agent.a", "checked")
    _set_ticket_field(data, "TCK-S-1", **{field: value})  # ticket text unchanged
    s = start().state("TCK-S-1")
    assert s.refund_decisions[0].stale and s.notes[0].stale
    assert "ticket changed" in s.refund_decisions[0].stale_reason


def test_trip_evidence_change_marks_refund_decision_stale_only(refund_env):
    start, data = refund_env
    w = start()
    w.decide_refund("TCK-S-1", "agent.a", "approve", "late per records", 100)
    w.add_note("TCK-S-1", "agent.a", "checked")
    assert not start().state("TCK-S-1").refund_decisions[0].stale  # same data: still current
    (data / "trips.csv").write_text((data / "trips.csv").read_text().replace("08:20:00", "08:02:00"))
    s = start().state("TCK-S-1")
    assert s.refund_decisions[0].stale and "refund evidence changed" in s.refund_decisions[0].stale_reason
    assert not s.notes[0].stale  # a note doesn't depend on trip evidence


@pytest.mark.parametrize("amount", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_refund_amount_is_rejected(refund_env, amount):
    start, _ = refund_env
    w = start()
    with pytest.raises(AuditError):
        w.decide_refund("TCK-S-1", "agent.a", "approve", "ok", amount)
    assert w.actions() == []


def test_audit_log_never_writes_non_standard_json(tmp_path):
    log = AuditLog(tmp_path / "a.jsonl")
    with pytest.raises(ValueError):
        log.append(EventKind.NOTE_ADDED, {"x": float("nan")}, "TCK-1", actor="agent.a")
    assert not (tmp_path / "a.jsonl").exists()
