"""Fixed, versioned reply templates (triage-policy §7.4).

Replies are filled only with provider fields. Ticket text and model text never reach a reply,
and no template carries a ratings prompt (rev. C rejected).
"""
from __future__ import annotations

import string
from dataclasses import dataclass
from types import MappingProxyType


@dataclass(frozen=True)
class Template:
    template_id: str
    version: str
    text: str

    def fields(self) -> frozenset[str]:
        return frozenset(f for _, f, _, _ in string.Formatter().parse(self.text) if f)


@dataclass(frozen=True)
class RenderedReply:
    template_id: str
    version: str
    text: str
    fields: MappingProxyType


def render(template: Template, **values: str) -> RenderedReply:
    """Fill a template. Every field must be supplied and non-empty: no partial answers."""
    missing = template.fields() - {k for k, v in values.items() if str(v).strip()}
    extra = set(values) - template.fields()
    if missing or extra:
        raise ValueError(f"template {template.template_id}: missing={sorted(missing)} extra={sorted(extra)}")
    return RenderedReply(template.template_id, template.version,
                         template.text.format(**values), MappingProxyType(dict(values)))


POSITIVE_FEEDBACK_ACK = Template(
    "positive_feedback_ack", "v1",
    "Thank you for taking the time to share this. We've passed your feedback on to the team.",
)
BOOKING_CONFIRMED = Template(
    "booking_confirmed", "v1",
    "Your booking {booking_ref} on {route_name} for {trip_date} is confirmed. "
    "Scheduled pickup: {scheduled_pickup}.",
)
BOOKING_NOT_CONFIRMED = Template(
    "booking_not_confirmed", "v1",
    "We could not find a confirmed booking for {trip_date}: booking {booking_ref} on {route_name} "
    "shows as {status}. You can book again in the app; if you were charged, reply here and an agent will check.",
)
KNOWLEDGE_ANSWER = Template(
    "knowledge_answer", "v1",
    "{answer_text}",
)
BUS_LOCATION = Template(
    "bus_location", "v1",
    "Your bus for booking {booking_ref} ({route_name}) is {location} as of {as_of}. "
    "Estimated arrival at your stop: {eta}.",
)
