"""Automation framework (triage-policy §7, D1–D6).

eligibility (pure rules) → identity gate → time-boxed handler → AutomationRecord.
Automation never changes priority or queue position: the record carries the priority it was
given, and a ticket not answered goes to the human queue unchanged.
"""
from __future__ import annotations

import concurrent.futures as cf
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from typing import Callable, Mapping

from ..domain import Intent, Priority, Ticket, TriageView
from .contracts import (BookingProvider, DataStatus, KnowledgeBaseProvider, LiveTrackingProvider,
                        Provenance)
from .handlers import (BookingStatusHandler, Handler, HandlerContext, PickupProcessHandler,
                       PositiveFeedbackHandler, WhereIsMyBusHandler)
from .providers import (UnavailableBookingProvider, UnavailableKnowledgeBaseProvider,
                        UnavailableLiveTrackingProvider)
from .templates import RenderedReply

ALLOW_LIST: frozenset[Intent] = frozenset({
    Intent.POSITIVE_FEEDBACK,
    Intent.BOOKING_STATUS_QUERY,
    Intent.PICKUP_CHANGE_PROCESS_QUESTION,
    Intent.WHERE_IS_MY_BUS,
})


class Resolution(StrEnum):
    AUTO_RESPONDED = "AUTO_RESPONDED"
    HANDED_TO_HUMAN = "HANDED_TO_HUMAN"


@dataclass(frozen=True)
class Eligibility:
    eligible: bool
    reason: str


@dataclass(frozen=True)
class AutomationConfig:
    # Assumption (D3): tickets from the app arrive from a logged-in account. Configurable.
    authenticated_channels: frozenset[str] = frozenset({"app"})
    timeout_s: float = 3.0
    max_age: Mapping[str, timedelta] = field(default_factory=lambda: {
        "booking": timedelta(minutes=10),
        "tracking": timedelta(minutes=2),
    })


@dataclass(frozen=True)
class AutomationRecord:
    """Everything needed to reconstruct the automation decision (audit trail)."""

    ticket_id: str
    priority: Priority  # as assigned by triage; never modified here
    eligibility: Eligibility
    resolution: Resolution
    data_status: DataStatus | None = None
    handler: str | None = None
    reply: RenderedReply | None = None
    provenance: tuple[Provenance, ...] = ()
    detail: str = ""
    attempted_at: datetime | None = None

    @property
    def uses_fixture_data(self) -> bool:
        return any(p.source.startswith("FIXTURE:") for p in self.provenance)


def assess_eligibility(view: TriageView) -> Eligibility:
    """Pure gates (triage-policy §7.2). Never looks at provider data."""
    if view.priority in (Priority.P1, Priority.UNASSESSED):
        return Eligibility(False, f"priority {view.priority}")
    if view.safety_facts:
        return Eligibility(False, "safety fact present: " + ",".join(sorted(view.safety_facts)))
    if view.safety_net_hit:
        return Eligibility(False, "safety-net hit")
    if view.billing_dispute:
        return Eligibility(False, "billing dispute")
    if view.intent is Intent.REFUND_CLAIM:
        return Eligibility(False, "refund claim")
    if view.manipulation_attempt:
        return Eligibility(False, "manipulation attempt flagged")
    if view.intent not in ALLOW_LIST:
        return Eligibility(False, f"intent {view.intent} not on allow-list")
    if view.mixed_request:
        return Eligibility(False, "complaint or second request mixed in")
    if view.follow_up_to_open_human_ticket:
        return Eligibility(False, "follow-up to an open human-handled ticket")
    return Eligibility(True, f"intent {view.intent} on allow-list; all gates passed")


class AutomationEngine:
    def __init__(self, handlers: Mapping[Intent, Handler], config: AutomationConfig | None = None,
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)):
        unknown = set(handlers) - ALLOW_LIST
        if unknown:
            raise ValueError(f"handlers for intents not on the allow-list: {sorted(unknown)}")
        self.handlers = dict(handlers)
        self.config = config or AutomationConfig()
        self.clock = clock

    def run(self, ticket: Ticket, view: TriageView) -> AutomationRecord:
        now = self.clock()
        eligibility = assess_eligibility(view)
        base = dict(ticket_id=ticket.ticket_id, priority=view.priority, eligibility=eligibility, attempted_at=now)
        if not eligibility.eligible:
            return AutomationRecord(**base, resolution=Resolution.HANDED_TO_HUMAN, detail="not eligible")
        handler = self.handlers.get(view.intent)
        if handler is None:
            return AutomationRecord(**base, resolution=Resolution.HANDED_TO_HUMAN,
                                    data_status=DataStatus.UNAVAILABLE, detail="no handler configured")
        name = type(handler).__name__
        if handler.discloses_personal_data and ticket.channel not in self.config.authenticated_channels:
            # Checked before any lookup, so personal data is never even fetched (D3).
            return AutomationRecord(**base, resolution=Resolution.HANDED_TO_HUMAN, handler=name,
                                    data_status=DataStatus.UNVERIFIED_IDENTITY,
                                    detail=f"channel {ticket.channel!r} is not authenticated")
        ctx = HandlerContext(now=now, max_age=self.config.max_age)
        pool = cf.ThreadPoolExecutor(max_workers=1)
        try:
            outcome = pool.submit(handler.attempt, ticket, view, ctx).result(timeout=self.config.timeout_s)
        except cf.TimeoutError:
            return AutomationRecord(**base, resolution=Resolution.HANDED_TO_HUMAN, handler=name,
                                    data_status=DataStatus.UNAVAILABLE,
                                    detail=f"timed out after {self.config.timeout_s}s")
        except Exception as exc:  # a provider failure must never block the human queue
            return AutomationRecord(**base, resolution=Resolution.HANDED_TO_HUMAN, handler=name,
                                    data_status=DataStatus.UNAVAILABLE, detail=f"error: {type(exc).__name__}")
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        answered = outcome.status is DataStatus.OK and outcome.reply is not None
        return AutomationRecord(**base, handler=name, data_status=outcome.status,
                                resolution=Resolution.AUTO_RESPONDED if answered else Resolution.HANDED_TO_HUMAN,
                                reply=outcome.reply if answered else None,
                                provenance=tuple(p for p in outcome.provenance if p is not None),
                                detail=outcome.detail)


def build_engine(bookings: BookingProvider | None = None, tracking: LiveTrackingProvider | None = None,
                 knowledge: KnowledgeBaseProvider | None = None, config: AutomationConfig | None = None,
                 clock: Callable[[], datetime] | None = None) -> AutomationEngine:
    """Wire the allow-listed handlers. With no providers given, every lookup is UNAVAILABLE,
    which is what the app runs with."""
    bookings = bookings or UnavailableBookingProvider()
    tracking = tracking or UnavailableLiveTrackingProvider()
    knowledge = knowledge or UnavailableKnowledgeBaseProvider()
    handlers: dict[Intent, Handler] = {
        Intent.POSITIVE_FEEDBACK: PositiveFeedbackHandler(),
        Intent.BOOKING_STATUS_QUERY: BookingStatusHandler(bookings),
        Intent.PICKUP_CHANGE_PROCESS_QUESTION: PickupProcessHandler(knowledge),
        Intent.WHERE_IS_MY_BUS: WhereIsMyBusHandler(bookings, tracking),
    }
    kwargs = {"clock": clock} if clock else {}
    return AutomationEngine(handlers, config, **kwargs)
