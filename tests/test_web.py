"""U1: app shell, identity and queue. Synthetic data only."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from cityflo_triage.audit import EventKind, read_log
from cityflo_triage.automation.framework import AutomationRecord, Eligibility, Resolution
from cityflo_triage.domain import Priority
from cityflo_triage.pipeline import Mode, run
from cityflo_triage.web import create_app
from cityflo_triage.web.queue import effective_key, rows
from cityflo_triage.workspace import Workspace
from tests.test_claims_alerts import FakeClock
from tests.test_workspace import SAFETY, write_dataset

BODIES = {
    "TCK-W-1": "The AC was weak.",
    "TCK-W-2": SAFETY,
    "TCK-W-3": "Driver skipped my stop.",
    "TCK-W-4": "Someone touched me on the bus again today.",
    "TCK-W-5": "What time is the evening bus?",
}


@pytest.fixture
def ws(tmp_path):
    data = tmp_path / "data"
    write_dataset(data, BODIES)
    with Workspace(run(Mode.OFFLINE, data_dir=data, runs_dir=tmp_path / "runs"), tmp_path / "actions.jsonl",
                   FakeClock()) as w:
        yield w


def client(ws, name=None):
    c = TestClient(create_app(ws), follow_redirects=False)
    if name:
        c.cookies.set("agent", name)
    return c


def queue_ids(html):
    return [line.split('data-ticket="')[1].split('"')[0] for line in html.splitlines() if 'data-ticket="' in line]


def p1s(ws):
    return [t for t, s in ws.states().items() if s.priority is Priority.P1]


# --- queue ---------------------------------------------------------------------------------------

def test_queue_follows_queue_key_with_unassessed_after_p1(ws):
    states = ws.states()
    expected = sorted(states, key=lambda t: effective_key(ws.outcomes[t], states[t]))
    html = client(ws).get("/").text
    assert queue_ids(html) == expected
    prios = [states[t].priority for t in expected]
    assert Priority.P1 in prios and Priority.UNASSESSED in prios
    first_non_p1 = next(p for p in prios if p is not Priority.P1)
    assert first_non_p1 is Priority.UNASSESSED and prios[:prios.index(first_non_p1)] == [Priority.P1] * len(p1s(ws))


def test_queue_uses_the_priority_after_a_human_override(ws):
    top = p1s(ws)[0]
    ws.change_priority(top, "agent.a", "P2", reason_code="no_safety_issue")
    ids = queue_ids(client(ws).get("/").text)
    assert ids.index(top) > max(ids.index(t) for t in p1s(ws))
    assert "was P1" in client(ws).get("/").text


def test_automated_tickets_are_hidden_unless_filtered_in(ws):
    tid = "TCK-W-5"
    ws.outcomes[tid].automation = AutomationRecord(tid, Priority.UNASSESSED, Eligibility(True, "test"),
                                                   Resolution.AUTO_RESPONDED)
    c = client(ws)
    assert tid not in queue_ids(c.get("/").text)
    shown = c.get("/?automated=true").text
    assert tid in queue_ids(shown) and "automated" in shown


def test_resolved_tickets_leave_the_queue(ws):
    ws.claim("TCK-W-1", "agent.a")
    ws.resolve("TCK-W-1", "agent.a")
    assert "TCK-W-1" not in [r.ticket_id for r in rows(ws)]


def test_rows_fragment_matches_the_page_for_refresh(ws):
    c = client(ws)
    assert queue_ids(c.get("/queue/rows").text) == queue_ids(c.get("/").text)


def test_ticket_text_never_renders_as_markup(tmp_path):
    data = tmp_path / "data"
    write_dataset(data, {"TCK-X-1": "<script>alert(1)</script> bus late"})
    with Workspace(run(Mode.OFFLINE, data_dir=data, runs_dir=tmp_path / "runs"), tmp_path / "a.jsonl") as w:
        w.claim("TCK-X-1", "<b>not-a-name")  # the log takes any non-empty actor; the page must escape it
        html = client(w).get("/").text
    assert "<b>not-a-name" not in html and "&lt;b&gt;not-a-name" in html


# --- next ------------------------------------------------------------------------------------------

def test_next_takes_the_top_unclaimed_ticket_and_never_skips_a_p1(ws):
    order = queue_ids(client(ws).get("/").text)
    ws.claim(order[0], "agent.z")
    r = client(ws, "agent.a").post("/next")
    assert r.status_code == 303 and r.headers["location"] == f"/tickets/{order[1]}"
    assert ws.state(order[1]).claimed_by == "agent.a"
    assert ws.states()[order[1]].priority is Priority.P1  # both P1s go before anything else


def test_next_reports_when_nothing_is_left(ws):
    c = client(ws, "agent.a")
    for _ in BODIES:
        assert c.post("/next").status_code == 303
    r = c.post("/next")
    assert r.headers["location"] == "/?notice=empty"
    assert "No unclaimed tickets" in c.get(r.headers["location"]).text


def test_next_skips_automated_tickets_but_not_an_automated_p1(ws):
    for tid in BODIES:
        ws.outcomes[tid].automation = AutomationRecord(tid, ws.state(tid).priority, Eligibility(True, "test"),
                                                       Resolution.AUTO_RESPONDED)
    c = client(ws, "agent.a")
    claimed = []
    while (r := c.post("/next")).headers["location"].startswith("/tickets/"):
        claimed.append(r.headers["location"].rsplit("/", 1)[1])
    assert sorted(claimed) == sorted(p1s(ws))


# --- identity and actions --------------------------------------------------------------------------

def test_actions_are_refused_without_a_name(ws):
    c = client(ws)
    assert c.post("/next").status_code == 403
    assert c.post("/tickets/TCK-W-1/claim").status_code == 403
    assert not [r for r in read_log(ws.actions_path) if r["kind"] == EventKind.TICKET_CLAIMED.value]


def test_identity_is_stated_as_self_declared(ws):
    html = client(ws).get("/").text
    assert "self-declared and not verified" in html


@pytest.mark.parametrize("bad", ["", "   ", "<script>", "x" * 41, "-dash-first"])
def test_invalid_names_are_rejected(ws, bad):
    r = client(ws).post("/identity", data={"name": bad})
    assert r.status_code == 400 and "agent" not in r.cookies


def test_name_cookie_is_set_and_used_as_the_actor(ws):
    c = client(ws)
    r = c.post("/identity", data={"name": " priya.s ", "back": "/tickets/TCK-W-1"})
    assert r.status_code == 303 and r.headers["location"] == "/tickets/TCK-W-1"
    assert c.post("/tickets/TCK-W-1/claim").status_code == 303
    assert ws.state("TCK-W-1").claimed_by == "priya.s"


def test_identity_redirect_stays_on_this_site(ws):
    r = client(ws).post("/identity", data={"name": "a", "back": "//evil.example/x"})
    assert r.headers["location"] == "/"


def test_claim_conflicts_and_foreign_release_are_refused(ws):
    a, b = client(ws, "agent.a"), client(ws, "agent.b")
    assert a.post("/tickets/TCK-W-1/claim").status_code == 303
    r = b.post("/tickets/TCK-W-1/claim")
    assert r.status_code == 409 and "already claimed by agent.a" in r.text
    assert b.post("/tickets/TCK-W-1/release").status_code == 409
    assert a.post("/tickets/TCK-W-1/release").status_code == 303
    assert ws.state("TCK-W-1").claimed_by is None


def test_unknown_ticket_is_404(ws):
    assert client(ws).get("/tickets/NOPE").status_code == 404
    assert client(ws, "a").post("/tickets/NOPE/claim").status_code == 404


def test_ticket_and_lead_shells_render_their_slots(ws):
    c = client(ws, "agent.a")
    t = c.get("/tickets/TCK-W-1").text
    for slot in ("header", "message", "assessment", "related", "automation", "refund", "trip", "timeline"):
        assert f'data-slot="{slot}"' in t
    assert t.index('data-slot="message"') < t.index('data-slot="refund"')  # safety before money
    lead = c.get("/lead").text
    for slot in ("escalated", "downgrades", "integrity", "provenance"):
        assert f'data-slot="{slot}"' in lead


def test_app_starts_without_an_api_key(ws, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert client(ws).get("/").status_code == 200


def test_reason_shown_is_the_one_that_set_the_priority(ws):
    from cityflo_triage.rules import PriorityDecision, Reason
    from cityflo_triage.web.queue import reason_text
    o = ws.outcomes["TCK-W-1"]
    own = PriorityDecision(Priority.P3, (Reason("P3_ROUTINE", "intent other"),))
    o.own, o.final = own, PriorityDecision(Priority.P1, own.reasons + (Reason("INCIDENT_MEMBER", "same incident as INC-1"),))
    assert reason_text(o, ws.state("TCK-W-1")) == "INCIDENT_MEMBER: same incident as INC-1"


# --- review fixes (PR #4) ---------------------------------------------------------------------------

@pytest.mark.parametrize("reserved", ["system", "System", "SYSTEM", " system "])
def test_the_reserved_system_name_is_refused(ws, reserved):
    r = client(ws).post("/identity", data={"name": reserved})
    assert r.status_code == 400 and "agent" not in r.cookies and "reserved" in r.text
    c = client(ws, reserved.strip())  # a cookie set some other way counts as no name
    assert c.post("/next").status_code == 403
    assert c.post("/tickets/TCK-W-1/claim").status_code == 403
    assert ws.state("TCK-W-1").claimed_by is None


def test_next_shows_a_refusal_instead_of_crashing(ws, monkeypatch):
    from cityflo_triage.audit import AuditError

    def refuse(*a, **kw):
        raise AuditError("refused for a test")
    monkeypatch.setattr(ws, "claim_next", refuse)
    r = TestClient(create_app(ws), follow_redirects=False, raise_server_exceptions=False,
                   cookies={"agent": "agent.a"}).post("/next")
    assert r.status_code == 409 and "refused for a test" in r.text


@pytest.mark.parametrize("path,data,expected", [
    ("/identity", {"name": "system", "back": "/tickets/TCK-W-1"}, "/tickets/TCK-W-1"),
    ("/identity", {"name": "-bad", "back": "//evil.example/x"}, "/"),
    ("/next", None, "/"),
    ("/tickets/TCK-W-1/claim", None, "/tickets/TCK-W-1"),
    ("/tickets/TCK-W-1/release", None, "/tickets/TCK-W-1"),
])
def test_name_form_after_a_refusal_returns_to_a_page_that_opens(ws, path, data, expected):
    import re
    c = client(ws)
    r = c.post(path, data=data)
    assert r.status_code in (400, 403)
    back = re.search(r'name="back" value="([^"]*)"', r.text).group(1)
    assert back == expected
    retry = c.post("/identity", data={"name": "agent.a", "back": back})
    assert retry.headers["location"] == expected and c.get(expected).status_code == 200


def test_name_form_keeps_the_queue_filter(ws):
    import re
    html = client(ws).get("/?automated=true").text
    assert re.search(r'name="back" value="([^"]*)"', html).group(1) == "/?automated=true"
