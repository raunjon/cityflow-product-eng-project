"""Deterministic priority rules and queue ordering (triage-policy §3–4).

Input: validated facts, safety-net result, incident membership. Output: a priority with the
rule that fired and its evidence. No model text is read here except validated quotes.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .domain import Intent, Priority, Ticket
from .extraction import ValidatedExtraction
from .safety_net import SafetyNetResult

RANK = {Priority.P1: 0, Priority.UNASSESSED: 1, Priority.P2: 2, Priority.P3: 3}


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


def decide(validated: ValidatedExtraction | None, net: SafetyNetResult) -> PriorityDecision:
    """A ticket's own priority, before incident grouping. First matching rule wins; every P1
    reason is kept, not just the first."""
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
