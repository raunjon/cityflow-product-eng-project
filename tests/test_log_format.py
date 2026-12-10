"""Log-format compatibility: an actions log written by an earlier version must still verify and
project to the same state.

The fixture under tests/fixtures/log_format/v1/ was written once by this module's `regenerate()`
and committed. It covers every human action kind, the alert lifecycle, a reopen, a delivered reply
and a recovered torn record. Synthetic data only.

If this test fails, a change altered the on-disk format or how it is read: existing logs would
stop verifying or would project differently. Make reading the old format work again. Only for a
deliberate, versioned format change, add a v2 fixture beside v1 (never rewrite v1):

    .venv/bin/python -m tests.test_log_format v2
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

from cityflo_triage.audit import AuditLog, EventKind, read_log, verify_chain
from cityflo_triage.pipeline import Mode, run
from cityflo_triage.workspace import Workspace, project
from tests.test_claims_alerts import FakeClock
from tests.test_workspace import SAFETY, write_dataset

FIXTURES = Path(__file__).parent / "fixtures" / "log_format"
TRIP = ("BK-90001,R-9001,RT-900,A → B,2026-06-09,2026-06-09T08:00:00+05:30,2026-06-09T08:20:00+05:30,"
        "2026-06-09T08:45:00+05:30,2026-06-09T09:05:00+05:30,Y,60,150,none,0,D-90\n")
BODIES = {
    "TCK-F-1": SAFETY,                               # P1: alerts, acknowledged, resolved as confirmed
    "TCK-F-2": "Someone touched me on the bus again today.",  # P1: re-alerted, escalated, downgraded
    "TCK-F-3": "Bus was late, please refund Rs 100",  # refund decision
    "TCK-F-4": "The AC was weak.",                    # note, claim, release, reply, resolved, reopened as P1
}


def summary(states) -> dict:
    """The parts of the projection agents and leads rely on, in a stable, comparable form."""
    out = {}
    for tid, s in sorted(states.items()):
        out[tid] = {
            "priority": s.priority.value, "assessed_priority": s.assessed_priority.value, "overridden": s.overridden,
            "acknowledged_by": s.acknowledged_by, "claimed_by": s.claimed_by, "resolved_by": s.resolved_by,
            "safety_outcome": s.safety_outcome, "alert_raised_at": s.alert_raised_at, "realerted_at": s.realerted_at,
            "escalated_at": s.escalated_at, "alert_state": str(s.alert_state), "delivery": str(s.delivery),
            "notes": [(n.actor, n.payload["text"], n.stale) for n in s.notes],
            "overrides": [(o.actor, o.payload["from"], o.payload["to"], o.payload.get("reason_code")) for o in s.overrides],
            "refund_decisions": [(r.actor, r.payload["decision"], r.payload.get("amount_inr"), r.stale)
                                 for r in s.refund_decisions],
            "actions_timeline": [e["kind"] for e in s.timeline if e["source"] == "actions"],
        }
    return json.loads(json.dumps(out))  # tuples to lists, as stored


def dataset(d: Path) -> Path:
    write_dataset(d, BODIES, TRIP)
    return d


def test_v1_log_still_verifies_and_projects_the_same(tmp_path):
    src = FIXTURES / "v1"
    log = tmp_path / "actions.jsonl"
    shutil.copy(src / "actions.jsonl", log)  # never open the committed file: opening takes a lock beside it
    assert verify_chain(log)[0], verify_chain(log)
    r = run(Mode.OFFLINE, data_dir=dataset(tmp_path / "data"), runs_dir=tmp_path / "runs")
    assert summary(project(r, read_log(log))) == json.loads((src / "expected.json").read_text())
    kinds = {rec["kind"] for rec in read_log(log)}
    assert kinds >= {k.value for k in EventKind} - {"RUN_STARTED", "TICKET_ASSESSED"}  # the fixture covers them
    with AuditLog(log) as again:  # an old log can still be appended to, continuing its chain
        again.append(EventKind.NOTE_ADDED, {"text": "new"}, "TCK-F-4", actor="agent.c")
    assert verify_chain(log)[0]


def regenerate(version: str) -> None:
    out = FIXTURES / version
    if out.exists():
        raise SystemExit(f"{out} exists: fixtures are never rewritten")
    work = Path(tempfile.mkdtemp())
    clock = FakeClock()
    r = run(Mode.OFFLINE, data_dir=dataset(work / "data"), runs_dir=work / "runs")
    log = work / "actions.jsonl"
    with Workspace(r, log, clock) as w:  # opening raises the P1 alerts
        clock.advance(seconds=150)
        w.tick()  # both P1s re-alerted
        w.acknowledge("TCK-F-1", "agent.a")
        clock.advance(seconds=200)
        w.tick()  # TCK-F-2 escalated
        w.claim("TCK-F-1", "agent.a")
        w.resolve("TCK-F-1", "agent.a", safety_outcome="safety_confirmed", comment="rider safe, ops informed")
        w.change_priority("TCK-F-2", "agent.b", "P2", reason_code="no_safety_issue", comment="rider joking")
        w.claim("TCK-F-3", "agent.b")
        w.decide_refund("TCK-F-3", "agent.b", "approve", "late by 25 min", 100)
        w.add_note("TCK-F-4", "agent.a", "called the rider")
        w.claim("TCK-F-4", "agent.a")
        w.release("TCK-F-4", "agent.a")
        w.log.append(EventKind.REPLY_DELIVERED, {"channel": "sms"}, "TCK-F-4", actor="channel:sms",
                     at=clock.now())
        clock.advance(minutes=5)
        w.claim("TCK-F-4", "agent.c")
        w.resolve("TCK-F-4", "agent.c", comment="AC fixed")
        w.change_priority("TCK-F-4", "agent.c", "P1", comment="rider wrote back: unsafe")  # reopens, fresh alert
    raw = log.read_bytes()
    log.write_bytes(raw + raw.splitlines(keepends=True)[-1][:40])  # a torn append
    with AuditLog(log, recover=True):
        pass
    out.mkdir(parents=True)
    shutil.copy(log, out / "actions.jsonl")
    (out / "expected.json").write_text(json.dumps(summary(project(r, read_log(log))), indent=1, ensure_ascii=False) + "\n")
    print(f"wrote {out}")


if __name__ == "__main__":
    regenerate(sys.argv[1] if len(sys.argv) > 1 else "v1")
