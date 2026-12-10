"""Synthetic test helpers. No supplied ticket text is used anywhere in the tests."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from cityflo_triage.domain import Ticket, ThreadMessage
from cityflo_triage.extraction import FLAG_FACTS, PROMPT_VERSION, ExtractionRecord, ExtractionStatus

IST = timezone(timedelta(hours=5, minutes=30))
T0 = datetime(2030, 3, 1, 9, 0, tzinfo=IST)


def make_ticket(tid="TCK-T-1", body="The AC was weak today.", rider="R-9001", booking=None, channel="app",
                subject="", minutes=0, thread=()) -> Ticket:
    at = T0 + timedelta(minutes=minutes)
    return Ticket(tid, channel, at, rider, body, at, subject=subject, booking_ref=booking,
                  thread=tuple(ThreadMessage(s, at, x) for s, x in thread))


def output(intent="service_complaint", intent_quote="", facts=None, spans=(), booking_date=None,
           booking_quote="", topic=None) -> dict:
    """Build a schema-shaped model output. facts: {name: quote} for present facts."""
    facts = facts or {}
    return {
        "facts": {f: {"present": f in facts, "quote": facts.get(f, ""), "basis": "test"} for f in FLAG_FACTS},
        "intent": {"value": intent, "quote": intent_quote},
        "manipulation_spans": list(spans),
        "booking_date_reference": {"value": booking_date, "quote": booking_quote},
        "knowledge_topic": topic,
    }


class ScriptedExtractor:
    """Returns a fixed output per ticket id; anything missing fails (as a broken model would)."""

    model = "scripted"

    def __init__(self, outputs: dict[str, dict | None]):
        self.outputs = outputs

    def extract(self, ticket):
        out = self.outputs.get(ticket.ticket_id)
        if out is None:
            return ExtractionRecord(ticket.ticket_id, ExtractionStatus.FAILED, self.model, PROMPT_VERSION,
                                    error="scripted failure")
        return ExtractionRecord(ticket.ticket_id, ExtractionStatus.OK, self.model, PROMPT_VERSION, parsed=out)
