"""Core domain types shared across the pipeline.

Plain frozen dataclasses: they are the typed contract other teams plug into, and they serialise
to JSON without a framework.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum


class Priority(StrEnum):
    """How fast a human must see a ticket (triage-policy §3). Independent of automation (D1)."""

    P1 = "P1"
    UNASSESSED = "UNASSESSED"
    P2 = "P2"
    P3 = "P3"


class Intent(StrEnum):
    """Closed intent list (triage-policy §2)."""

    REFUND_CLAIM = "refund_claim"
    SERVICE_COMPLAINT = "service_complaint"
    LOST_ITEM = "lost_item"
    WHERE_IS_MY_BUS = "where_is_my_bus"
    BOOKING_STATUS_QUERY = "booking_status_query"
    PICKUP_CHANGE_PROCESS_QUESTION = "pickup_change_process_question"
    PICKUP_CHANGE_REQUEST = "pickup_change_request"
    ACCOUNT_QUERY = "account_query"
    POSITIVE_FEEDBACK = "positive_feedback"
    OTHER = "other"


SAFETY_FACTS: frozenset[str] = frozenset({
    "minor_involved",
    "unwanted_contact_or_harassment",
    "physical_danger_or_injury",
    "staff_misconduct",
    "personal_data_misuse",
    "payment_fraud",
})


@dataclass(frozen=True)
class ThreadMessage:
    sender: str  # "rider" | "agent", as given in the source
    at: datetime | None
    text: str


@dataclass(frozen=True)
class Ticket:
    """A support ticket as it landed. Rider-authored fields are untrusted data."""

    ticket_id: str
    channel: str
    created_at: datetime | None  # device/system-reported; None if missing/invalid; never used for queue order
    rider_id: str
    body: str
    ingested_at: datetime  # stamped by us on receipt; used for queue order
    subject: str = ""
    booking_ref: str | None = None
    claimed_amount_inr: float | None = None
    thread: tuple[ThreadMessage, ...] = ()
    attachments: tuple[str, ...] = ()


@dataclass(frozen=True)
class TriageView:
    """The validated triage outcome that downstream stages (automation, UI) may read.

    Every flag here comes from quote-validated facts or deterministic rules, never from raw
    model text.
    """

    ticket_id: str
    priority: Priority
    intent: Intent | None = None
    safety_facts: frozenset[str] = field(default_factory=frozenset)
    safety_net_hit: bool = False
    billing_dispute: bool = False
    manipulation_attempt: bool = False
    # Supporting facts for the automation gates (triage-policy §7):
    mixed_request: bool = False  # a complaint or second request alongside the main intent
    follow_up_to_open_human_ticket: bool = False
    disputes_app_information: bool = False  # rider says what the app shows is wrong
    booking_date_reference: str | None = None  # "today" | "tomorrow" | "YYYY-MM-DD"
    knowledge_topic: str | None = None  # e.g. "pickup_change"
