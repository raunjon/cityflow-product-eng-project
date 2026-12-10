"""Load tickets and trips as they are. Nothing is corrected: anomalies become flags.

Ingestion time is stamped here, in file order, because the prototype has no live intake
(triage-policy §4). The rider-device `created_at` is kept but never used for queue order.
"""
from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .domain import Ticket, ThreadMessage


@dataclass(frozen=True)
class IngestIssue:
    source: str  # e.g. "tickets.jsonl:7"
    problem: str


@dataclass(frozen=True)
class TripRow:
    """One trips.csv row, raw strings preserved; parsed values are None when blank or invalid."""

    source_line: int
    raw: dict[str, str]
    booking_ref: str
    rider_id: str
    route_name: str
    trip_date: str
    scheduled_pickup: datetime | None
    actual_pickup: datetime | None
    scheduled_dropoff: datetime | None
    actual_dropoff: datetime | None
    boarding_scan: str  # "Y" | "N" | "" (kept as given)
    fare_inr: float | None
    refund_status: str
    refund_amount_inr: float | None
    device_id: str


@dataclass
class Dataset:
    tickets: list[Ticket] = field(default_factory=list)
    trips: list[TripRow] = field(default_factory=list)
    issues: list[IngestIssue] = field(default_factory=list)


def _dt(value: str | None) -> datetime | None:
    if not value or not value.strip():
        return None
    try:
        dt = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    return dt if dt.tzinfo else None  # a naive timestamp is ambiguous: treat as missing


def _num(value: str | None) -> float | None:
    try:
        return float(value) if value not in (None, "") else None
    except ValueError:
        return None


def load_tickets(path: Path, ingest_start: datetime | None = None) -> tuple[list[Ticket], list[IngestIssue]]:
    start = ingest_start or datetime.now(timezone.utc)
    tickets, issues = [], []
    with path.open(encoding="utf-8") as fh:
        for n, line in enumerate(fh, 1):
            if not line.strip():
                continue
            src = f"{path.name}:{n}"
            try:
                o = json.loads(line)
            except json.JSONDecodeError as exc:
                issues.append(IngestIssue(src, f"invalid JSON: {exc.msg}"))
                continue
            created = _dt(o.get("created_at"))
            if created is None:
                issues.append(IngestIssue(src, "created_at missing or invalid; ingestion time still used for order"))
            thread = []
            for m in o.get("thread") or []:
                at = _dt(m.get("at"))
                if at is None:
                    issues.append(IngestIssue(src, "thread message with invalid timestamp kept without time"))
                thread.append(ThreadMessage(str(m.get("from", "")), at, str(m.get("text", ""))))
            if not o.get("ticket_id") or not isinstance(o.get("body"), str):
                issues.append(IngestIssue(src, "missing ticket_id or body; skipped"))
                continue
            tickets.append(Ticket(
                ticket_id=o["ticket_id"], channel=str(o.get("channel", "")),
                created_at=created, rider_id=str(o.get("rider_id", "")), body=o["body"],
                ingested_at=start + timedelta(seconds=len(tickets)),  # file order, 1 s apart
                subject=o.get("subject") or "", booking_ref=o.get("booking_ref"),
                claimed_amount_inr=o.get("claimed_amount_inr"), thread=tuple(thread),
                attachments=tuple(o.get("attachments") or ()),
            ))
    seen: dict[str, int] = {}
    for t in tickets:
        seen[t.ticket_id] = seen.get(t.ticket_id, 0) + 1
    for tid, count in seen.items():
        if count > 1:
            issues.append(IngestIssue(path.name, f"{tid} appears {count} times; all kept"))
    return tickets, issues


def load_trips(path: Path) -> tuple[list[TripRow], list[IngestIssue]]:
    rows, issues = [], []
    with path.open(encoding="utf-8", newline="") as fh:
        for n, r in enumerate(csv.DictReader(fh), 2):
            r = {k: (v or "") for k, v in r.items()}
            row = TripRow(
                source_line=n, raw=r, booking_ref=r.get("booking_ref", ""), rider_id=r.get("rider_id", ""),
                route_name=r.get("route_name", ""), trip_date=r.get("trip_date", ""),
                scheduled_pickup=_dt(r.get("scheduled_pickup")), actual_pickup=_dt(r.get("actual_pickup")),
                scheduled_dropoff=_dt(r.get("scheduled_dropoff")), actual_dropoff=_dt(r.get("actual_dropoff")),
                boarding_scan=r.get("boarding_scan", ""), fare_inr=_num(r.get("fare_inr")),
                refund_status=r.get("refund_status", ""), refund_amount_inr=_num(r.get("refund_amount_inr")),
                device_id=r.get("device_id", ""),
            )
            for col in ("scheduled_pickup", "actual_pickup", "scheduled_dropoff", "actual_dropoff"):
                if r.get(col) and getattr(row, col) is None:
                    issues.append(IngestIssue(f"{path.name}:{n}", f"{col} not a valid timestamp; kept raw"))
            rows.append(row)
    return rows, issues


def load_dataset(data_dir: Path, ingest_start: datetime | None = None) -> Dataset:
    tickets, ti = load_tickets(data_dir / "tickets.jsonl", ingest_start)
    trips, tr = load_trips(data_dir / "trips.csv")
    return Dataset(tickets, trips, ti + tr)
