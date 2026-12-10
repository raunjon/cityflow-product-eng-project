"""TEST FIXTURES ONLY: synthetic providers that exercise automation success and failure paths.

Nothing here is supplied Cityflo data, and none of it is wired into the app (D4). Every value
carries provenance source "FIXTURE:…" so it can't be mistaken for real data.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import date, datetime

from cityflo_triage.automation.contracts import (ApprovedAnswer, Booking, DataStatus, Provenance,
                                                 ProviderResult, VehicleLocation)


@dataclass
class FixtureBookingProvider:
    bookings: tuple[Booking, ...] = ()
    as_of: datetime | None = None
    status: DataStatus = DataStatus.OK
    calls: list = field(default_factory=list)
    name: str = "FIXTURE:booking"

    def bookings_for(self, rider_id: str, on: date) -> ProviderResult[tuple[Booking, ...]]:
        self.calls.append((rider_id, on))
        if self.status is not DataStatus.OK:
            return ProviderResult(self.status, detail="fixture status")
        hits = tuple(b for b in self.bookings if b.rider_id == rider_id and b.trip_date == on)
        return ProviderResult(DataStatus.OK, hits, Provenance(self.name, self.as_of))


@dataclass
class FixtureTrackingProvider:
    location: VehicleLocation | None = None
    as_of: datetime | None = None
    independent: bool = False
    name: str = "FIXTURE:tracking"

    def locate(self, booking_ref: str, at: datetime) -> ProviderResult[VehicleLocation]:
        if self.location is None:
            return ProviderResult(DataStatus.NOT_FOUND, detail="fixture: no location")
        return ProviderResult(DataStatus.OK, self.location,
                              Provenance(self.name, self.as_of, independent_of_rider_app=self.independent))


@dataclass
class FixtureKnowledgeBase:
    answers: dict[str, ApprovedAnswer] = field(default_factory=dict)
    name: str = "FIXTURE:knowledge_base"
    as_of: datetime | None = None

    def approved_answer(self, topic: str) -> ProviderResult[ApprovedAnswer]:
        if topic not in self.answers:
            return ProviderResult(DataStatus.NOT_FOUND, detail=f"fixture: no answer for {topic}")
        return ProviderResult(DataStatus.OK, self.answers[topic], Provenance(self.name, self.as_of))


class SlowBookingProvider:
    name = "FIXTURE:slow_booking"

    def bookings_for(self, rider_id, on):
        time.sleep(1.0)
        return ProviderResult(DataStatus.OK, ())


class BrokenTrackingProvider:
    name = "FIXTURE:broken_tracking"

    def locate(self, booking_ref, at):
        raise ConnectionError("fixture failure")
