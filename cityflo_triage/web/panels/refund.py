"""Panel 6: refund reconciliation, booking history and decisions (refund-policy-v0; ui-plan §3.5).

Safety is a separate axis: the ticket's safety tier is shown first, with the refund outcome
attached (G1). The system never recommends a rejection: RECORDS_CONTRADICT_CLAIM and
CRITERIA_NOT_MET read as "no recommendation — evidence shown". Deny exists only as a human
decision in the form.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from ...domain import Priority
from ...refunds import verified_fare
from ...refunds.reconcile import Outcome

# (headline, whether the system makes a recommendation)
HEADLINE = {
    Outcome.ROUTE_TO_FINANCE: ("Route to finance", True),
    Outcome.NEEDS_HUMAN_VERIFICATION: ("Needs human verification", True),
    Outcome.RECORDS_CONTRADICT_CLAIM: ("No recommendation — evidence shown. The trip records contradict the claim; "
                                       "this is not a rejection.", False),
    Outcome.OUT_OF_POLICY_SCOPE: ("Outside the v0 policy's scope — evidence shown", False),
    Outcome.CRITERIA_NOT_MET: ("No recommendation — evidence shown. The evidence fits the claim but is below "
                               "the policy threshold.", False),
    Outcome.CRITERIA_MET_AMOUNT_TO_AGENT: ("Criteria met — the amount is the agent's decision", True),
    Outcome.RECOMMEND_APPROVE: ("Recommend approve", True),
}
DECISIONS = (("approve", "Approve"), ("partial", "Approve part"), ("deny", "Deny"),
             ("refer_finance", "Refer to finance"), ("need_info", "Ask the rider for information"))


@dataclass(frozen=True)
class OutcomeView:
    outcome: str
    headline: str
    recommends: bool
    claim_type: str
    claim_quote: str
    claimed_amount: float | None
    amount_source: str
    reason: str
    clause: str | None
    verification: str | None
    amount_inr: float | None
    other_failures: tuple[str, ...]
    evidence: tuple[tuple[str, str], ...]
    invalidated: tuple[str, ...]
    flags: tuple[tuple[str, str, str], ...]  # (flag, fields, detail)


@dataclass(frozen=True)
class HistoryEntry:
    ticket_id: str
    this: bool
    status: str
    trigger: str
    outcomes: tuple[str, ...]


@dataclass(frozen=True)
class DecisionView:
    at: str
    actor: str
    decision: str
    amount_inr: float | None
    reason: str
    above_fare: bool | None  # None: no reliable fare to compare against
    stale: bool
    stale_reason: str


@dataclass(frozen=True)
class RefundView:
    ticket_id: str
    applies: bool
    safety_priority: str
    safety_first: bool  # P1 or UNASSESSED: the safety issue comes before the money
    trigger: str = ""
    booking_ref: str | None = None
    booking_source: str = ""
    extraction_problems: tuple[str, ...] = ()
    outcomes: tuple[OutcomeView, ...] = ()
    history: tuple[HistoryEntry, ...] = ()
    fare_inr: float | None = None  # only a fare reconciliation trusts
    fare_unreliable: bool = False
    decisions: tuple[DecisionView, ...] = ()
    policy_version: str = ""
    choices: tuple[tuple[str, str], ...] = DECISIONS


def _show(v) -> str:
    return "—" if v is None or v == "" else str(v)


def build(ctx) -> RefundView:
    ws, s = ctx.workspace, ctx.state
    tid = ctx.outcome.ticket.ticket_id
    ra = ws.run.refunds.get(tid)
    safety_first = s.priority in (Priority.P1, Priority.UNASSESSED)
    def local(at: str) -> str:
        return datetime.fromisoformat(at).astimezone(ws.config.tz).strftime("%Y-%m-%d %H:%M")
    decisions = tuple(DecisionView(local(d.at), d.actor, d.payload.get("decision", ""), d.payload.get("amount_inr"),
                                   d.payload.get("reason", ""), d.payload.get("above_fare"), d.stale,
                                   d.stale_reason) for d in s.refund_decisions)
    if ra is None:
        return RefundView(tid, False, s.priority.value, safety_first, decisions=decisions)
    outcomes = []
    for o in ra.outcomes:
        headline, recommends = HEADLINE[o.outcome]
        ev = o.evidence_summary
        outcomes.append(OutcomeView(
            o.outcome.value, headline, recommends,
            o.claim.claim_type.value if o.claim else "unclear claim", o.claim.quote if o.claim else "",
            o.claim.amount_inr if o.claim else None, o.claim.amount_source if o.claim else "none",
            o.reason, o.clause, o.verification.value if o.verification else None, o.amount_inr, o.other_failures,
            tuple((k, _show(v)) for k, v in ev.items() if k != "invalidated_fields"),
            tuple(ev.get("invalidated_fields", ())),
            tuple((f.flag.value, ", ".join(f.fields), f.detail) for f in o.flags)))
    ref = ra.claims.booking_ref
    history = ()
    if ref:
        same = sorted((a for a in ws.run.refunds.values() if a.claims.booking_ref == ref),
                      key=lambda a: (ws.outcomes[a.ticket_id].ticket.ingested_at, a.ticket_id))
        if len(same) > 1:
            history = tuple(HistoryEntry(a.ticket_id, a.ticket_id == tid, a.booking_entry.status,
                                         a.booking_entry.trigger, tuple(o.outcome.value for o in a.outcomes))
                            for a in same)
    fare = verified_fare(ra)
    fare_unreliable = fare is None and any("fare_inr" in o.evidence_summary.get("invalidated_fields", ())
                                           for o in ra.outcomes)
    return RefundView(tid, True, s.priority.value, safety_first, ra.trigger, ref, ra.claims.booking_ref_source,
                      tuple(ra.claims.problems), tuple(outcomes), history, fare, fare_unreliable, decisions,
                      ra.outcomes[0].policy_version if ra.outcomes else "")
