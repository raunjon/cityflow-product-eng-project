"""Panel 8: the ticket's actions (change priority, add a note, resolve) and its audit timeline.

The timeline is generic over audit events: every record about this ticket, from the run's
assessment log and the persistent actions log, in time order, with its actor. Nothing here
interprets a record beyond labelling it, so a new event kind still shows (under its raw name)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from ...audit import DOWNGRADE_REASONS, EventKind
from ...domain import Priority

LABELS = {
    EventKind.TICKET_ASSESSED: "Assessed by the system",
    EventKind.P1_ALERT_RAISED: "P1 alert raised",
    EventKind.P1_REALERTED: "P1 re-alerted",
    EventKind.P1_ESCALATED: "P1 escalated to the support lead",
    EventKind.P1_ACKNOWLEDGED: "P1 alert acknowledged",
    EventKind.PRIORITY_CHANGED: "Priority changed",
    EventKind.NOTE_ADDED: "Note",
    EventKind.REFUND_DECIDED: "Refund decision",
    EventKind.TICKET_CLAIMED: "Claimed",
    EventKind.TICKET_RELEASED: "Released",
    EventKind.TICKET_RESOLVED: "Resolved",
    EventKind.TICKET_REOPENED: "Reopened",
    EventKind.REPLY_DELIVERED: "Reply delivered",
}
REASON_CODES = tuple(sorted(DOWNGRADE_REASONS))
SETTABLE = (Priority.P1, Priority.P2, Priority.P3)  # UNASSESSED is the system's state, never a human choice


@dataclass(frozen=True)
class Event:
    at_local: str
    kind: str
    label: str
    actor: str
    detail: str
    system: bool
    stale_reason: str


@dataclass(frozen=True)
class TimelineView:
    ticket_id: str
    priority: str
    assessed_priority: str
    overridden: bool
    claimed_by: str | None
    resolved: bool
    targets: tuple[str, ...]  # priorities the change form offers
    reason_codes: tuple[str, ...]
    needs_safety_outcome: bool
    events: tuple[Event, ...]
    log_intact: bool
    log_detail: str


def detail(kind: str, p: dict) -> str:
    """One line of plain text from an action's payload; the template escapes it."""
    if kind == EventKind.PRIORITY_CHANGED:
        parts = [f"{p.get('from')} → {p.get('to')}"]
        if p.get("reason_code"):
            parts.append(p["reason_code"])
            parts.append("counts as a false escalation" if p.get("false_escalation")
                         else "not counted as a false escalation")
        return " · ".join(parts + ([p["comment"]] if p.get("comment") else []))
    if kind == EventKind.NOTE_ADDED:
        return p.get("text", "")
    if kind == EventKind.REFUND_DECIDED:
        amount = f" ₹{p['amount_inr']:g}" if p.get("amount_inr") is not None else ""
        return f"{p.get('decision')}{amount} · {p.get('reason', '')}"
    if kind == EventKind.TICKET_RESOLVED:
        parts = [p.get("priority", "")] + ([f"safety outcome: {p['safety_outcome']}"]
                                           if p.get("safety_outcome") else [])
        return " · ".join(parts + ([p["comment"]] if p.get("comment") else []))
    if kind == EventKind.TICKET_REOPENED:
        return p.get("reason", "")
    if kind == EventKind.P1_ESCALATED:
        return f"to {p.get('escalated_to', 'the support lead')}"
    return ""


def build(ctx) -> TimelineView:
    ws, s = ctx.workspace, ctx.state

    def local(at: str) -> str:
        return datetime.fromisoformat(at).astimezone(ws.config.tz).strftime("%Y-%m-%d %H:%M")

    def describe(e: dict) -> str:
        if e["source"] == "run":  # the run being served; earlier runs keep their own logs
            return f"this run ({e['run_id']}), which re-assesses every ticket when the service starts"
        return detail(e["kind"], e.get("payload", {}))

    events = tuple(Event(local(e["at"]), e["kind"], LABELS.get(e["kind"], e["kind"]), e["actor"],
                         describe(e), e["source"] == "run",
                         e.get("stale_reason", "") if e.get("stale") else "")
                   for e in s.timeline)
    if s.resolved_by:  # a resolved ticket can only be raised to P1, which reopens it
        targets = (Priority.P1.value,) if s.priority is not Priority.P1 else ()
    else:
        targets = tuple(p.value for p in SETTABLE if p is not s.priority)
    intact, why = ws.integrity()["actions"]
    return TimelineView(s.ticket_id, s.priority.value, s.assessed_priority.value, s.overridden, s.claimed_by,
                        bool(s.resolved_by), targets, REASON_CODES, s.priority is Priority.P1, events, intact, why)
