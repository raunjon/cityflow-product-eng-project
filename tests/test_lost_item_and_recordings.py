"""Task A (docs/fixes-plan.md): lost-item urgency (triage policy v0.1, F4) and versioned recordings.
Synthetic tickets only; the dates are relative to the ticket's own send time."""
from __future__ import annotations

import hashlib
from dataclasses import replace
from datetime import timedelta

import pytest

from cityflo_triage import recordings
from cityflo_triage.domain import Priority
from cityflo_triage.extraction import validate
from cityflo_triage.rules import TriageConfig, decide
from cityflo_triage.safety_net import SafetyNet
from tests.helpers import make_ticket, output

NET = SafetyNet()
CFG = TriageConfig.load()
BODY = "I think I left my black umbrella on the evening bus."


def lost(journey=None, quote="", body=BODY, sent=None, facts=None):
    t = make_ticket(body=body)
    if sent is not None:
        t = replace(t, created_at=sent, ingested_at=sent)
    v = validate(t, output(intent="lost_item", intent_quote="left my black umbrella", booking_date=journey,
                           booking_quote=quote, facts=facts))
    return decide(v, NET.scan(t), t, CFG)


def day(t, n):  # an ISO date n days from the ticket's own send day, in the policy's timezone
    return (t.created_at.astimezone(CFG.tz) + timedelta(days=n)).date().isoformat()


T = make_ticket()


@pytest.mark.parametrize("journey", ["today", "yesterday", "__d0", "__d-1"])
def test_a_recent_lost_item_is_p2(journey):
    journey = day(T, int(journey[3:])) if journey.startswith("__d") else journey
    d = lost(journey, quote="evening bus")
    assert d.priority is Priority.P2 and d.reasons[0].rule == "P2_LOST_ITEM_RECENT"


@pytest.mark.parametrize("days_ago", [2, 3, 30])
def test_a_lost_item_older_than_the_window_is_p3(days_ago):
    d = lost(day(T, -days_ago), quote="evening bus")
    assert d.priority is Priority.P3 and d.reasons[0].rule == "P3_LOST_ITEM_OLDER"
    assert f"{days_ago} days" in d.reasons[0].detail


@pytest.mark.parametrize("journey", [None, "", "last week", "2026-13-40", "someday"])
def test_a_missing_or_ambiguous_journey_date_is_p2(journey):
    d = lost(journey)
    assert d.priority is Priority.P2 and d.reasons[0].rule == "P2_LOST_ITEM_DATE_UNKNOWN"
    assert "treated as recent" in d.reasons[0].detail


@pytest.mark.parametrize("journey", ["tomorrow", "__d2"])
def test_a_future_journey_date_is_p2_and_flagged(journey):
    journey = day(T, 2) if journey == "__d2" else journey
    d = lost(journey, quote="evening bus")
    assert d.priority is Priority.P2 and d.reasons[0].rule == "P2_LOST_ITEM_DATE_INCONSISTENT"
    assert "JOURNEY_DATE_INCONSISTENT" in d.reasons[0].detail


def test_the_window_is_configurable():
    t = make_ticket(body=BODY)
    v = validate(t, output(intent="lost_item", intent_quote="left my black umbrella", booking_date=day(t, -3),
                           booking_quote="evening bus"))
    assert decide(v, NET.scan(t), t, replace(CFG, lost_item_recent_days=3)).priority is Priority.P2
    assert decide(v, NET.scan(t), t, replace(CFG, lost_item_recent_days=0)).priority is Priority.P3


def test_without_a_ticket_the_date_cannot_be_placed_and_is_p2():
    t = make_ticket(body=BODY)
    v = validate(t, output(intent="lost_item", intent_quote="left my black umbrella", booking_date="today",
                           booking_quote="evening bus"))
    assert decide(v, NET.scan(t)).reasons[0].rule == "P2_LOST_ITEM_DATE_UNKNOWN"


def test_safety_still_wins_and_other_intents_are_unchanged():
    d = lost(day(T, -10), quote="evening bus", body=BODY + " A man followed me off the bus.",
             facts={"unwanted_contact_or_harassment": "A man followed me off the bus."})
    assert d.priority is Priority.P1
    t = make_ticket(body="The AC was weak today.")
    v = validate(t, output(intent="service_complaint", intent_quote="The AC was weak", booking_date="today",
                           booking_quote="today"))
    assert decide(v, NET.scan(t), t, CFG).priority is Priority.P3


def test_the_ticket_send_time_is_used_and_ingestion_is_the_fallback():
    late = T.created_at + timedelta(days=5)
    t = replace(make_ticket(body=BODY), ingested_at=late)  # sent on T0, received five days later
    v = validate(t, output(intent="lost_item", intent_quote="left my black umbrella", booking_date="today",
                           booking_quote="evening bus"))
    assert decide(v, NET.scan(t), t, CFG).reasons[0].detail.startswith("journey 0 days before")
    t2 = replace(t, created_at=None)
    v2 = validate(t2, output(intent="lost_item", intent_quote="left my black umbrella", booking_date=day(T, 0),
                             booking_quote="evening bus"))
    assert decide(v2, NET.scan(t2), t2, CFG).priority is Priority.P3  # 5 days before the fallback time


# --- versioned recordings --------------------------------------------------------------------

def test_baseline_versions_keep_their_original_paths(tmp_path):
    p = recordings.paths(tmp_path, extract="extract/v1", claims="claims/v1")
    assert p == {"extractions": tmp_path / "extractions.jsonl", "judgements": tmp_path / "judgements.jsonl",
                 "claims": tmp_path / "claims.jsonl"}


def test_new_versions_get_their_own_folders(tmp_path):
    p = recordings.paths(tmp_path, extract="extract/v2", claims="claims/v2")
    assert p["extractions"] == tmp_path / "recordings" / "extract-v2" / "extractions.jsonl"
    assert p["judgements"] == tmp_path / "recordings" / "extract-v2" / "judgements.jsonl"
    assert p["claims"] == tmp_path / "recordings" / "claims-v2" / "claims.jsonl"


def test_live_recording_never_touches_baseline_files(tmp_path):
    for name in ("extractions.jsonl", "judgements.jsonl", "claims.jsonl"):
        (tmp_path / name).write_text('{"frozen": true}\n')
    before = {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in tmp_path.iterdir()}
    with pytest.raises(recordings.FrozenRecording):
        recordings.prepare_live(recordings.paths(tmp_path, extract="extract/v1", claims="claims/v1"))
    p = recordings.paths(tmp_path, extract="extract/v2", claims="claims/v2")
    recordings.prepare_live(p)
    p["extractions"].write_text("one\n")
    recordings.prepare_live(p)  # a second live run keeps the earlier recording as .previous
    assert p["extractions"].with_suffix(".previous.jsonl").read_text() == "one\n"
    after = {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in tmp_path.iterdir() if f.is_file()}
    assert after == before
