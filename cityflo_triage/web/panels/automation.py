"""Panel 5: what automation did and why. A recorded reply is never shown as sent: delivery is a
separate state (docs/ui-plan.md §3.4)."""
from __future__ import annotations

from dataclasses import dataclass

from ...automation.contracts import DataStatus
from ...automation.framework import Resolution
from ...workspace import Delivery


@dataclass(frozen=True)
class AutomationView:
    ran: bool
    eligible: bool = False
    eligibility_reason: str = ""
    identity_gate: str = ""  # "blocked: …" or "not blocked"
    handler: str | None = None
    data_status: str | None = None
    provenance: tuple[tuple[str, str, bool, bool], ...] = ()  # (source, as_of, independent, fixture)
    answered: bool = False
    fallback_reason: str | None = None
    reply_label: str | None = None  # "template_id@version"
    reply_text: str | None = None
    delivery: str = ""
    attempted_at: str | None = None


def delivery_text(state) -> str:
    if state.delivery == Delivery.DELIVERED:
        return f"delivered ({state.delivery_detail})" if state.delivery_detail else "delivered"
    if state.delivery == Delivery.NOT_DELIVERED:
        return f"not delivered — {state.delivery_detail}" if state.delivery_detail else "not delivered"
    return "nothing to deliver"


def build(ctx) -> AutomationView:
    a = ctx.outcome.automation
    if a is None:
        return AutomationView(ran=False, delivery=delivery_text(ctx.state))
    answered = a.resolution is Resolution.AUTO_RESPONDED
    blocked = a.data_status is DataStatus.UNVERIFIED_IDENTITY
    return AutomationView(
        ran=True, eligible=a.eligibility.eligible, eligibility_reason=a.eligibility.reason,
        identity_gate=f"blocked: {a.detail}" if blocked else "not blocked",
        handler=a.handler, data_status=str(a.data_status) if a.data_status else None,
        provenance=tuple((p.source, p.as_of.isoformat(), p.independent_of_rider_app, p.source.startswith("FIXTURE:"))
                         for p in a.provenance),
        answered=answered, fallback_reason=None if answered else (a.detail or "handed to a human"),
        reply_label=f"{a.reply.template_id}@{a.reply.version}" if a.reply else None,
        reply_text=a.reply.text if a.reply else None,
        delivery=delivery_text(ctx.state), attempted_at=a.attempted_at.isoformat() if a.attempted_at else None,
    )
