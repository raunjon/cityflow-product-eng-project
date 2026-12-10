"""U3: the alert band, acknowledgement and escalation. Synthetic data, fake clock."""
from __future__ import annotations

from datetime import date

from cityflo_triage.audit import AuditError, EventKind, read_log
from cityflo_triage.domain import Priority
from cityflo_triage.pipeline import Mode, run
from cityflo_triage.workspace import EscalationMetric, Workspace
from tests.test_claims_alerts import FakeClock
from tests.test_web import client, ws  # noqa: F401  (fixture)
from tests.test_workspace import write_dataset

OPEN_P1 = {"TCK-W-2", "TCK-W-4"}  # P1 through the safety net in the offline run


def band(c):
    r = c.get("/alerts")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    return r.json()


def section(html, slot):
    start = html.index(f'data-slot="{slot}"')
    return html[start:html.index("</section>", start)]


def test_open_p1s_are_listed_oldest_alert_first(ws):
    d = band(client(ws))
    assert {a["ticket_id"] for a in d["p1"]} == OPEN_P1
    assert all(a["state"] == "ACTIVE" and a["age_seconds"] == 0 for a in d["p1"])
    raised = [a["raised_at"] for a in d["p1"]]
    assert raised == sorted(raised)


def test_a_new_p1_appears_on_the_next_poll(ws):
    c = client(ws)
    assert "TCK-W-5" not in {a["ticket_id"] for a in band(c)["p1"]}
    ws.clock.advance(seconds=30)
    ws.change_priority("TCK-W-5", "lead.a", Priority.P1.value, comment="rider called back")
    new = {a["ticket_id"]: a for a in band(c)["p1"]}["TCK-W-5"]
    assert new["state"] == "ACTIVE" and new["raised_at"] == ws.clock.now().isoformat()


def test_acknowledging_records_the_actor_and_time_and_clears_the_band(ws):
    ws.clock.advance(seconds=70)
    c = client(ws, "priya.s")
    assert c.post("/tickets/TCK-W-2/acknowledge").status_code == 303
    s = ws.state("TCK-W-2")
    assert (s.acknowledged_by, s.acknowledged_at) == ("priya.s", ws.clock.now().isoformat())
    rec = [r for r in read_log(ws.actions_path) if r["kind"] == EventKind.P1_ACKNOWLEDGED.value][-1]
    assert (rec["actor"], rec["ticket_id"], rec["at"]) == ("priya.s", "TCK-W-2", ws.clock.now().isoformat())
    assert "TCK-W-2" not in {a["ticket_id"] for a in band(c)["p1"]}
    header = section(c.get("/tickets/TCK-W-2").text, "header")
    assert "acknowledged by <strong>priya.s</strong>" in header and "Acknowledge P1</button>" not in header


def test_acknowledge_is_offered_only_on_an_open_alert_and_refusals_are_shown(ws):
    c = client(ws, "priya.s")
    assert "Acknowledge P1</button>" in section(c.get("/tickets/TCK-W-4").text, "header")
    assert "Acknowledge P1" not in section(c.get("/tickets/TCK-W-1").text, "header")
    assert client(ws).post("/tickets/TCK-W-4/acknowledge").status_code == 403  # no name
    r = c.post("/tickets/TCK-W-1/acknowledge")
    assert r.status_code == 409 and "not P1" in r.text
    c.post("/tickets/TCK-W-4/acknowledge")
    r = client(ws, "arjun.k").post("/tickets/TCK-W-4/acknowledge")
    assert r.status_code == 409 and "already acknowledged by priya.s" in r.text


def test_timers_follow_the_persisted_alert_time_across_a_restart(tmp_path):
    data = tmp_path / "data"
    write_dataset(data, {"TCK-R-1": "Someone touched me on the bus again today."})
    result, log, clock = run(Mode.OFFLINE, data_dir=data, runs_dir=tmp_path / "runs"), tmp_path / "a.jsonl", FakeClock()
    with Workspace(result, log, clock) as w:
        raised = band(client(w))["p1"][0]["raised_at"]
        clock.advance(minutes=2, seconds=10)
        a = band(client(w))["p1"][0]
        assert (a["state"], a["label"], a["age_seconds"]) == ("REALERTED", "re-alerted", 130)
    clock.advance(minutes=3)  # the app is down; the alert keeps ageing from its stored time
    with Workspace(result, log, clock) as w:
        c = client(w)
        a = band(c)["p1"][0]
        assert (a["raised_at"], a["state"], a["age_seconds"]) == (raised, "ESCALATED", 310)
        lead = section(c.get("/lead").text, "escalated")
        assert "TCK-R-1" in lead and "not acknowledged" in lead and "(5 min ago)" in lead
        assert "escalated to the support lead" in section(c.get("/tickets/TCK-R-1").text, "header")
        client(w, "lead.a").post("/tickets/TCK-R-1/acknowledge")
        assert band(c)["p1"] == []
        assert "lead.a at" in section(c.get("/lead").text, "escalated")  # still listed, now acknowledged


def test_unassessed_tickets_make_one_consolidated_alert(ws):
    c = client(ws)
    d = band(c)
    unassessed = sorted(t for t, s in ws.states().items() if s.priority is Priority.UNASSESSED)
    assert len(unassessed) == 3 and d["unassessed"]["count"] == 3
    assert not set(unassessed) & {a["ticket_id"] for a in d["p1"]}
    html = section(c.get("/").text, "alert-band")
    assert html.count("alert-unassessed") == 1 and "3 tickets unassessed" in html
    for tid in unassessed:
        ws.change_priority(tid, "lead.a", Priority.P3.value, "no_safety_issue", "read it")
    assert band(c)["unassessed"] is None


def test_capacity_alert_appears_only_above_the_threshold(ws, monkeypatch):
    c = client(ws)
    assert band(c)["capacity"] is None
    metric = EscalationMetric(date(2030, 3, 1), 22, 2, 10, 10.0, 11.0, "")
    monkeypatch.setattr(ws, "false_escalation_metric", lambda day=None: metric)
    assert band(c)["capacity"]["ratio"] == 11.0
    assert "Capacity alert" in section(c.get("/").text, "alert-band")


def test_a_failed_poll_is_an_error_never_an_empty_band(ws, monkeypatch):
    def broken():
        raise AuditError("actions log write was uncertain; reopen the log before writing again")
    monkeypatch.setattr(ws, "tick", broken)
    r = client(ws).get("/alerts")
    assert r.status_code == 503 and "p1" not in r.json() and r.headers["cache-control"] == "no-store"


def test_the_band_page_polls_and_the_script_never_uses_innerhtml(ws):
    html = client(ws).get("/").text
    assert 'data-alerts="/alerts"' in html and "/static/alerts.js" in html
    js = client(ws).get("/static/alerts.js").text
    assert "innerHTML" not in js and "Alerts unavailable" in js


def test_quiet_band_says_so(tmp_path):
    data = tmp_path / "data"
    write_dataset(data, {"TCK-Q-1": "The AC was weak."})
    with Workspace(run(Mode.OFFLINE, data_dir=data, runs_dir=tmp_path / "runs"), tmp_path / "a.jsonl",
                   FakeClock()) as w:
        w.change_priority("TCK-Q-1", "lead.a", Priority.P3.value, "no_safety_issue", "read it")
        assert "No unacknowledged P1 alerts." in section(client(w).get("/").text, "alert-band")


# --- review round 1: an action that ends an alert first records what was already due -----------

def _late(tmp_path, act):
    """A P1 left 5 min 10 s with no request at all (so nothing ran the timers), then `act` ends its alert."""
    data = tmp_path / "data"
    write_dataset(data, {"TCK-L-1": "Someone touched me on the bus again today."})
    clock = FakeClock()
    with Workspace(run(Mode.OFFLINE, data_dir=data, runs_dir=tmp_path / "runs"), tmp_path / "a.jsonl", clock) as w:
        w.tick()  # the alert is raised
        w.claim("TCK-L-1", "priya.s")
        clock.advance(minutes=5, seconds=10)
        act(w)
        kinds = [r["kind"] for r in read_log(w.actions_path)]
        lead = section(client(w).get("/lead").text, "escalated")
        return w.state("TCK-L-1"), kinds, lead


def _due_events_precede(kinds, action):
    i = kinds.index(action)
    assert EventKind.P1_REALERTED.value in kinds[:i] and EventKind.P1_ESCALATED.value in kinds[:i], kinds


def test_late_acknowledgement_keeps_the_missed_escalation(tmp_path):
    s, kinds, lead = _late(tmp_path, lambda w: w.acknowledge("TCK-L-1", "priya.s"))
    _due_events_precede(kinds, EventKind.P1_ACKNOWLEDGED.value)
    assert s.escalated_at and "TCK-L-1" in lead and "priya.s at" in lead


def test_late_resolution_keeps_the_missed_escalation(tmp_path):
    s, kinds, _ = _late(tmp_path, lambda w: w.resolve("TCK-L-1", "priya.s", "safety_confirmed", "called rider"))
    _due_events_precede(kinds, EventKind.TICKET_RESOLVED.value)
    assert s.escalated_at


def test_late_downgrade_keeps_the_missed_escalation(tmp_path):
    s, kinds, _ = _late(tmp_path, lambda w: w.change_priority("TCK-L-1", "priya.s", Priority.P2.value,
                                                               "no_safety_issue", "misread"))
    _due_events_precede(kinds, EventKind.PRIORITY_CHANGED.value)
    assert s.escalated_at


def test_acknowledge_route_keeps_the_missed_escalation(tmp_path):
    def via_page(w):
        assert client(w, "priya.s").post("/tickets/TCK-L-1/acknowledge").status_code == 303
    _, kinds, lead = _late(tmp_path, via_page)
    _due_events_precede(kinds, EventKind.P1_ACKNOWLEDGED.value)
    assert "TCK-L-1" in lead
