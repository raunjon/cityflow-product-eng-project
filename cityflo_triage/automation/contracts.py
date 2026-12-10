"""Typed contracts for external systems used by automation (triage-policy §7, D4).

The systems themselves are not built. Another team implements these Protocols; the app ships
only the `Unavailable*` implementations in `providers.py`.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from typing import Generic, Protocol, TypeVar

T = TypeVar("T")


class DataStatus(StrEnum):
    """Result of the data stage (triage-policy §7.1). Only OK can lead to a reply."""

    OK = "OK"
    NOT_FOUND = "NOT_FOUND"
    AMBIGUOUS = "AMBIGUOUS"
    STALE = "STALE"
    UNAVAILABLE = "UNAVAILABLE"
    CONTRADICTED = "CONTRADICTED"
    UNVERIFIED_IDENTITY = "UNVERIFIED_IDENTITY"


@dataclass(frozen=True)
class Provenance:
    """Where a value came from and when it was true. Test fixtures use source="FIXTURE:…"."""

    source: str
    as_of: datetime
    # True only if the value comes from a source other than the feed the rider's app displays
    # (e.g. the vehicle's own GPS unit vs the app's ETA feed). Needed for disputed tracking (D2).
    independent_of_rider_app: bool = False


@dataclass(frozen=True)
class ProviderResult(Generic[T]):
    status: DataStatus
    value: T | None = None
    provenance: Provenance | None = None
    detail: str = ""

    @classmethod
    def unavailable(cls, detail: str) -> "ProviderResult[T]":
        return cls(DataStatus.UNAVAILABLE, detail=detail)


class BookingStatus(StrEnum):
    CONFIRMED = "confirmed"
    CANCELLED = "cancelled"
    FAILED = "failed"
    PENDING = "pending"  # not definite: never answered automatically


@dataclass(frozen=True)
class Booking:
    booking_ref: str
    rider_id: str
    trip_date: date
    route_name: str
    scheduled_pickup: datetime
    status: BookingStatus


@dataclass(frozen=True)
class VehicleLocation:
    booking_ref: str
    description: str  # e.g. "2 stops away from your pickup"
    eta: datetime | None


@dataclass(frozen=True)
class ApprovedAnswer:
    topic: str
    version: str
    text: str  # written and approved by Cityflo, never generated
    approved_by: str


class BookingProvider(Protocol):
    name: str

    def bookings_for(self, rider_id: str, on: date) -> ProviderResult[tuple[Booking, ...]]: ...


class LiveTrackingProvider(Protocol):
    name: str

    def locate(self, booking_ref: str, at: datetime) -> ProviderResult[VehicleLocation]: ...


class KnowledgeBaseProvider(Protocol):
    name: str

    def approved_answer(self, topic: str) -> ProviderResult[ApprovedAnswer]: ...
