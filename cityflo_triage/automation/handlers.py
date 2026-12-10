"""One handler per allow-listed intent (triage-policy §7.3, D2).

A handler only turns provider data into a DataStatus and, on OK, a rendered template.
It never decides eligibility (framework.py does) and never reads raw ticket text into a reply.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Mapping, Protocol

from ..domain import Intent, Ticket, TriageView
from . import templates as T
from .contracts import (BookingProvider, BookingStatus, DataStatus, KnowledgeBaseProvider,
                        LiveTrackingProvider, Provenance, ProviderResult)
from .templates import RenderedReply

IST = timezone(timedelta(hours=5, minutes=30))


@dataclass(frozen=True)
class HandlerContext:
    now: datetime
    max_age: Mapping[str, timedelta]  # per data kind: "booking", "tracking"


@dataclass(frozen=True)
class HandlerOutcome:
    status: DataStatus
    reply: RenderedReply | None = None
    provenance: tuple[Provenance, ...] = ()
    detail: str = ""


class Handler(Protocol):
    intent: Intent
    discloses_personal_data: bool  # True → identity gate applies (D3)

    def attempt(self, ticket: Ticket, view: TriageView, ctx: HandlerContext) -> HandlerOutcome: ...


def fmt(dt: datetime) -> str:
    return dt.astimezone(IST).strftime("%d %b %Y, %H:%M IST")


def _fresh(result: ProviderResult, kind: str, ctx: HandlerContext) -> HandlerOutcome | None:
    """Return a non-OK outcome if the result can't be used; None if it is usable."""
    if result.status is not DataStatus.OK:
        return HandlerOutcome(result.status, detail=result.detail)
    if result.provenance is None:
        return HandlerOutcome(DataStatus.UNAVAILABLE, detail=f"{kind}: no provenance")
    age = ctx.now - result.provenance.as_of
    if age > ctx.max_age[kind]:
        return HandlerOutcome(DataStatus.STALE, provenance=(result.provenance,),
                              detail=f"{kind} data is {int(age.total_seconds())}s old")
    return None


def resolve_date(reference: str | None, anchor: datetime | None) -> date | None:
    """Resolve "today"/"tomorrow"/ISO date against when the rider wrote the ticket."""
    if not reference or anchor is None:
        return None
    base = anchor.astimezone(IST).date()
    ref = reference.strip().lower()
    if ref == "today":
        return base
    if ref == "tomorrow":
        return base + timedelta(days=1)
    try:
        return date.fromisoformat(ref)
    except ValueError:
        return None


class PositiveFeedbackHandler:
    intent = Intent.POSITIVE_FEEDBACK
    discloses_personal_data = False

    def attempt(self, ticket: Ticket, view: TriageView, ctx: HandlerContext) -> HandlerOutcome:
        return HandlerOutcome(DataStatus.OK, T.render(T.POSITIVE_FEEDBACK_ACK))


class BookingStatusHandler:
    intent = Intent.BOOKING_STATUS_QUERY
    discloses_personal_data = True

    def __init__(self, bookings: BookingProvider):
        self.bookings = bookings

    def attempt(self, ticket: Ticket, view: TriageView, ctx: HandlerContext) -> HandlerOutcome:
        target = resolve_date(view.booking_date_reference, ticket.created_at)
        if target is None:
            return HandlerOutcome(DataStatus.AMBIGUOUS, detail="no definite booking date in the ticket")
        result = self.bookings.bookings_for(ticket.rider_id, target)
        if (bad := _fresh(result, "booking", ctx)) is not None:
            return bad
        found = result.value or ()
        prov = (result.provenance,)
        if not found:
            return HandlerOutcome(DataStatus.NOT_FOUND, provenance=prov, detail=f"no booking on {target}")
        if len(found) > 1:
            return HandlerOutcome(DataStatus.AMBIGUOUS, provenance=prov, detail=f"{len(found)} bookings on {target}")
        b = found[0]
        if b.status is BookingStatus.PENDING:
            return HandlerOutcome(DataStatus.AMBIGUOUS, provenance=prov, detail="booking status is pending")
        if b.status is BookingStatus.CONFIRMED:
            reply = T.render(T.BOOKING_CONFIRMED, booking_ref=b.booking_ref, route_name=b.route_name,
                             trip_date=b.trip_date.isoformat(), scheduled_pickup=fmt(b.scheduled_pickup))
        else:
            reply = T.render(T.BOOKING_NOT_CONFIRMED, booking_ref=b.booking_ref, route_name=b.route_name,
                             trip_date=b.trip_date.isoformat(), status=b.status.value)
        return HandlerOutcome(DataStatus.OK, reply, prov)


class PickupProcessHandler:
    intent = Intent.PICKUP_CHANGE_PROCESS_QUESTION
    discloses_personal_data = False  # a general process answer; the change itself stays human

    def __init__(self, knowledge: KnowledgeBaseProvider):
        self.knowledge = knowledge

    def attempt(self, ticket: Ticket, view: TriageView, ctx: HandlerContext) -> HandlerOutcome:
        result = self.knowledge.approved_answer(view.knowledge_topic or "pickup_change")
        if result.status is not DataStatus.OK or result.value is None:
            return HandlerOutcome(result.status if result.status is not DataStatus.OK else DataStatus.NOT_FOUND,
                                  detail=result.detail)
        a = result.value
        prov = (result.provenance,) if result.provenance else ()
        return HandlerOutcome(DataStatus.OK, T.render(T.KNOWLEDGE_ANSWER, answer_text=a.text), prov,
                              detail=f"approved answer {a.topic}@{a.version}")


class WhereIsMyBusHandler:
    intent = Intent.WHERE_IS_MY_BUS
    discloses_personal_data = True

    def __init__(self, bookings: BookingProvider, tracking: LiveTrackingProvider):
        self.bookings = bookings
        self.tracking = tracking

    def _booking(self, ticket: Ticket, ctx: HandlerContext):
        """The rider's booking for today from the booking system. A route named in free text is
        never used to pick a bus."""
        if ticket.created_at is None:
            return None, HandlerOutcome(DataStatus.AMBIGUOUS, detail="ticket has no valid created_at")
        result = self.bookings.bookings_for(ticket.rider_id, ticket.created_at.astimezone(IST).date())
        if (bad := _fresh(result, "booking", ctx)) is not None:
            return None, bad
        found = [b for b in (result.value or ()) if b.status is BookingStatus.CONFIRMED]
        if ticket.booking_ref:
            found = [b for b in found if b.booking_ref == ticket.booking_ref]
        if len(found) != 1:
            status = DataStatus.NOT_FOUND if not found else DataStatus.AMBIGUOUS
            return None, HandlerOutcome(status, provenance=(result.provenance,),
                                        detail=f"{len(found)} confirmed bookings today")
        return (found[0], result.provenance), None

    def attempt(self, ticket: Ticket, view: TriageView, ctx: HandlerContext) -> HandlerOutcome:
        got, bad = self._booking(ticket, ctx)
        if bad is not None:
            return bad
        booking, booking_prov = got
        result = self.tracking.locate(booking.booking_ref, ctx.now)
        if (bad := _fresh(result, "tracking", ctx)) is not None:
            return HandlerOutcome(bad.status, provenance=(booking_prov, *bad.provenance), detail=bad.detail)
        loc, prov = result.value, result.provenance
        if view.disputes_app_information and not prov.independent_of_rider_app:
            # D2: never repeat what the rider's app already shows them.
            return HandlerOutcome(DataStatus.CONTRADICTED, provenance=(booking_prov, prov),
                                  detail="rider disputes the app's tracking; no independent source")
        if loc.eta is None:
            return HandlerOutcome(DataStatus.NOT_FOUND, provenance=(booking_prov, prov), detail="no ETA")
        reply = T.render(T.BUS_LOCATION, booking_ref=booking.booking_ref, route_name=booking.route_name,
                         location=loc.description, as_of=fmt(prov.as_of), eta=fmt(loc.eta))
        return HandlerOutcome(DataStatus.OK, reply, (booking_prov, prov))
