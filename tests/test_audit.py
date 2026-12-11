"""Audit trail: completeness, tamper evidence, human-action rules, reconstruction. Synthetic data only."""
from __future__ import annotations

import json

import pytest

from cityflo_triage.audit import (AuditError, AuditLog, EventKind, assessment_payload, explain, read_log,
                                  verify_chain)
from cityflo_triage.domain import Intent
from cityflo_triage.pipeline import Mode, run
from cityflo_triage.refunds import reconcile_all
from cityflo_triage.triage import triage_all
from tests.helpers import ScriptedExtractor, make_ticket, output
from tests.test_refunds import Claims, trip

TRIP_HEADER = ("booking_ref,rider_id,route_id,route_name,trip_date,scheduled_pickup,actual_pickup,scheduled_dropoff,"
               "actual_dropoff,boarding_scan,occupancy_pct,fare_inr,refund_status,refund_amount_inr,device_id")


@pytest.fixture
def dataset(tmp_path):
    d = tmp_path / "data"
    d.mkdir()
    rows = [{"ticket_id": f"TCK-S-{i}", "channel": "app", "created_at": "2026-06-10T09:00:00+05:30",
             "rider_id": "R-9001", "rider_name": "Test Rider", "contact": "x@example.test", "subject": "",
             "body": b} for i, b in enumerate(["The AC was weak.", "Someone touched me on the bus."], 1)]
    (d / "tickets.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    (d / "trips.csv").write_text(TRIP_HEADER + "\n")
    return d


def test_offline_run_logs_every_ticket_and_the_run_context(dataset, tmp_path):
    r = run(Mode.OFFLINE, data_dir=dataset, runs_dir=tmp_path / "runs")
    recs = read_log(r.audit_path)
    assert verify_chain(r.audit_path)[0]
    start = recs[0]
    assert start["kind"] == "RUN_STARTED" and start["payload"]["mode"] == "offline"
    assert set(start["payload"]["inputs"]) == {"tickets.jsonl", "trips.csv"}
    assert start["payload"]["policy_versions"]["refund"] == "refund-policy/v0.1-assumed"
    assessed = [x for x in recs if x["kind"] == "TICKET_ASSESSED"]
    assert [x["ticket_id"] for x in assessed] == ["TCK-S-1", "TCK-S-2"]
    p = assessed[1]["payload"]
    assert "<ticket>" in p["model_input"] and p["extraction"]["status"] == "FAILED"
    assert p["priority"]["final"]["priority"] == "P1"  # safety net still raises with no model
    assert p["safety_net"]["hits"]


def test_editing_or_deleting_a_record_is_detected(dataset, tmp_path):
    r = run(Mode.OFFLINE, data_dir=dataset, runs_dir=tmp_path / "runs")
    lines = r.audit_path.read_text().splitlines()
    edited = json.loads(lines[2])
    edited["payload"]["priority"]["final"]["priority"] = "P3"
    r.audit_path.write_text("\n".join([*lines[:2], json.dumps(edited), *lines[3:]]) + "\n")
    ok, msg = verify_chain(r.audit_path)
    assert not ok and "content changed" in msg
    r.audit_path.write_text("\n".join([lines[0], lines[2]]) + "\n")
    ok, msg = verify_chain(r.audit_path)
    assert not ok and "broken link" in msg


def test_reopening_a_log_continues_the_chain(tmp_path):
    p = tmp_path / "a.jsonl"
    with AuditLog(p) as log:
        log.append(EventKind.RUN_STARTED, {"x": 1})
    with AuditLog(p) as log:
        log.human_action(EventKind.NOTE_ADDED, "TCK-1", "agent.a", text="called rider")
    assert verify_chain(p) == (True, "2 records intact")


def test_human_action_rules(tmp_path):
    log = AuditLog(tmp_path / "h.jsonl")
    with pytest.raises(AuditError):
        log.human_action(EventKind.P1_ACKNOWLEDGED, "TCK-1", "")
    with pytest.raises(AuditError):  # lowering needs a reason code
        log.human_action(EventKind.PRIORITY_CHANGED, "TCK-1", "agent.a", **{"from": "P1", "to": "P3"})
    rec = log.human_action(EventKind.PRIORITY_CHANGED, "TCK-1", "agent.a",
                           **{"from": "P1", "to": "P3", "reason_code": "no_safety_issue"})
    assert rec["payload"]["downgrade"] and rec["payload"]["false_escalation"]
    up = log.human_action(EventKind.PRIORITY_CHANGED, "TCK-2", "agent.a", **{"from": "P3", "to": "P1"})
    assert "downgrade" not in up["payload"]  # raising needs no reason
    with pytest.raises(AuditError):
        log.human_action(EventKind.REFUND_DECIDED, "TCK-1", "agent.a", decision="approve")
    log.human_action(EventKind.REFUND_DECIDED, "TCK-1", "agent.a", decision="deny", reason="records show on time")
    with pytest.raises(AuditError):
        log.human_action(EventKind.TICKET_ASSESSED, "TCK-1", "agent.a")
    assert verify_chain(log.path)[0]


def test_explain_reconstructs_model_rule_refund_and_human_steps(tmp_path):
    t = make_ticket(body="The bus came very late, please refund Rs 150", booking="BK-90001")
    ex = ScriptedExtractor({t.ticket_id: output(intent="refund_claim", intent_quote="please refund Rs 150")})
    (o,) = triage_all([t], ex)
    refunds = reconcile_all([(t, Intent.REFUND_CLAIM, False)], [trip(late_min=20)],
                            Claims({t.ticket_id: [("LATE_PICKUP", "The bus came very late", "Rs 150")]}))
    log = AuditLog(tmp_path / "e.jsonl")
    log.append(EventKind.RUN_STARTED, {"mode": "test", "code_revision": "x", "model": "scripted",
                                       "prompt_versions": {}, "policy_versions": {}})
    log.append(EventKind.TICKET_ASSESSED, assessment_payload(o, refunds[t.ticket_id]), ticket_id=t.ticket_id)
    log.human_action(EventKind.REFUND_DECIDED, t.ticket_id, "agent.a", decision="approve", reason="matches record")
    text = explain(read_log(log.path), t.ticket_id)
    for needle in ("what the model saw", "rule P2_REFUND_CLAIM", "RECOMMEND_APPROVE ₹150",
                   "refund-policy/v0.1-assumed", "agent.a: REFUND_DECIDED"):
        assert needle in text, needle
    assert explain(read_log(log.path), "TCK-NOPE").endswith("not in this audit log")
