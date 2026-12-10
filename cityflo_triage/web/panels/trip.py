"""Panel 7: the trip record behind the ticket's booking, with unreliable fields marked.

Uses the refund evidence rules (refunds/reconcile.assemble), so the panel and the refund decision
never disagree about which fields can be trusted. On a P1 the record is context only: trip data
never lowers a P1 (triage-policy-v0 §"Trip records")."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from ...domain import Priority
from ...refunds.claims import resolve_booking
from ...refunds.reconcile import COMPARED_FIELDS, assemble


@dataclass(frozen=True)
class FieldRow:
    name: str
    value: str
    unreliable: str | None  # why the field can't be trusted, or None


@dataclass(frozen=True)
class TripView:
    booking_ref: str | None
    booking_source: str
    rows: int
    fields: tuple[FieldRow, ...]
    flags: tuple[tuple[str, str], ...]  # (flag, detail)
    context_only: bool


def _show(v) -> str:
    if v is None or v == "":
        return "—"
    return v.isoformat() if isinstance(v, datetime) else str(v)


def build(ctx) -> TripView:
    t = ctx.outcome.ticket
    ref, source, _ = resolve_booking(t)
    ev = assemble(t, ref, ctx.workspace.run.dataset.trips, ctx.trip_overlaps)
    why: dict[str, list[str]] = {}
    for f in ev.flags:
        for name in f.fields:
            why.setdefault(name, []).append(str(f.flag))
    def unreliable(name: str) -> str | None:
        if name not in ev.invalid:
            return None
        return ", ".join(why.get(name, [])) or "differs between rows"
    fields = tuple(FieldRow(n, _show(ev.values.get(n)), unreliable(n)) for n in COMPARED_FIELDS) if ev.rows else ()
    return TripView(ref, source, len(ev.rows), fields, tuple((str(f.flag), f.detail) for f in ev.flags),
                    context_only=ctx.state.priority is Priority.P1)
