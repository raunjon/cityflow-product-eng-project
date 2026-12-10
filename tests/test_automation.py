"""Automation framework tests (triage-policy §7, D1–D6). All tickets and data here are synthetic
fixtures, not supplied tickets."""
from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta

import pytest

from cityflo_triage.automation import (ALLOW_LIST, AutomationConfig, Resolution, assess_eligibility,
                                       build_engine)
from cityflo_triage.automation.contracts import (ApprovedAnswer, Booking, BookingStatus, DataStatus,
                                                 VehicleLocation)
from cityflo_triage.automation.handlers import IST, resolve_date
from cityflo_triage.domain import Intent, Priority, Ticket, TriageView
from tests.fixtures.providers import (BrokenTrackingProvider, FixtureBookingProvider,
                                      FixtureKnowledgeBase, FixtureTrackingProvider, SlowBookingProvider)

NOW = datetime(2030, 1, 15, 8, 30, tzinfo=IST)
TODAY = NOW.date()


def ticket(channel="app", booking_ref=None, created=NOW - timedelta(minutes=5)) -> Ticket:
    return Ticket(ticket_id="TCK-FX-001", channel=channel, created_at=created, rider_id="R-9001",
                  body="(synthetic)", ingested_at=created, booking_ref=booking_ref)


def view(intent: Intent, priority=Priority.P3, **kw) -> TriageView:
    return TriageView(ticket_id="TCK-FX-001", priority=priority, intent=intent, **kw)


def booking(ref="BK-90001", day=TODAY, status=BookingStatus.CONFIRMED) -> Booking:
    return Booking(ref, "R-9001", day, "Fixture Route A → B",
                   datetime.combine(day, datetime.min.time(), IST) + timedelta(hours=8), status)


def engine(**kw):
    return build_engine(clock=lambda: NOW, **kw)


# --- invariants: safety and money are never automated -------------------------------------

@pytest.mark.parametrize("intent", sorted(ALLOW_LIST))
@pytest.mark.parametrize("override", [
    dict(priority=Priority.P1),
    dict(priority=Priority.UNASSESSED),
    dict(safety_facts=frozenset({"minor_involved"})),
    dict(safety_net_hit=True),
    dict(billing_dispute=True),
    dict(manipulation_attempt=True),
    dict(mixed_request=True),
    dict(follow_up_to_open_human_ticket=True),
])
def test_blocking_gates_hand_every_allow_listed_intent_to_a_human(intent, override):
    kb = FixtureKnowledgeBase({"pickup_change": ApprovedAnswer("pickup_change", "v1", "x", "fixture")}, as_of=NOW)
    e = engine(bookings=FixtureBookingProvider((booking(),), as_of=NOW),
               tracking=FixtureTrackingProvider(VehicleLocation("BK-90001", "near", NOW), as_of=NOW, independent=True),
               knowledge=kb)
    v = replace(view(intent, booking_date_reference="today"), **override)
    rec = e.run(ticket(), v)
    assert rec.resolution is Resolution.HANDED_TO_HUMAN
    assert rec.reply is None
    assert rec.priority == v.priority  # D1: priority is never changed by automation


@pytest.mark.parametrize("intent", [Intent.REFUND_CLAIM, Intent.PICKUP_CHANGE_REQUEST, Intent.SERVICE_COMPLAINT,
                                    Intent.ACCOUNT_QUERY, Intent.LOST_ITEM, Intent.OTHER, None])
def test_intents_off_the_allow_list_are_not_eligible(intent):
    assert not assess_eligibility(view(intent)).eligible


def test_engine_rejects_handlers_for_intents_off_the_allow_list():
    from cityflo_triage.automation import AutomationEngine
    from cityflo_triage.automation.handlers import PositiveFeedbackHandler
    with pytest.raises(ValueError):
        AutomationEngine({Intent.REFUND_CLAIM: PositiveFeedbackHandler()})


# --- the app's default wiring fabricates nothing -------------------------------------------

@pytest.mark.parametrize("intent", [Intent.BOOKING_STATUS_QUERY, Intent.PICKUP_CHANGE_PROCESS_QUESTION,
                                    Intent.WHERE_IS_MY_BUS])
def test_default_providers_are_unavailable_and_keep_priority(intent):
    v = view(intent, priority=Priority.P2, booking_date_reference="today")
    rec = engine().run(ticket(), v)
    assert rec.data_status is DataStatus.UNAVAILABLE
    assert rec.resolution is Resolution.HANDED_TO_HUMAN and rec.priority is Priority.P2


def test_positive_feedback_needs_no_provider_and_has_no_ratings_line():
    rec = engine().run(ticket(channel="email"), view(Intent.POSITIVE_FEEDBACK))
    assert rec.resolution is Resolution.AUTO_RESPONDED
    assert "star" not in rec.reply.text.lower() and "rate" not in rec.reply.text.lower()


# --- booking status ----------------------------------------------------------------------

def test_booking_confirmed_success_path_is_marked_as_fixture_data():
    rec = engine(bookings=FixtureBookingProvider((booking(day=TODAY + timedelta(days=1)),), as_of=NOW)).run(
        ticket(), view(Intent.BOOKING_STATUS_QUERY, booking_date_reference="tomorrow"))
    assert rec.resolution is Resolution.AUTO_RESPONDED
    assert "BK-90001" in rec.reply.text and "confirmed" in rec.reply.text
    assert rec.uses_fixture_data


@pytest.mark.parametrize("bookings,ref,expected", [
    ((), "today", DataStatus.NOT_FOUND),
    ((booking("BK-1"), booking("BK-2")), "today", DataStatus.AMBIGUOUS),
    ((booking(status=BookingStatus.PENDING),), "today", DataStatus.AMBIGUOUS),
    ((booking(),), None, DataStatus.AMBIGUOUS),
])
def test_booking_lookup_failures_go_to_a_human(bookings, ref, expected):
    rec = engine(bookings=FixtureBookingProvider(bookings, as_of=NOW)).run(
        ticket(), view(Intent.BOOKING_STATUS_QUERY, booking_date_reference=ref))
    assert rec.data_status is expected and rec.resolution is Resolution.HANDED_TO_HUMAN


def test_stale_booking_data_is_not_used():
    rec = engine(bookings=FixtureBookingProvider((booking(),), as_of=NOW - timedelta(hours=1))).run(
        ticket(), view(Intent.BOOKING_STATUS_QUERY, booking_date_reference="today"))
    assert rec.data_status is DataStatus.STALE


def test_identity_gate_blocks_before_any_lookup():
    provider = FixtureBookingProvider((booking(),), as_of=NOW)
    rec = engine(bookings=provider).run(ticket(channel="email"),
                                        view(Intent.BOOKING_STATUS_QUERY, booking_date_reference="today"))
    assert rec.data_status is DataStatus.UNVERIFIED_IDENTITY
    assert provider.calls == []  # personal data never fetched (D3)


def test_authenticated_channels_are_configuration():
    cfg = AutomationConfig(authenticated_channels=frozenset({"app", "email"}))
    rec = build_engine(bookings=FixtureBookingProvider((booking(),), as_of=NOW), config=cfg, clock=lambda: NOW).run(
        ticket(channel="email"), view(Intent.BOOKING_STATUS_QUERY, booking_date_reference="today"))
    assert rec.resolution is Resolution.AUTO_RESPONDED


def test_slow_provider_times_out_to_unavailable():
    cfg = AutomationConfig(timeout_s=0.1)
    rec = build_engine(bookings=SlowBookingProvider(), config=cfg, clock=lambda: NOW).run(
        ticket(), view(Intent.BOOKING_STATUS_QUERY, booking_date_reference="today"))
    assert rec.data_status is DataStatus.UNAVAILABLE and "timed out" in rec.detail


# --- pickup process ----------------------------------------------------------------------

def test_pickup_process_uses_only_approved_answer_text():
    kb = FixtureKnowledgeBase({"pickup_change": ApprovedAnswer("pickup_change", "v3", "FIXTURE ANSWER", "fixture")},
                              as_of=NOW)
    rec = engine(knowledge=kb).run(ticket(channel="whatsapp"), view(Intent.PICKUP_CHANGE_PROCESS_QUESTION))
    assert rec.resolution is Resolution.AUTO_RESPONDED and rec.reply.text == "FIXTURE ANSWER"


def test_pickup_process_without_an_approved_answer_goes_to_a_human():
    rec = engine(knowledge=FixtureKnowledgeBase()).run(ticket(), view(Intent.PICKUP_CHANGE_PROCESS_QUESTION))
    assert rec.data_status is DataStatus.NOT_FOUND and rec.resolution is Resolution.HANDED_TO_HUMAN


# --- where is my bus ---------------------------------------------------------------------

def bus_engine(independent=False, as_of=NOW, eta=NOW + timedelta(minutes=6), bookings=None):
    return engine(bookings=FixtureBookingProvider(bookings or (booking(),), as_of=NOW),
                  tracking=FixtureTrackingProvider(VehicleLocation("BK-90001", "two stops away", eta),
                                                   as_of=as_of, independent=independent))


def test_bus_location_success_path():
    rec = bus_engine().run(ticket(), view(Intent.WHERE_IS_MY_BUS, priority=Priority.P2))
    assert rec.resolution is Resolution.AUTO_RESPONDED and "two stops away" in rec.reply.text


def test_disputed_tracking_is_not_answered_from_the_same_feed():
    rec = bus_engine(independent=False).run(
        ticket(), view(Intent.WHERE_IS_MY_BUS, priority=Priority.P2, disputes_app_information=True))
    assert rec.data_status is DataStatus.CONTRADICTED and rec.priority is Priority.P2


def test_disputed_tracking_can_be_answered_from_an_independent_source():
    rec = bus_engine(independent=True).run(
        ticket(), view(Intent.WHERE_IS_MY_BUS, priority=Priority.P2, disputes_app_information=True))
    assert rec.resolution is Resolution.AUTO_RESPONDED


def test_stale_tracking_is_not_used():
    rec = bus_engine(as_of=NOW - timedelta(minutes=10)).run(ticket(), view(Intent.WHERE_IS_MY_BUS, priority=Priority.P2))
    assert rec.data_status is DataStatus.STALE


def test_bus_needs_exactly_one_confirmed_booking_today():
    rec = bus_engine(bookings=(booking("BK-1"), booking("BK-2"))).run(
        ticket(), view(Intent.WHERE_IS_MY_BUS, priority=Priority.P2))
    assert rec.data_status is DataStatus.AMBIGUOUS


def test_tracking_provider_error_becomes_unavailable():
    e = engine(bookings=FixtureBookingProvider((booking(),), as_of=NOW), tracking=BrokenTrackingProvider())
    rec = e.run(ticket(), view(Intent.WHERE_IS_MY_BUS, priority=Priority.P2))
    assert rec.data_status is DataStatus.UNAVAILABLE and rec.priority is Priority.P2


def test_resolve_date_is_relative_to_when_the_rider_wrote():
    late_evening = datetime(2030, 1, 15, 23, 50, tzinfo=IST)
    assert resolve_date("tomorrow", late_evening) == date(2030, 1, 16)
    assert resolve_date("2030-02-01", late_evening) == date(2030, 2, 1)
    assert resolve_date("next week", late_evening) is None
