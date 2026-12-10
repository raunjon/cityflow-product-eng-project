"""Panel 4: related tickets and the incident (triage-policy §6).

Same-incident links group tickets; the incident's priority is the highest of its members' own
priorities and never drops automatically. Uncertain links are kept separate and shown on both
tickets. Pairs judged separate are not links; they are listed only as checked. A ticket that says
it follows earlier contact, where no earlier ticket was found, says so.
"""
from __future__ import annotations

from dataclasses import dataclass

from ...related import Relationship
from ...rules import RANK


@dataclass(frozen=True)
class Member:
    ticket_id: str
    this: bool
    created: str  # when the rider sent it (system-reported; "—" if missing), local time
    own_priority: str  # assessed on its own text, before grouping
    current_priority: str  # after grouping and any human change
    status: str  # "resolved by …" / "claimed by …" / "unclaimed"


@dataclass(frozen=True)
class Link:
    other: str
    other_is: str  # "earlier" | "later"
    relationship: str
    matched_on: str
    hours_apart: float
    window_extended: bool
    basis: str
    quote_this: str  # rider text from this ticket
    quote_other: str
    judged_by: str


@dataclass(frozen=True)
class RelatedView:
    incident_id: str
    incident_priority: str | None  # None when the ticket is in no multi-ticket incident
    members: tuple[Member, ...]
    same: tuple[Link, ...]
    uncertain: tuple[Link, ...]
    separate: tuple[Link, ...]
    earlier_contact_none_found: bool


def _status(s) -> str:
    if s.resolved_by:
        return f"resolved by {s.resolved_by}"
    return f"claimed by {s.claimed_by}" if s.claimed_by else "unclaimed"


def build(ctx) -> RelatedView:
    o, ws = ctx.outcome, ctx.workspace
    tid = o.ticket.ticket_id
    group = sorted((m for m in ws.outcomes.values() if m.incident_id == o.incident_id),
                   key=lambda m: (m.ticket.ingested_at, m.ticket.ticket_id))
    tz = ws.config.tz

    def created(t) -> str:
        return t.created_at.astimezone(tz).strftime("%Y-%m-%d %H:%M") if t.created_at else "—"
    members = tuple(Member(m.ticket.ticket_id, m.ticket.ticket_id == tid, created(m.ticket),
                           m.own.priority.value, ws.state(m.ticket.ticket_id).priority.value,
                           _status(ws.state(m.ticket.ticket_id))) for m in group) if len(group) > 1 else ()
    top = min((m.own.priority for m in group), key=RANK.__getitem__) if members else None

    links = []
    for c, j in o.links:
        this_is_later = c.later == tid
        links.append(Link(c.earlier if this_is_later else c.later, "earlier" if this_is_later else "later",
                          j.relationship.value, " and ".join(c.matched_on), c.hours_apart, c.window_extended,
                          j.basis, j.quote_later if this_is_later else j.quote_earlier,
                          j.quote_earlier if this_is_later else j.quote_later, j.judged_by))
    by = {r: tuple(x for x in links if x.relationship == r.value) for r in Relationship}
    v = o.validated
    refers = bool(v and v.has("references_prior_contact"))
    return RelatedView(o.incident_id, top.value if top else None, members, by[Relationship.SAME],
                       by[Relationship.UNCERTAIN], by[Relationship.SEPARATE],
                       refers and not any(x.other_is == "earlier" for x in links))
