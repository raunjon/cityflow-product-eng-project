"""U4: related tickets and incident history. Synthetic tickets, a scripted extractor and a fixed judge."""
from __future__ import annotations

import json
import re

import pytest
from fastapi.testclient import TestClient

import cityflo_triage.pipeline as pipeline
from cityflo_triage.pipeline import Mode, run
from cityflo_triage.related import Judgement, Relationship
from cityflo_triage.web import create_app
from cityflo_triage.workspace import Workspace
from tests.helpers import ScriptedExtractor, output
from tests.test_claims_alerts import FakeClock
from tests.test_workspace import TRIP_HEADER

# (ticket id, rider, booking, body) in arrival order
TICKETS = [
    ("TCK-A-1", "R-1", "BK-1", "The driver kept staring at me and followed me off the bus."),
    ("TCK-A-2", "R-1", "BK-1", "Following up on my earlier complaint about the driver. <b>Please</b> act."),
    ("TCK-A-3", "R-1", None, "Also my AC was weak last week."),
    ("TCK-B-1", "R-2", None, "As I told you before, the bus was late again."),
    ("TCK-C-1", "R-3", None, "Lovely trip today."),
]
OUTPUTS = {
    "TCK-A-1": output(intent="service_complaint", intent_quote="followed me off the bus",
                      facts={"unwanted_contact_or_harassment": "followed me off the bus"}),
    "TCK-A-2": output(intent="service_complaint", intent_quote="Following up on my earlier complaint",
                      facts={"references_prior_contact": "Following up on my earlier complaint"}),
    "TCK-A-3": output(intent="service_complaint", intent_quote="my AC was weak"),
    "TCK-B-1": output(intent="service_complaint", intent_quote="the bus was late again",
                      facts={"references_prior_contact": "As I told you before"}),
    "TCK-C-1": output(intent="positive_feedback", intent_quote="Lovely trip today."),
}
JUDGED = {
    ("TCK-A-1", "TCK-A-2"): Judgement(Relationship.SAME, "same driver, same trip",
                                      "followed me off the bus", "my earlier complaint about the driver",
                                      "fixed-judge"),
    ("TCK-A-1", "TCK-A-3"): Judgement(Relationship.SEPARATE, "different problem", judged_by="fixed-judge"),
    ("TCK-A-2", "TCK-A-3"): Judgement(Relationship.UNCERTAIN, "could be the same trip",
                                      "<b>Please</b> act", "AC was weak", "fixed-judge"),
}


class FixedJudge:
    name = "fixed-judge"

    def judge(self, earlier, later):
        return JUDGED[(earlier.ticket_id, later.ticket_id)]


@pytest.fixture
def ws(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    rows = [{"ticket_id": t, "channel": "app", "created_at": "2026-06-10T09:00:00+05:30", "rider_id": r,
             "rider_name": "Test Rider", "contact": "x@example.test", "subject": "", "body": b,
             **({"booking_ref": bk} if bk else {})} for t, r, bk, b in TICKETS]
    (data / "tickets.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    (data / "trips.csv").write_text(TRIP_HEADER + "\n")
    monkeypatch.setattr(pipeline, "UnavailableExtractor", lambda: ScriptedExtractor(OUTPUTS))
    monkeypatch.setattr(pipeline, "UncertainJudge", FixedJudge)
    with Workspace(run(Mode.OFFLINE, data_dir=data, runs_dir=tmp_path / "runs"), tmp_path / "a.jsonl",
                   FakeClock()) as w:
        yield w


def panel(ws, tid):
    r = TestClient(create_app(ws)).get(f"/tickets/{tid}")
    assert r.status_code == 200
    start = r.text.index('data-slot="related"')
    return r.text[start:r.text.index("</section>", start)]


def rows(html):
    """Incident table rows as {ticket: [cells]}."""
    body = html.split("<tbody>")[1].split("</tbody>")[0]
    out = {}
    for tr in body.split("<tr")[1:]:
        cells = [c.split("</td>")[0] for c in tr.split("<td>")[1:]]
        text = [re.sub(r"<[^>]+>", "", c).strip() for c in cells]
        out[text[0].split(" ")[0]] = text
    return out


def test_incident_members_show_their_own_and_the_incident_priority(ws):
    assert ws.outcomes["TCK-A-2"].own.priority.value != "P1"  # raised only by grouping
    html = panel(ws, "TCK-A-2")
    assert "Incident TCK-A-1 · incident priority" in html and 'prio-p1">P1</span>' in html
    r = rows(html)
    assert set(r) == {"TCK-A-1", "TCK-A-2"}  # A-3 is only an uncertain link, not a member
    assert r["TCK-A-1"][2:4] == ["P1", "P1"]
    assert r["TCK-A-2"][2] == ws.outcomes["TCK-A-2"].own.priority.value and r["TCK-A-2"][3] == "P1"
    assert r["TCK-A-1"][1] == "2026-06-10 09:00"  # the rider's send time in local time, not the run's stamp
    assert "TCK-A-2 (this ticket)" in html and '<a href="/tickets/TCK-A-1">' in html
    assert "Same incident" in html and "same driver, same trip" in html


def test_uncertain_link_is_shown_on_both_tickets_and_looks_different(ws):
    for this, other in (("TCK-A-2", "TCK-A-3"), ("TCK-A-3", "TCK-A-2")):
        html = panel(ws, this)
        item = html[html.index('class="link link-uncertain"'):]
        item = item[:item.index("</li>")]
        assert f'<a href="/tickets/{other}">' in item and "Possible link — uncertain, kept separate" in item
    assert 'class="link link-same"' not in panel(ws, "TCK-A-3")
    assert ws.outcomes["TCK-A-3"].incident_id == "TCK-A-3"  # not grouped


def test_separate_pairs_are_not_links(ws):
    html = panel(ws, "TCK-A-3")
    head, details = html.split("<details>")
    assert "TCK-A-1" not in head and "Judged separate" in details and "different problem" in details


def test_earlier_contact_none_found_where_it_applies(ws):
    assert "References earlier contact: <strong>none found</strong>" in panel(ws, "TCK-B-1")
    assert "none found" not in panel(ws, "TCK-A-2")  # refers back, and A-1 was found
    assert "none found" not in panel(ws, "TCK-C-1")  # never referred back
    assert "No related tickets" in panel(ws, "TCK-C-1")


def test_rider_quotes_in_links_are_escaped(ws):
    # The quote is this ticket's on TCK-A-2 and the other ticket's on TCK-A-3: both are escaped.
    for tid, label in (("TCK-A-2", "This ticket: "), ("TCK-A-3", "TCK-A-2: ")):
        html = panel(ws, tid)
        assert "<b>Please</b>" not in html
        assert f'{label}<q class="rider-text">&lt;b&gt;Please&lt;/b&gt; act</q>' in html


def test_the_panel_is_its_own_fragment(ws):
    r = TestClient(create_app(ws)).get("/tickets/TCK-A-2/panels/related")
    assert r.status_code == 200 and "<html" not in r.text and "Incident TCK-A-1" in r.text
