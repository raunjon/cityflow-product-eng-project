"""U0.2: claims, resolution, the persisted P1 alert lifecycle and the false-escalation metric.
Synthetic tickets, offline mode, fake clock."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from cityflo_triage.audit import AuditError
from cityflo_triage.pipeline import Mode, run
from cityflo_triage.workspace import AlertState, Workspace, WorkspaceConfig
from tests.test_workspace import write_dataset

T0 = datetime(2026, 6, 10, 4, 0, tzinfo=timezone.utc)  # 09:30 IST
SAFETY = "Someone touched me on the bus."


class FakeClock:
    def __init__(self, t=T0):
        self.t = t

    def now(self):
        return self.t

    def advance(self, **kw):
        self.t += timedelta(**kw)


@pytest.fixture
def env(tmp_path):
    data = tmp_path / "data"
    write_dataset(data, {"TCK-S-1": "The AC was weak.", "TCK-S-2": SAFETY})
    clock = FakeClock()
    actions = tmp_path / "actions.jsonl"
    opened = []

    def start(config=None):  # a restart: the previous Workspace is closed first (one writer per log)
        if opened:
            opened[-1].close()
        opened.append(Workspace(run(Mode.OFFLINE, data_dir=data, runs_dir=tmp_path / "runs"), actions, clock, config))
        return opened[-1]
    yield start, clock
    for w in opened:
        w.close()


def kinds(w, tid, prefix="P1_"):
    return [e["kind"] for e in w.state(tid).timeline if e["kind"].startswith(prefix)]


# --- claims ----------------------------------------------------------------------------------

def test_one_active_claim_per_ticket(env):
    start, _ = env
    w = start()
    w.claim("TCK-S-1", "agent.a")
    with pytest.raises(AuditError):
        w.claim("TCK-S-1", "agent.b")
    with pytest.raises(AuditError):
        w.claim("TCK-S-1", "agent.a")
    with pytest.raises(AuditError):
        w.release("TCK-S-1", "agent.b")  # only the holder releases
    w.release("TCK-S-1", "agent.a")
    w.claim("TCK-S-1", "agent.b")
    assert w.state("TCK-S-1").claimed_by == "agent.b"


def test_claims_survive_restart(env):
    start, _ = env
    start().claim("TCK-S-1", "agent.a")
    assert start().state("TCK-S-1").claimed_by == "agent.a"


def test_resolve_requires_holder_and_p1_safety_outcome(env):
    start, _ = env
    w = start()
    with pytest.raises(AuditError):
        w.resolve("TCK-S-2", "agent.a", "safety_confirmed")  # not claimed
    w.claim("TCK-S-2", "agent.a")
    with pytest.raises(AuditError):
        w.resolve("TCK-S-2", "agent.a")  # P1 needs a safety outcome
    with pytest.raises(AuditError):
        w.resolve("TCK-S-2", "agent.a", "probably_fine")
    w.resolve("TCK-S-2", "agent.a", "safety_confirmed", "spoke to rider, reported to ops")
    s = w.state("TCK-S-2")
    assert s.resolved_by == "agent.a" and s.safety_outcome == "safety_confirmed" and s.claimed_by is None
    with pytest.raises(AuditError):
        w.claim("TCK-S-2", "agent.b")  # resolved
    w.claim("TCK-S-1", "agent.a")
    with pytest.raises(AuditError):
        w.resolve("TCK-S-1", "agent.a", "safety_confirmed")  # not P1: no safety outcome
    w.resolve("TCK-S-1", "agent.a")


# --- alert lifecycle -------------------------------------------------------------------------

def test_alert_raised_once_for_p1_only(env):
    start, _ = env
    w = start()
    w.tick()
    w.tick()
    assert kinds(w, "TCK-S-2") == ["P1_ALERT_RAISED"]
    assert kinds(w, "TCK-S-1") == [] and w.state("TCK-S-1").alert_state == AlertState.NONE
    assert w.state("TCK-S-2").alert_state == AlertState.ACTIVE


@pytest.mark.parametrize("seconds,expected", [
    (119, ["P1_ALERT_RAISED"]),
    (120, ["P1_ALERT_RAISED", "P1_REALERTED"]),
    (299, ["P1_ALERT_RAISED", "P1_REALERTED"]),
    (300, ["P1_ALERT_RAISED", "P1_REALERTED", "P1_ESCALATED"]),
])
def test_realert_and_escalation_boundaries(env, seconds, expected):
    start, clock = env
    w = start()
    clock.advance(seconds=seconds)
    w.tick()
    w.tick()  # idempotent
    assert kinds(w, "TCK-S-2") == expected


def test_escalation_records_due_time_even_when_detected_late(env):
    start, clock = env
    w = start()
    clock.advance(minutes=30)
    w.tick()
    esc = next(e for e in w.state("TCK-S-2").timeline if e["kind"] == "P1_ESCALATED")
    assert esc["payload"]["due_at"] == (T0 + timedelta(minutes=5)).isoformat()
    assert esc["payload"]["escalated_to"] == "support lead"
    assert w.state("TCK-S-2").alert_state == AlertState.ESCALATED


def test_restart_does_not_reset_timers(env):
    start, clock = env
    start()  # alert raised at T0
    clock.advance(minutes=3)
    w = start()  # restart: new run, new ingestion time
    assert w.state("TCK-S-2").alert_raised_at == T0.isoformat()
    assert kinds(w, "TCK-S-2") == ["P1_ALERT_RAISED", "P1_REALERTED"]
    clock.advance(minutes=2)
    assert kinds(start(), "TCK-S-2")[-1] == "P1_ESCALATED"


def test_acknowledgement_stops_the_timers(env):
    start, clock = env
    w = start()
    clock.advance(seconds=90)
    w.acknowledge("TCK-S-2", "agent.a")
    clock.advance(minutes=10)
    w.tick()
    assert kinds(w, "TCK-S-2") == ["P1_ALERT_RAISED", "P1_ACKNOWLEDGED"]
    assert w.state("TCK-S-2").alert_state == AlertState.ACKNOWLEDGED


def test_raised_by_override_and_cleared_by_downgrade(env):
    start, clock = env
    w = start()
    w.change_priority("TCK-S-1", "agent.a", "P1")
    w.tick()
    assert kinds(w, "TCK-S-1") == ["P1_ALERT_RAISED"]
    w.change_priority("TCK-S-1", "agent.a", "P3", reason_code="misread")
    clock.advance(minutes=10)
    w.tick()
    assert kinds(w, "TCK-S-1") == ["P1_ALERT_RAISED"] and w.state("TCK-S-1").alert_state == AlertState.CLEARED


# --- false-escalation metric -----------------------------------------------------------------

def many(tmp_path, n):
    data = tmp_path / "many"
    write_dataset(data, {f"TCK-M-{i:02}": SAFETY for i in range(n)})
    return data


def metric_env(tmp_path, n, min_adjudicated=3):
    clock = FakeClock()
    config = replace(WorkspaceConfig.load(), min_adjudicated=min_adjudicated)
    w = Workspace(run(Mode.OFFLINE, data_dir=many(tmp_path, n), runs_dir=tmp_path / "runs"),
                  tmp_path / "actions.jsonl", clock, config)
    return w, clock


def resolve(w, tid, outcome):
    w.claim(tid, "agent.a")
    w.resolve(tid, "agent.a", outcome)


def test_metric_unavailable_below_minimum_sample(tmp_path):
    w, _ = metric_env(tmp_path, 3)
    resolve(w, "TCK-M-00", "safety_confirmed")
    resolve(w, "TCK-M-01", "false_escalation")
    m = w.false_escalation_metric()
    assert not m.available and m.adjudicated == 2 and "fewer than 3" in m.reason and not m.capacity_alert


def test_metric_unavailable_with_no_confirmed_p1(tmp_path):
    w, _ = metric_env(tmp_path, 3)
    for i in range(3):
        resolve(w, f"TCK-M-0{i}", "false_escalation")
    m = w.false_escalation_metric()
    assert not m.available and "no confirmed P1" in m.reason


def test_metric_counts_human_outcomes_and_qualifying_downgrades_only(tmp_path):
    w, _ = metric_env(tmp_path, 6)
    resolve(w, "TCK-M-00", "safety_confirmed")
    w.change_priority("TCK-M-01", "agent.a", "P3", reason_code="no_safety_issue")  # false
    w.change_priority("TCK-M-02", "agent.a", "P3", reason_code="misread")  # false
    w.change_priority("TCK-M-03", "agent.a", "P3", reason_code="duplicate")  # not counted
    w.change_priority("TCK-M-04", "agent.a", "P3", reason_code="other")  # not counted
    w.acknowledge("TCK-M-05", "agent.a")  # acknowledging confirms nothing
    m = w.false_escalation_metric()
    assert (m.false_escalations, m.confirmed, m.ratio) == (2, 1, 2.0) and not m.capacity_alert


def test_metric_capacity_alert_strictly_above_threshold(tmp_path):
    w, _ = metric_env(tmp_path, 12)
    resolve(w, "TCK-M-00", "safety_confirmed")
    for i in range(1, 11):
        resolve(w, f"TCK-M-{i:02}", "false_escalation")
    assert w.false_escalation_metric().ratio == 10 and not w.false_escalation_metric().capacity_alert
    resolve(w, "TCK-M-11", "false_escalation")
    m = w.false_escalation_metric()
    assert m.ratio == 11 and m.capacity_alert


def test_metric_is_per_ist_day_and_latest_outcome_per_ticket(tmp_path):
    w, clock = metric_env(tmp_path, 4, min_adjudicated=1)
    w.change_priority("TCK-M-00", "agent.a", "P3", reason_code="misread")
    w.change_priority("TCK-M-00", "agent.a", "P1")  # raised again, then confirmed: latest wins
    resolve(w, "TCK-M-00", "safety_confirmed")
    m = w.false_escalation_metric()
    assert (m.false_escalations, m.confirmed) == (0, 1)
    clock.advance(hours=15)  # 00:30 IST next day
    resolve(w, "TCK-M-01", "false_escalation")
    assert w.false_escalation_metric().confirmed == 0
    assert w.false_escalation_metric(day=T0.date()).confirmed == 1


def test_metric_ignores_model_output(tmp_path):
    """Every ticket here is P1 by the safety net; with no human outcome the metric has nothing."""
    w, _ = metric_env(tmp_path, 5, min_adjudicated=1)
    assert w.false_escalation_metric().adjudicated == 0


# --- review fix (PR #2): raising a resolved ticket to P1 reopens it with a fresh alert cycle ---

def test_raising_resolved_ticket_to_p1_reopens_and_alerts(env):
    start, clock = env
    w = start()
    w.claim("TCK-S-1", "agent.a")
    w.resolve("TCK-S-1", "agent.a")
    clock.advance(minutes=30)
    reopened_at = clock.now()
    w.change_priority("TCK-S-1", "agent.b", "P1", comment="rider followed up: harassment")
    s = w.state("TCK-S-1")
    assert s.resolved_by is None and s.priority.value == "P1"
    acts = [e["kind"] for e in s.timeline if e["source"] == "actions"]  # run record uses the wall clock
    assert acts[-3:] == ["TICKET_REOPENED", "PRIORITY_CHANGED", "P1_ALERT_RAISED"]
    assert s.alert_raised_at == reopened_at.isoformat()
    clock.advance(minutes=10)
    w.tick()
    assert w.state("TCK-S-1").alert_state == AlertState.ESCALATED
    w.claim("TCK-S-1", "agent.b")  # claimable again


def test_reopen_starts_a_fresh_alert_cycle(env):
    start, clock = env
    w = start()  # TCK-S-2 is P1: alert raised at T0
    w.acknowledge("TCK-S-2", "agent.a")
    w.change_priority("TCK-S-2", "agent.a", "P3", reason_code="misread")
    w.claim("TCK-S-2", "agent.a")
    w.resolve("TCK-S-2", "agent.a")
    clock.advance(hours=2)
    w.change_priority("TCK-S-2", "agent.b", "P1")
    s = w.state("TCK-S-2")
    # the old alert and acknowledgement belonged to the closed cycle: no instant escalation, new ack needed
    assert s.alert_raised_at == clock.now().isoformat() and s.acknowledged_by is None
    assert s.alert_state == AlertState.ACTIVE
    clock.advance(seconds=119)
    w.tick()
    assert w.state("TCK-S-2").alert_state == AlertState.ACTIVE


def test_other_priority_changes_on_resolved_tickets_are_refused(env):
    start, _ = env
    w = start()
    w.claim("TCK-S-1", "agent.a")
    w.resolve("TCK-S-1", "agent.a")
    with pytest.raises(AuditError):
        w.change_priority("TCK-S-1", "agent.a", "P3", reason_code="other")  # valid if open; refused when resolved
    assert w.state("TCK-S-1").resolved_by == "agent.a"


# --- review fix (PR #2): check-and-record is atomic within the process ---

def _race(n, target):
    import threading
    barrier, errors = threading.Barrier(n), []

    def go(i):
        barrier.wait()
        try:
            target(i)
        except AuditError as e:
            errors.append(e)
    threads = [threading.Thread(target=go, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return errors


def test_concurrent_claims_have_exactly_one_winner(env, monkeypatch):
    import time
    from cityflo_triage.audit import verify_chain
    start, _ = env
    w = start()
    real_state = Workspace.state

    def slow_state(self, tid):  # widen the gap between checking and recording
        s = real_state(self, tid)
        time.sleep(0.02)
        return s
    monkeypatch.setattr(Workspace, "state", slow_state)
    errors = _race(6, lambda i: w.claim("TCK-S-1", f"agent.{i}"))
    claims = [e for e in w.state("TCK-S-1").timeline if e["kind"] == "TICKET_CLAIMED"]
    assert len(claims) == 1 and len(errors) == 5
    assert w.state("TCK-S-1").claimed_by == claims[0]["actor"]
    assert verify_chain(w.actions_path)[0]


def test_concurrent_writes_keep_the_chain_intact(env):
    from cityflo_triage.audit import verify_chain
    start, _ = env
    w = start()
    assert _race(16, lambda i: w.add_note("TCK-S-1", f"agent.{i}", f"note {i}")) == []
    assert len(w.state("TCK-S-1").notes) == 16
    assert verify_chain(w.actions_path) == (True, f"{len(w.actions())} records intact")


def test_audit_log_appends_are_serialised(tmp_path):
    from cityflo_triage.audit import AuditLog, EventKind, verify_chain
    log = AuditLog(tmp_path / "a.jsonl")
    _race(32, lambda i: log.append(EventKind.NOTE_ADDED, {"i": i}, "TCK-1", actor=f"a{i}"))
    assert verify_chain(log.path) == (True, "32 records intact")
