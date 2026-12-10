"""Ticket-page panels (docs/ui-plan.md §2.2). Each module builds a plain view model from the run
and the projected state; its partial in templates/panels/ renders it, escaped. Panels are listed
in page order (safety before money); later tasks add theirs to PANELS."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from . import assessment, automation, message, refund, related, timeline, trip


@dataclass(frozen=True)
class Panel:
    name: str  # the page slot and the fragment route: /tickets/{id}/panels/{name}
    title: str
    template: str
    build: Callable  # (PanelContext) -> view model


@dataclass(frozen=True)
class PanelContext:
    workspace: object
    outcome: object  # TriageOutcome
    state: object  # TicketState
    trip_overlaps: dict


PANELS: dict[str, Panel] = {p.name: p for p in (
    Panel("message", "Rider message", "panels/_message.html", message.build),
    Panel("assessment", "Assessment", "panels/_assessment.html", assessment.build),
    Panel("related", "Related tickets and incident", "panels/_related.html", related.build),
    Panel("automation", "Automation", "panels/_automation.html", automation.build),
    Panel("refund", "Refund", "panels/_refund.html", refund.build),
    Panel("trip", "Trip context", "panels/_trip.html", trip.build),
    Panel("timeline", "Actions and audit timeline", "panels/_timeline.html", timeline.build),
)}
