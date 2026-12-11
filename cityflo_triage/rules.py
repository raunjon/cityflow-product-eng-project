"""Deterministic priority rules and queue ordering (triage-policy §3–4).

Input: validated facts, safety-net result, incident membership. Output: a priority with the
rule that fired and its evidence. No model text is read here except validated quotes.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .domain import Intent, Priority, Ticket
from .extraction import ValidatedExtraction
from .safety_net import SafetyNetResult

RANK = {Priority.P1: 0, Priority.UNASSESSED: 1, Priority.P2: 2, Priority.P3: 3}
CONFIG = Path(__file__).resolve().parent.parent / "config" / "triage.json"


@dataclass(frozen=True)
class TriageConfig:
    version: str
    lost_item_recent_days: int
    tz: ZoneInfo

    @classmethod
    def load(cls, path: Path = CONFIG) -> "TriageConfig":
        c = json.loads(path.read_text(encoding="utf-8"))
        return cls(c["version"], int(c["lost_item_recent_days"]), ZoneInfo(c["timezone"]))


def journey_date(reference: str | None, sent: datetime | None, tz: ZoneInfo) -> date | None:
    """Resolve the rider's journey-date reference against when they sent the ticket. Anything not
    understood exactly ("last week", a malformed date) is unknown: None."""
    if not reference or sent is None:
        return None
    sent_day = sent.astimezone(tz).date()
    rel = {"today": 0, "yesterday": -1, "tomorrow": 1}.get(reference.strip().lower())
    if rel is not None:
        return sent_day + timedelta(days=rel)
    try:
        return date.fromisoformat(reference.strip())
    except ValueError:
        return None


@dataclass(frozen=True)
class Reason:
    rule: str  # stable id, e.g. "P1_SAFETY_FACT"
    detail: str
    evidence: str = ""  # validated quote or matched phrase


@dataclass(frozen=True)
class PriorityDecision:
    priority: Priority
    reasons: tuple[Reason, ...]
    ongoing: bool = False
    journey_enquiry: bool = False  # P2 subgroup 1 (T7)
    disagreements: tuple[str, ...] = ()  # safety net vs model, logged for rule review


def lost_item(validated: ValidatedExtraction, ticket: Ticket | None, config: TriageConfig) -> PriorityDecision:
    """Triage policy v0.1 §3 (F4): the chance of recovering a lost item falls with time, so a recent
    report is P2. Unknown, ambiguous or inconsistent dates are P2 too: missing a recovery chance
    costs more than an earlier human look. Only a journey known to be older than the window is P3."""
    sent = (ticket.created_at or ticket.ingested_at) if ticket else None  # when the rider wrote "today"
    when = journey_date(validated.booking_date_reference, sent, config.tz)
    q = validated.intent_quote
    if when is None:
        return PriorityDecision(Priority.P2, (Reason("P2_LOST_ITEM_DATE_UNKNOWN",
                                                     "lost item, journey date unknown: treated as recent", q),))
    gap = (sent.astimezone(config.tz).date() - when).days
    if gap < 0:
        return PriorityDecision(Priority.P2, (Reason(
            "P2_LOST_ITEM_DATE_INCONSISTENT", f"JOURNEY_DATE_INCONSISTENT: journey {when} is after the report; "
            "possibly a reporting or extraction error, treated as recent", q),))
    if gap <= config.lost_item_recent_days:
        return PriorityDecision(Priority.P2, (Reason("P2_LOST_ITEM_RECENT", f"journey {gap} days before the report "
                                                     f"(window {config.lost_item_recent_days})", q),))
    return PriorityDecision(Priority.P3, (Reason("P3_LOST_ITEM_OLDER", f"lost item, journey {gap} days before the "
                                                 f"report (window {config.lost_item_recent_days})", q),))


def decide(validated: ValidatedExtraction | None, net: SafetyNetResult, ticket: Ticket | None = None,
           config: TriageConfig | None = None) -> PriorityDecision:
    """A ticket's own priority, before incident grouping. First matching rule wins; every P1
    reason is kept, not just the first. `ticket` places relative journey dates; without it a
    lost item's date is unknown."""
    reasons: list[Reason] = []
    safety = validated.usable_safety_facts if validated else frozenset()
    for fact in sorted(safety):
        reasons.append(Reason("P1_SAFETY_FACT", fact, validated.facts[fact].quote))
    for h in net.hits:
        reasons.append(Reason("P1_SAFETY_NET", f"{h.category} ({net.version})", h.matched))
    disagreements = tuple(sorted(f"net:{c} without model fact" for c in net.categories - safety))
    ongoing = bool(validated and validated.has("ongoing"))
    if reasons:
        return PriorityDecision(Priority.P1, tuple(reasons), ongoing=ongoing, disagreements=disagreements)

    if validated is None or not validated.complete:
        why = "model unavailable or failed" if validated is None else "; ".join(validated.problems)
        return PriorityDecision(Priority.UNASSESSED, (Reason("UNASSESSED", why),), disagreements=disagreements)

    if validated.intent is Intent.WHERE_IS_MY_BUS:
        return PriorityDecision(Priority.P2, (Reason("P2_JOURNEY_ENQUIRY", "where_is_my_bus", validated.intent_quote),),
                                journey_enquiry=True)
    if validated.has("billing_dispute"):
        return PriorityDecision(Priority.P2, (Reason("P2_BILLING_DISPUTE", "billing_dispute",
                                                     validated.facts["billing_dispute"].quote),))
    if validated.intent is Intent.REFUND_CLAIM:
        return PriorityDecision(Priority.P2, (Reason("P2_REFUND_CLAIM", "refund_claim", validated.intent_quote),))
    if validated.intent is Intent.LOST_ITEM:
        return lost_item(validated, ticket, config or TriageConfig.load())
    return PriorityDecision(Priority.P3, (Reason("P3_ROUTINE", f"intent {validated.intent}", validated.intent_quote),))


def raise_to(decision: PriorityDecision, target: Priority, reason: Reason) -> PriorityDecision:
    """Raise only: a lower or equal target leaves the decision unchanged."""
    if RANK[target] >= RANK[decision.priority]:
        return decision
    return PriorityDecision(target, decision.reasons + (reason,), decision.ongoing, decision.journey_enquiry,
                            decision.disagreements)


def queue_key(ticket: Ticket, d: PriorityDecision) -> tuple:
    """Total, deterministic order: section, then the section's rule, then ingestion time, then id."""
    if d.priority is Priority.P1:
        within = 0 if d.ongoing else 1
    elif d.priority is Priority.P2:
        within = 0 if d.journey_enquiry else 1
    else:
        within = 0
    ts: datetime = ticket.ingested_at
    return (RANK[d.priority], within, ts, ticket.ticket_id)
