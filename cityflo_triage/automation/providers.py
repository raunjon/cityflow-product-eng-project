"""The only provider implementations the app uses: the supplied data has no bookings feed,
no live tracking and no approved answers, so each returns UNAVAILABLE. Nothing is fabricated (D4).
"""
from __future__ import annotations

from datetime import date, datetime

from .contracts import ApprovedAnswer, Booking, ProviderResult, VehicleLocation


class UnavailableBookingProvider:
    name = "unavailable:booking"

    def bookings_for(self, rider_id: str, on: date) -> ProviderResult[tuple[Booking, ...]]:
        return ProviderResult.unavailable("no booking system connected (trips.csv holds completed trips, not bookings)")


class UnavailableLiveTrackingProvider:
    name = "unavailable:tracking"

    def locate(self, booking_ref: str, at: datetime) -> ProviderResult[VehicleLocation]:
        return ProviderResult.unavailable("no live tracking connected (supplied data has no GPS or ETA)")


class UnavailableKnowledgeBaseProvider:
    name = "unavailable:knowledge_base"

    def approved_answer(self, topic: str) -> ProviderResult[ApprovedAnswer]:
        return ProviderResult.unavailable("no approved answers supplied by Cityflo")
