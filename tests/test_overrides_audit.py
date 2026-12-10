"""U6: priority overrides, notes, resolution, the ticket timeline, and the lead view's metric,
integrity and provenance slots. Synthetic tickets only."""
from __future__ import annotations

import dataclasses
import json
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from cityflo_triage.audit import EventKind, read_log
from cityflo_triage.domain import Priority
from cityflo_triage.pipeline import Mode, run
from cityflo_triage.web import create_app
from cityflo_triage.workspace import Workspace
from tests.test_claims_alerts import FakeClock
from tests.test_workspace import SAFETY, write_dataset

BODIES = {
    "TCK-O-1": f"{SAFETY} Please help.",
    "TCK-O-2": "The AC was weak today.",
    "TCK-O-3": f"{SAFETY} Happened again <script>x()</script>.",
}


@pytest.fixture
def ws(tmp_path):
    data = tmp_path / "data"
    write_dataset(data, BODIES)
    with Workspace(run(Mode.OFFLINE, data_dir=data, runs_dir=tmp_path / "runs"), tmp_path / "a.jsonl",
                   FakeClock(datetime.now(timezone.utc))) as w:  # actions follow the run, as in use
        yield w


def client(ws, name=None):
    c = TestClient(create_app(ws), follow_redirects=False)
    if name:
        c.cookies.set("agent", name)
    return c


def section(html, slot):
    start = html.index(f'data-slot="{slot}"')
    return html[start:html.index("</section>", start)]


def kinds(ws, kind):
    return [r for r in read_log(ws.actions_path) if r["kind"] == kind.value]


def queue_order(ws):
    html = client(ws).get("/").text
    return sorted((t for t in BODIES if f">{t}<" in html), key=lambda t: html.index(f">{t}<"))


# --- priority overrides ------------------------------------------------------------------------

def test_lowering_needs_a_reason_code_and_raising_does_not(ws):
    assert ws.state("TCK-O-1").priority is Priority.P1
    c = client(ws, "lead.a")
    r = c.post("/tickets/TCK-O-1/priority", data={"to": "P3", "reason_code": "", "comment": ""})
    assert r.status_code == 400 and "needs a reason code" in r.text
    assert '<a href="/tickets/TCK-O-1">Back to TCK-O-1</a>' in r.text  # a refusal keeps the agent's place
    assert c.post("/tickets/TCK-O-1/priority", data={"to": "P3", "reason_code": "made_up"}).status_code == 400
    assert not kinds(ws, EventKind.PRIORITY_CHANGED)
    assert c.post("/tickets/TCK-O-2/priority", data={"to": "P1", "reason_code": ""}).status_code == 303  # raise
    r = c.post("/tickets/TCK-O-1/priority", data={"to": "P3", "reason_code": "misread", "comment": "a joke"})
    assert r.status_code == 303
    rec = kinds(ws, EventKind.PRIORITY_CHANGED)[-1]["payload"]
    assert (rec["from"], rec["to"], rec["reason_code"], rec["false_escalation"]) == ("P1", "P3", "misread", True)
    for bad in ("UNASSESSED", "P9", ""):
        assert c.post("/tickets/TCK-O-3/priority", data={"to": bad, "reason_code": "other"}).status_code == 400
    assert client(ws).post("/tickets/TCK-O-3/priority", data={"to": "P2", "reason_code": "other"}).status_code == 403


def test_an_override_moves_the_ticket_in_the_queue_and_keeps_the_assessment_visible(ws):
    before = queue_order(ws)
    assert before.index("TCK-O-1") < before.index("TCK-O-2")
    client(ws, "lead.a").post("/tickets/TCK-O-1/priority", data={"to": "P3", "reason_code": "no_safety_issue"})
    after = queue_order(ws)
    assert after.index("TCK-O-2") < after.index("TCK-O-1")
    html = client(ws).get("/tickets/TCK-O-1").text
    header = section(html, "header")
    assert 'class="prio">P3<' in header and "assessed P1" in header
    assert "System assessment: <strong>P1</strong>" in section(html, "timeline")


def test_the_form_offers_only_reachable_priorities(ws):
    form = section(client(ws, "lead.a").get("/tickets/TCK-O-1").text, "timeline")
    form = form[form.index('action="/tickets/TCK-O-1/priority"'):]
    form = form[:form.index("</form>")]
    assert '<option value="P2">' in form and '<option value="P3">' in form
    assert '<option value="P1">' not in form and "UNASSESSED" not in form.split("<select")[1].split("</select>")[0]
    for code in ("no_safety_issue", "duplicate", "misread", "resolved_elsewhere", "other"):
        assert f'value="{code}"' in form


# --- notes and resolution ----------------------------------------------------------------------

def test_a_note_is_recorded_escaped_and_a_blank_one_refused(ws):
    c = client(ws, "priya.s")
    assert c.post("/tickets/TCK-O-2/note", data={"text": "  "}).status_code == 400
    assert c.post("/tickets/TCK-O-2/note", data={"text": "Called rider <b>back</b>"}).status_code == 303
    timeline = section(client(ws).get("/tickets/TCK-O-2").text, "timeline")
    assert "Called rider &lt;b&gt;back&lt;/b&gt;" in timeline and "<b>back</b>" not in timeline


def test_resolving_a_p1_requires_a_safety_outcome(ws):
    c = client(ws, "priya.s")
    c.post("/tickets/TCK-O-1/claim")
    page = section(c.get("/tickets/TCK-O-1").text, "timeline")
    assert 'name="safety_outcome" value="safety_confirmed"' in page and 'value="false_escalation"' in page
    r = c.post("/tickets/TCK-O-1/resolve", data={"safety_outcome": "", "comment": "done"})
    assert r.status_code == 400 and "safety outcome" in r.text
    assert c.post("/tickets/TCK-O-1/resolve", data={"safety_outcome": "maybe"}).status_code == 400
    assert not kinds(ws, EventKind.TICKET_RESOLVED)
    r = c.post("/tickets/TCK-O-1/resolve", data={"safety_outcome": "safety_confirmed", "comment": "driver warned"})
    assert r.status_code == 303 and r.headers["location"] == "/?notice=resolved"
    rec = kinds(ws, EventKind.TICKET_RESOLVED)[-1]
    assert (rec["actor"], rec["payload"]["safety_outcome"]) == ("priya.s", "safety_confirmed")


def test_resolving_a_non_p1_takes_no_safety_outcome_and_needs_a_claim(ws):
    c = client(ws, "priya.s")
    ws.change_priority("TCK-O-2", "lead.a", "P2", "other", "triaged")  # UNASSESSED offline -> P2
    assert c.post("/tickets/TCK-O-2/resolve", data={"comment": "x"}).status_code == 409  # not claimed
    c.post("/tickets/TCK-O-2/claim")
    assert 'name="safety_outcome"' not in section(c.get("/tickets/TCK-O-2").text, "timeline")
    assert c.post("/tickets/TCK-O-2/resolve", data={"comment": "fixed"}).status_code == 303
    assert "safety_outcome" not in kinds(ws, EventKind.TICKET_RESOLVED)[-1]["payload"]
    page = section(c.get("/tickets/TCK-O-2").text, "timeline")
    assert 'action="/tickets/TCK-O-2/resolve"' not in page  # resolved: no resolve form
    assert '<option value="P1">' in page and '<option value="P3">' not in page  # only reopening as P1
    assert 'name="reason_code"' not in page and "reopens it with a fresh alert" in page


# --- timeline ----------------------------------------------------------------------------------

def test_the_timeline_lists_system_and_human_events_in_order_with_actors(ws):
    c = client(ws, "priya.s")
    ws.clock.advance(minutes=1)
    c.post("/tickets/TCK-O-1/acknowledge")
    ws.clock.advance(minutes=1)
    c.post("/tickets/TCK-O-1/claim")
    ws.clock.advance(minutes=1)
    c.post("/tickets/TCK-O-1/note", data={"text": "spoke to rider"})
    ws.clock.advance(minutes=1)
    c.post("/tickets/TCK-O-1/resolve", data={"safety_outcome": "false_escalation", "comment": "joke"})
    rows = section(client(ws).get("/tickets/TCK-O-1").text, "timeline").split("<tr")[2:]
    events = [(r.split('data-kind="')[1].split('"')[0], r.split('class="actor">')[1].split("<")[0]) for r in rows]
    assert events == [("TICKET_ASSESSED", "system"), ("P1_ALERT_RAISED", "system"), ("P1_ACKNOWLEDGED", "priya.s"),
                      ("TICKET_CLAIMED", "priya.s"), ("NOTE_ADDED", "priya.s"), ("TICKET_RESOLVED", "priya.s")]
    assert "false_escalation" in rows[-1] and "joke" in rows[-1]
    assert f"this run ({ws.run.run_id})" in rows[0]  # an assessment after earlier actions is explained


def test_refund_decisions_and_overrides_appear_in_the_timeline(ws):
    ws.change_priority("TCK-O-3", "lead.a", "P2", "duplicate", "same as O-1")
    timeline = section(client(ws).get("/tickets/TCK-O-3").text, "timeline")
    assert "P1 → P2" in timeline and "duplicate" in timeline and "same as O-1" in timeline
    assert "not counted as a false escalation" in timeline


# --- lead view ---------------------------------------------------------------------------------

def test_the_metric_is_unavailable_until_enough_human_outcomes(ws):
    html = section(client(ws).get("/lead").text, "downgrades")
    assert "unavailable — insufficient human-confirmed outcomes" in html
    ws.change_priority("TCK-O-1", "lead.a", "P3", "no_safety_issue", "")
    html = section(client(ws).get("/lead").text, "downgrades")
    assert "TCK-O-1" in html and "no_safety_issue" in html and "lead.a" in html
    assert "1 false escalation" in html and "0 confirmed" in html


def test_the_metric_shows_a_ratio_and_the_capacity_alert(ws):
    ws.config = dataclasses.replace(ws.config, min_adjudicated=2, ratio_alert=0.5)
    ws.change_priority("TCK-O-1", "lead.a", "P3", "misread", "")
    ws.claim("TCK-O-3", "priya.s")
    ws.resolve("TCK-O-3", "priya.s", "safety_confirmed", "real")
    html = section(client(ws).get("/lead").text, "downgrades")
    assert "1.0 false escalations per confirmed P1" in html and "capacity alert" in html.lower()


def test_integrity_shows_intact_then_failed_after_tampering(ws):
    ws.add_note("TCK-O-2", "priya.s", "first")
    ws.add_note("TCK-O-2", "priya.s", "second")
    html = section(client(ws).get("/lead").text, "integrity")
    assert "intact" in html and "integrity check failed" not in html
    lines = ws.actions_path.read_text().splitlines()
    rec = json.loads(lines[0])
    rec["payload"]["text"] = "edited"
    lines[0] = json.dumps(rec)
    ws.actions_path.write_text("\n".join(lines) + "\n")
    html = section(client(ws).get("/lead").text, "integrity")
    assert "integrity check failed — log altered" in html and "content changed" in html
    assert "integrity check failed — log altered" in section(client(ws).get("/tickets/TCK-O-2").text, "timeline")


def test_provenance_shows_the_run_record(ws):
    html = section(client(ws).get("/lead").text, "provenance")
    assert ws.run.run_id in html and "offline" in html.lower()
    for key in ("tickets.jsonl", "trips.csv", "Prompt versions", "Policy versions"):
        assert key in html
