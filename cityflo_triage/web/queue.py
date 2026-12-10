"""Queue order and rows for the agent UI. Pure functions of the run and the projected state."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime

from ..automation.framework import Resolution
from ..domain import Priority
from ..rules import PriorityDecision, queue_key
from ..triage import TriageOutcome
from ..workspace import TicketState, Workspace


@dataclass(frozen=True)
class QueueRow:
    ticket_id: str
    channel: str
    age: str
    priority: Priority
    assessed_priority: Priority
    overridden: bool
    intent: str
    reason: str
    claimed_by: str | None
    automated: bool
    refund: bool
    incident_id: str | None  # shown only when the incident groups more than one ticket


def effective_key(o: TriageOutcome, s: TicketState) -> tuple:
    """`rules.queue_key` on the priority after human overrides. The within-section flags (ongoing,
    journey enquiry) belong to the assessed section, so they are kept only while it still applies."""
    d = o.final if s.priority is o.final.priority else PriorityDecision(s.priority, o.final.reasons)
    return queue_key(o.ticket, d)


def is_automated(o: TriageOutcome) -> bool:
    return bool(o.automation and o.automation.resolution is Resolution.AUTO_RESPONDED)


def needs_human(o: TriageOutcome, s: TicketState) -> bool:
    """Open and not handled by automation. A P1 always needs a human, whatever automation recorded."""
    return not s.resolved_by and (s.priority is Priority.P1 or not is_automated(o))


def ordered(ws: Workspace, states: dict[str, TicketState]) -> list[str]:
    return sorted(states, key=lambda tid: effective_key(ws.outcomes[tid], states[tid]))


def next_order(ws: Workspace):
    """The order Next works through, computed from the states it is given (under the claim lock)."""
    return lambda states: [tid for tid in ordered(ws, states) if needs_human(ws.outcomes[tid], states[tid])]


def _age(now: datetime, then: datetime) -> str:
    secs = max(0, int((now - then).total_seconds()))
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if secs >= size:
            return f"{secs // size}{unit}"
    return f"{secs}s"


def reason_text(o: TriageOutcome, s: TicketState) -> str:
    if s.overridden and s.overrides:
        last = s.overrides[-1].payload
        code = last.get("reason_code") or "raised"
        return f"changed by {s.overrides[-1].actor} ({code})"
    if not o.final.reasons:
        return ""
    # The reason that set the priority: incident grouping appends a raise after the ticket's own
    # reasons, so a raised ticket shows the raise; otherwise the first (deciding) rule.
    r = o.final.reasons[-1] if o.final.priority is not o.own.priority else o.final.reasons[0]
    return f"{r.rule}: {r.detail}" if r.detail else r.rule


def rows(ws: Workspace, include_automated: bool = False) -> list[QueueRow]:
    states, now = ws.states(), ws.clock.now()
    sizes = Counter(o.incident_id for o in ws.outcomes.values())
    out = []
    for tid in ordered(ws, states):
        o, s = ws.outcomes[tid], states[tid]
        if s.resolved_by:
            continue
        if not include_automated and not needs_human(o, s):
            continue
        intent = o.validated.intent if o.validated and o.validated.intent else None
        out.append(QueueRow(
            ticket_id=tid, channel=o.ticket.channel, age=_age(now, o.ticket.ingested_at), priority=s.priority,
            assessed_priority=s.assessed_priority, overridden=s.overridden,
            intent=str(intent) if intent else "not assessed", reason=reason_text(o, s), claimed_by=s.claimed_by,
            automated=is_automated(o), refund=tid in ws.run.refunds,
            incident_id=o.incident_id if sizes[o.incident_id] > 1 else None))
    return out
