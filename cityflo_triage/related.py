"""Related tickets and incidents (triage-policy §6).

Candidates are found deterministically; a judge (the model, or a safe default) labels each pair
same / separate / uncertain with quotes. Only `same_incident` groups tickets; an incident's
priority is the highest of its members and never drops.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from typing import Protocol

from .domain import Ticket

RELATED_WINDOW_HOURS = 72


class Relationship(StrEnum):
    SAME = "same_incident"
    SEPARATE = "separate_incident"
    UNCERTAIN = "uncertain"


@dataclass(frozen=True)
class Candidate:
    earlier: str
    later: str
    matched_on: tuple[str, ...]  # "rider_id", "booking_ref"
    hours_apart: float
    window_extended: bool  # T3: earlier contact referenced, or ongoing


@dataclass(frozen=True)
class Judgement:
    relationship: Relationship
    basis: str
    quote_earlier: str = ""
    quote_later: str = ""
    judged_by: str = ""


class RelationshipJudge(Protocol):
    name: str

    def judge(self, earlier: Ticket, later: Ticket) -> Judgement: ...


class UncertainJudge:
    """Default when no model is available: uncertain → kept separate, link shown on both."""

    name = "default:uncertain"

    def judge(self, earlier: Ticket, later: Ticket) -> Judgement:
        return Judgement(Relationship.UNCERTAIN, "no relationship judge available", judged_by=self.name)


def find_candidates(tickets: list[Ticket], extends_window: dict[str, bool],
                    window_hours: float = RELATED_WINDOW_HOURS) -> list[Candidate]:
    """Pairs sharing a rider_id or booking_ref, by ingestion time. A later ticket that references
    earlier contact or is ongoing considers earlier tickets of any age."""
    ordered = sorted(tickets, key=lambda t: (t.ingested_at, t.ticket_id))
    out = []
    for i, later in enumerate(ordered):
        for earlier in ordered[:i]:
            matched = tuple(k for k, a, b in (("rider_id", earlier.rider_id, later.rider_id),
                                              ("booking_ref", earlier.booking_ref, later.booking_ref))
                            if a and b and a == b)
            if not matched:
                continue
            hours = (later.ingested_at - earlier.ingested_at) / timedelta(hours=1)
            extended = extends_window.get(later.ticket_id, False)
            if hours <= window_hours or extended:
                out.append(Candidate(earlier.ticket_id, later.ticket_id, matched, round(hours, 2),
                                     extended and hours > window_hours))
    return out


def incidents(ticket_ids: list[str], judged: list[tuple[Candidate, Judgement]]) -> dict[str, str]:
    """ticket_id → incident id (the earliest member's id). Only same_incident links merge."""
    parent = {t: t for t in ticket_ids}

    def root(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for cand, j in judged:
        if j.relationship is Relationship.SAME:
            a, b = root(cand.earlier), root(cand.later)
            if a != b:
                parent[max(a, b)] = min(a, b)
    return {t: root(t) for t in ticket_ids}
