"""Refund reconciliation (docs/refund-policy-v0.md). Independent of triage priority (§1.5, §7)."""
from __future__ import annotations

from dataclasses import dataclass

from ..domain import Intent, Ticket
from ..ingest import TripRow
from .claims import (ClaimExtractor, ClaimRecord, ClaimSet, UnavailableClaimExtractor, resolve_booking,
                     validate_claims)
from .reconcile import (BookingEntry, ClaimOutcome, OperationalEvent, Outcome, RefundPolicy, apply_booking_state,
                        reconcile_ticket, scanner_overlaps)


@dataclass
class RefundAssessment:
    ticket_id: str
    trigger: str
    claim_record: ClaimRecord
    claims: ClaimSet
    outcomes: list[ClaimOutcome]
    booking_entry: BookingEntry


def verified_fare(assessment: RefundAssessment | None) -> float | None:
    """The fare from the trip records, or None when there is none or reconciliation marked it
    unreliable (e.g. duplicate rows that disagree). The summary keeps the first row's value either
    way, so nothing should read `fare_inr` from it directly."""
    for o in (assessment.outcomes if assessment else ()):
        fare = o.evidence_summary.get("fare_inr")
        if fare is not None and "fare_inr" not in o.evidence_summary.get("invalidated_fields", ()):
            return fare
    return None


def needs_reconciliation(ticket: Ticket, intent: Intent | None, billing_dispute: bool) -> str | None:
    """Deterministic trigger; any of these is enough. Returns the reason, or None."""
    if ticket.booking_ref:
        return "ticket has booking_ref"
    if ticket.claimed_amount_inr is not None:
        return "ticket has claimed_amount_inr"
    if resolve_booking(ticket)[0]:
        return "booking reference in text"
    if intent is Intent.REFUND_CLAIM:
        return "triage intent refund_claim"
    if billing_dispute:
        return "triage fact billing_dispute"
    return None


def reconcile_all(items: list[tuple[Ticket, Intent | None, bool]], trips: list[TripRow], extractor: ClaimExtractor,
                  policy: RefundPolicy | None = None,
                  events: list[OperationalEvent] | None = None) -> dict[str, RefundAssessment]:
    """items: (ticket, triage intent, billing_dispute) in ingestion order."""
    policy = policy or RefundPolicy.load()
    overlaps = scanner_overlaps(trips)
    history: dict[str, list[BookingEntry]] = {}
    out: dict[str, RefundAssessment] = {}
    for ticket, intent, billing in sorted(items, key=lambda x: (x[0].ingested_at, x[0].ticket_id)):
        trigger = needs_reconciliation(ticket, intent, billing)
        if trigger is None:
            continue
        rec = extractor.extract_claims(ticket)
        cs = validate_claims(ticket, rec)
        outcomes = reconcile_ticket(ticket, cs, trips, overlaps, policy, events)
        if not outcomes:
            entry = BookingEntry(ticket.ticket_id, [], "NO_REFUND_CLAIM", "no money claim found in the ticket")
        else:
            entry = apply_booking_state(history, cs.booking_ref, ticket.ticket_id, outcomes)
        out[ticket.ticket_id] = RefundAssessment(ticket.ticket_id, trigger, rec, cs, outcomes, entry)
    return out


__all__ = ["OperationalEvent", "Outcome", "RefundAssessment", "RefundPolicy", "UnavailableClaimExtractor",
           "reconcile_all", "needs_reconciliation", "verified_fare"]
