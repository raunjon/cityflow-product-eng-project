"""Deterministic refund reconciliation (refund-policy §3–8).

evidence assembly (with per-field reliability flags) → verification per claim → eligibility →
one outcome per claim by fixed precedence. Humans decide money: the strongest output is
RECOMMEND_APPROVE, and there is no rejection outcome.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path

from ..domain import Ticket
from ..ingest import TripRow
from .claims import Claim, ClaimSet, ClaimType

DEFAULT_POLICY = Path(__file__).resolve().parents[2] / "config" / "refund_policy.json"
TIME_FIELDS = ("scheduled_pickup", "actual_pickup", "scheduled_dropoff", "actual_dropoff")
COMPARED_FIELDS = ("rider_id", "route_id", "route_name", "trip_date", *TIME_FIELDS, "boarding_scan",
                   "occupancy_pct", "fare_inr", "refund_status", "refund_amount_inr", "device_id")


@dataclass(frozen=True)
class RefundPolicy:
    version: str
    late_pickup_min: float
    early_departure_min: float
    single_fare_cap_inr: float
    claim_window_days: int | None
    eligible_clauses: frozenset[str]
    payment_claim_types: frozenset[str]
    retrospective_claim_types: frozenset[str]

    @classmethod
    def load(cls, path: Path = DEFAULT_POLICY) -> "RefundPolicy":
        c = json.loads(path.read_text(encoding="utf-8"))
        return cls(c["version"], c["late_pickup_min"], c["early_departure_min"], c["single_fare_cap_inr"],
                   c["claim_window_days"], frozenset(c["eligible_clauses"]), frozenset(c["payment_claim_types"]),
                   frozenset(c["retrospective_claim_types"]))


@dataclass(frozen=True)
class OperationalEvent:
    """Optional typed input (§8): a verified event from a trusted operational source. None are supplied."""

    source: str
    start: datetime
    end: datetime
    routes: frozenset[str] = frozenset()  # route_name values; empty = all routes
    description: str = ""


# --- evidence -------------------------------------------------------------------------------

class Flag(StrEnum):
    SCANNER_OVERLAP = "SCANNER_OVERLAP"
    DUPLICATE_ROW_CONFLICT = "DUPLICATE_ROW_CONFLICT"
    TICKET_PREDATES_TRIP = "TICKET_PREDATES_TRIP"
    FIELD_BLANK = "FIELD_BLANK"
    FIELD_UNPARSEABLE = "FIELD_UNPARSEABLE"
    RIDER_MISMATCH = "RIDER_MISMATCH"


@dataclass(frozen=True)
class FlagNote:
    flag: Flag
    fields: tuple[str, ...]
    detail: str


@dataclass
class Evidence:
    booking_ref: str | None
    rows: list[TripRow]
    values: dict[str, object] = field(default_factory=dict)  # reliable values only
    flags: list[FlagNote] = field(default_factory=list)
    invalid: set[str] = field(default_factory=set)
    rider_mismatch: bool = False
    predates_trip: bool = False

    def get(self, name: str):
        return None if name in self.invalid else self.values.get(name)

    def minutes(self, a: str, b: str) -> float | None:
        """b − a in minutes, from reliable values only."""
        x, y = self.get(a), self.get(b)
        return (y - x).total_seconds() / 60 if isinstance(x, datetime) and isinstance(y, datetime) else None


def _field(row: TripRow, name: str):
    if name in TIME_FIELDS:
        return getattr(row, name)
    if name in ("fare_inr", "refund_amount_inr"):
        return getattr(row, name)
    if name == "occupancy_pct":
        v = row.raw.get("occupancy_pct", "")
        return int(v) if v.strip().isdigit() else None
    return row.raw.get(name, "")


def scanner_overlaps(trips: list[TripRow]) -> dict[int, list[str]]:
    """source_line → descriptions. Same device, different routes, overlapping actual windows (§5)."""
    out: dict[int, list[str]] = {}
    for i, a in enumerate(trips):
        for b in trips[i + 1:]:
            if not a.device_id or a.device_id != b.device_id:
                continue
            if a.raw.get("route_id") == b.raw.get("route_id"):
                continue  # same-route overlaps are a documented blind spot (G6)
            if None in (a.actual_pickup, a.actual_dropoff, b.actual_pickup, b.actual_dropoff):
                continue
            if a.actual_pickup < b.actual_dropoff and b.actual_pickup < a.actual_dropoff:
                out.setdefault(a.source_line, []).append(f"{a.device_id} also on trips.csv:{b.source_line}")
                out.setdefault(b.source_line, []).append(f"{b.device_id} also on trips.csv:{a.source_line}")
    return out


def assemble(ticket: Ticket, booking_ref: str | None, trips: list[TripRow],
             overlaps: dict[int, list[str]]) -> Evidence:
    rows = [t for t in trips if booking_ref and t.booking_ref == booking_ref]
    ev = Evidence(booking_ref, rows)
    if not rows:
        return ev
    for name in COMPARED_FIELDS:
        vals = [_field(r, name) for r in rows]
        if len({repr(v) for v in vals}) > 1:
            ev.invalid.add(name)
        ev.values[name] = vals[0]
    differing = sorted(n for n in ev.invalid)
    if len(rows) > 1:
        ev.flags.append(FlagNote(Flag.DUPLICATE_ROW_CONFLICT, tuple(differing),
                                 f"{len(rows)} rows share {booking_ref}; differing fields invalidated"))
    for r in rows:
        if r.source_line in overlaps:
            f = ("boarding_scan", "actual_pickup", "actual_dropoff")
            ev.invalid.update(f)
            ev.flags.append(FlagNote(Flag.SCANNER_OVERLAP, f, "; ".join(overlaps[r.source_line])))
        for name in TIME_FIELDS:
            raw = r.raw.get(name, "")
            if not raw.strip():
                ev.invalid.add(name)
                ev.flags.append(FlagNote(Flag.FIELD_BLANK, (name,), f"trips.csv:{r.source_line}"))
            elif getattr(r, name) is None:
                ev.invalid.add(name)
                ev.flags.append(FlagNote(Flag.FIELD_UNPARSEABLE, (name,), f"trips.csv:{r.source_line}"))
        if not r.boarding_scan.strip():
            ev.invalid.add("boarding_scan")
            ev.flags.append(FlagNote(Flag.FIELD_BLANK, ("boarding_scan",), f"trips.csv:{r.source_line}"))
    if any(r.rider_id != ticket.rider_id for r in rows):
        ev.rider_mismatch = True
        ev.flags.append(FlagNote(Flag.RIDER_MISMATCH, (), f"trip rider ≠ ticket rider {ticket.rider_id}"))
    sched = ev.get("scheduled_pickup")
    if ticket.created_at is not None and isinstance(sched, datetime) and ticket.created_at < sched:
        ev.predates_trip = True
        mins = round((sched - ticket.created_at).total_seconds() / 60)
        ev.flags.append(FlagNote(Flag.TICKET_PREDATES_TRIP, (), f"ticket created {mins} min before scheduled pickup"))
    return ev


# --- verification and outcomes --------------------------------------------------------------

class Verification(StrEnum):
    SUPPORTED = "SUPPORTED"
    CONTRADICTED = "CONTRADICTED"
    UNVERIFIABLE = "UNVERIFIABLE"
    EVIDENCE_UNRELIABLE = "EVIDENCE_UNRELIABLE"


class Outcome(StrEnum):
    ROUTE_TO_FINANCE = "ROUTE_TO_FINANCE"
    NEEDS_HUMAN_VERIFICATION = "NEEDS_HUMAN_VERIFICATION"
    RECORDS_CONTRADICT_CLAIM = "RECORDS_CONTRADICT_CLAIM"
    OUT_OF_POLICY_SCOPE = "OUT_OF_POLICY_SCOPE"
    CRITERIA_NOT_MET = "CRITERIA_NOT_MET"
    CRITERIA_MET_AMOUNT_TO_AGENT = "CRITERIA_MET_AMOUNT_TO_AGENT"
    RECOMMEND_APPROVE = "RECOMMEND_APPROVE"


@dataclass(frozen=True)
class ClaimOutcome:
    ticket_id: str
    claim: Claim | None  # None when the ticket's claims could not be extracted
    outcome: Outcome
    reason: str
    clause: str | None
    verification: Verification | None
    amount_inr: float | None
    other_failures: tuple[str, ...]
    evidence_summary: dict
    flags: tuple[FlagNote, ...]
    policy_version: str


REQUIRED = {
    ClaimType.LATE_PICKUP: ("scheduled_pickup", "actual_pickup"),
    ClaimType.EARLY_DEPARTURE: ("scheduled_pickup", "actual_pickup", "boarding_scan"),
    ClaimType.NO_PICKUP: ("actual_pickup",),
    ClaimType.OVERCROWDING: ("occupancy_pct",),
}


def other_failures(ev: Evidence, p: RefundPolicy, exclude: ClaimType | None) -> tuple[str, ...]:
    out = []
    dev = ev.minutes("scheduled_pickup", "actual_pickup")
    if dev is not None and dev >= p.late_pickup_min and exclude is not ClaimType.LATE_PICKUP:
        out.append(f"LATE_PICKUP: {dev:+.0f} min")
    if (dev is not None and -dev >= p.early_departure_min and ev.get("boarding_scan") == "N"
            and exclude is not ClaimType.EARLY_DEPARTURE):
        out.append(f"EARLY_DEPARTURE: {dev:+.0f} min, scan N")
    return tuple(out)


def verify(claim: Claim, ev: Evidence, p: RefundPolicy) -> tuple[Verification, str]:
    ct = claim.claim_type
    if ct.value in p.retrospective_claim_types and ev.predates_trip:
        return Verification.EVIDENCE_UNRELIABLE, "TICKET_PREDATES_TRIP"
    needed = REQUIRED.get(ct)
    if needed is None:
        return Verification.UNVERIFIABLE, "no trip field verifies this claim type"
    bad = [f for f in needed if ev.get(f) is None]
    if bad:
        flags = sorted({n.flag.value for n in ev.flags if set(n.fields) & set(bad)}) or ["FIELD_BLANK"]
        return Verification.EVIDENCE_UNRELIABLE, f"{','.join(flags)} on {','.join(bad)}"
    dev = ev.minutes("scheduled_pickup", "actual_pickup")
    if ct is ClaimType.LATE_PICKUP:
        return (Verification.SUPPORTED, f"pickup {dev:+.0f} min") if dev > 0 else \
               (Verification.CONTRADICTED, f"pickup {dev:+.0f} min (not late)")
    if ct is ClaimType.EARLY_DEPARTURE:
        scan = ev.get("boarding_scan")
        if dev < 0 and scan == "N":
            return Verification.SUPPORTED, f"pickup {dev:+.0f} min, scan N"
        return Verification.CONTRADICTED, f"pickup {dev:+.0f} min, scan {scan}"
    if ct is ClaimType.NO_PICKUP:
        return Verification.CONTRADICTED, f"actual pickup recorded ({dev:+.0f} min), scan {ev.get('boarding_scan') or '?'}"
    if ct is ClaimType.OVERCROWDING:
        return Verification.UNVERIFIABLE, f"occupancy {ev.get('occupancy_pct')}% (no v0 threshold)"
    return Verification.UNVERIFIABLE, "unverifiable"


def _event_hit(ev: Evidence, events: list[OperationalEvent]) -> OperationalEvent | None:
    sched, route = ev.get("scheduled_pickup"), ev.get("route_name")
    for e in events:
        if isinstance(sched, datetime) and e.start <= sched <= e.end and (not e.routes or route in e.routes):
            return e
    return None


def assess_claim(ticket: Ticket, claim: Claim | None, cs: ClaimSet, ev: Evidence, p: RefundPolicy,
                 events: list[OperationalEvent]) -> ClaimOutcome:
    def out(o: Outcome, reason: str, clause=None, ver=None, amount=None, others=()):
        summary = {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in ev.values.items()
                   if k not in ("rider_id",)}
        summary["invalidated_fields"] = sorted(ev.invalid)
        summary["pickup_deviation_min"] = ev.minutes("scheduled_pickup", "actual_pickup")
        summary["dropoff_deviation_min"] = ev.minutes("scheduled_dropoff", "actual_dropoff")
        return ClaimOutcome(ticket.ticket_id, claim, o, reason, clause, ver, amount, tuple(others), summary,
                            tuple(ev.flags), p.version)

    ledger_status, ledger_amount = ev.get("refund_status"), ev.get("refund_amount_inr")
    ctype = claim.claim_type if claim else None

    # 1. finance
    if ctype is not None and ctype.value in p.payment_claim_types:
        return out(Outcome.ROUTE_TO_FINANCE, f"payment dispute: {ctype.value}")
    if ev.rows and ledger_status == "approved" and ledger_amount == 0:
        return out(Outcome.ROUTE_TO_FINANCE, "ledger defect: approved with amount 0")

    # 2. human verification
    if claim is None or cs.ambiguous:
        return out(Outcome.NEEDS_HUMAN_VERIFICATION, "ambiguous or unextractable claim: " + "; ".join(cs.problems))
    if not ev.rows:
        if ctype is not None and ctype.value not in p.retrospective_claim_types:
            return out(Outcome.NEEDS_HUMAN_VERIFICATION,
                       f"claim is not about a trip ({ctype.value}): no trip record can verify it")
        return out(Outcome.NEEDS_HUMAN_VERIFICATION,
                   "no trip row for booking" if ev.booking_ref else "no booking reference (rider-only trips never used)")
    if ev.rider_mismatch:
        return out(Outcome.NEEDS_HUMAN_VERIFICATION, "RIDER_MISMATCH")
    fare = ev.get("fare_inr")
    if fare is None:
        return out(Outcome.NEEDS_HUMAN_VERIFICATION, "fare unreliable or missing")
    if fare > p.single_fare_cap_inr:
        return out(Outcome.NEEDS_HUMAN_VERIFICATION, f"FARE_ABOVE_CAP: {fare:.0f} > {p.single_fare_cap_inr:.0f} (possible pass)")
    if ledger_status is None:
        return out(Outcome.NEEDS_HUMAN_VERIFICATION, "ledger fields unreliable")
    if ledger_status == "approved":
        return out(Outcome.NEEDS_HUMAN_VERIFICATION, f"ledger already approved ₹{ledger_amount:.0f} (double payout risk)")
    if ledger_status == "rejected":
        return out(Outcome.NEEDS_HUMAN_VERIFICATION, "ledger: previously rejected")
    if p.claim_window_days is not None and ticket.created_at and isinstance(ev.get("scheduled_pickup"), datetime):
        if (ticket.created_at - ev.get("scheduled_pickup")).days > p.claim_window_days:
            return out(Outcome.NEEDS_HUMAN_VERIFICATION, "outside claim window")
    ver, vdetail = verify(claim, ev, p)
    if ver is Verification.EVIDENCE_UNRELIABLE:
        return out(Outcome.NEEDS_HUMAN_VERIFICATION, vdetail, ver=ver)
    if (e := _event_hit(ev, events)) is not None:
        return out(Outcome.NEEDS_HUMAN_VERIFICATION, f"verified operational event: {e.source}: {e.description}", ver=ver)

    others = other_failures(ev, p, ctype)
    ledger_note = " (existing ledger request referenced)" if ledger_status == "requested" else ""
    # 3. contradiction (never a rejection)
    if ver is Verification.CONTRADICTED:
        return out(Outcome.RECORDS_CONTRADICT_CLAIM, vdetail + ledger_note, ver=ver, others=others)
    # 4. no clause
    clause = ctype.value if ctype.value in p.eligible_clauses else None
    if clause is None:
        return out(Outcome.OUT_OF_POLICY_SCOPE, vdetail + ledger_note, ver=ver, others=others)
    # 5–7. eligibility
    dev = ev.minutes("scheduled_pickup", "actual_pickup")
    met = dev >= p.late_pickup_min if clause == "LATE_PICKUP" else -dev >= p.early_departure_min
    if not met:
        return out(Outcome.CRITERIA_NOT_MET, f"{vdetail}; threshold not reached" + ledger_note, clause, ver,
                   others=others)
    if claim.amount_inr is None:
        return out(Outcome.CRITERIA_MET_AMOUNT_TO_AGENT, vdetail + ledger_note, clause, ver, others=others)
    amount = min(claim.amount_inr, fare)
    capped = " (capped at fare)" if amount < claim.amount_inr else ""
    return out(Outcome.RECOMMEND_APPROVE, f"{vdetail}; ₹{amount:.0f}{capped}" + ledger_note, clause, ver, amount,
               others)


def reconcile_ticket(ticket: Ticket, cs: ClaimSet, trips: list[TripRow], overlaps: dict[int, list[str]],
                     policy: RefundPolicy, events: list[OperationalEvent] | None = None) -> list[ClaimOutcome]:
    ev = assemble(ticket, cs.booking_ref, trips, overlaps)
    events = events or []
    if not cs.claims:
        if not cs.ambiguous:
            return []  # the model found no money claim: nothing to reconcile, no outcome
        return [assess_claim(ticket, None, cs, ev, policy, events)]
    return [assess_claim(ticket, c, cs, ev, policy, events) for c in cs.claims]


# --- booking-level state (G4) ---------------------------------------------------------------

@dataclass
class BookingEntry:
    ticket_id: str
    outcomes: list[ClaimOutcome]
    status: str  # "ACTIVE" | "SUPERSEDED" | "LINKED_NO_NEW_EVIDENCE"
    trigger: str


def evidence_signature(outcomes: list[ClaimOutcome]) -> tuple:
    """New evidence = a new claim type, a new amount, or changed trip/ledger data."""
    return tuple(sorted((o.claim.claim_type.value if o.claim else "", o.claim.amount_inr if o.claim else None,
                         json.dumps(o.evidence_summary, sort_keys=True, default=str)) for o in outcomes))


def apply_booking_state(history: dict[str, list[BookingEntry]], booking_ref: str | None, ticket_id: str,
                        outcomes: list[ClaimOutcome]) -> BookingEntry:
    """One active recommendation per booking; previous outcomes kept, never deleted."""
    if not booking_ref:
        return BookingEntry(ticket_id, outcomes, "ACTIVE", "no booking reference")
    entries = history.setdefault(booking_ref, [])
    active = next((e for e in reversed(entries) if e.status == "ACTIVE"), None)
    if active is None:
        entry = BookingEntry(ticket_id, outcomes, "ACTIVE", "first ticket on booking")
    elif evidence_signature(active.outcomes) == evidence_signature(outcomes):
        entry = BookingEntry(ticket_id, outcomes, "LINKED_NO_NEW_EVIDENCE", f"same evidence as {active.ticket_id}")
    else:
        active.status = "SUPERSEDED"
        entry = BookingEntry(ticket_id, outcomes, "ACTIVE", f"new evidence; supersedes {active.ticket_id}")
    entries.append(entry)
    return entry
