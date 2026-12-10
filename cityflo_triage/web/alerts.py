"""The alert band and the lead view's escalations (docs/ui-plan.md §2.2, §3.2; policy §3 and T4).

Everything here is read from the projection: alert, re-alert and escalation times are the persisted
P1_ALERT_RAISED / P1_REALERTED / P1_ESCALATED events, so ages and states survive a restart. The same
dict is rendered by the server (first paint, and without JavaScript) and served as JSON for polling.
"""
from __future__ import annotations

from datetime import datetime

from ..domain import Priority
from ..workspace import AlertState, Workspace

OPEN_ALERT = (AlertState.ACTIVE, AlertState.REALERTED, AlertState.ESCALATED)
LABEL = {AlertState.ACTIVE: "new", AlertState.REALERTED: "re-alerted",
         AlertState.ESCALATED: "escalated to the support lead"}


def _age(now: datetime, at: str) -> int:
    return max(0, int((now - datetime.fromisoformat(at)).total_seconds()))


def _local(at: datetime | str, ws: Workspace) -> str:
    t = datetime.fromisoformat(at) if isinstance(at, str) else at
    return t.astimezone(ws.config.tz).strftime("%H:%M")


def band(ws: Workspace) -> dict:
    """Unacknowledged P1s (oldest alert first), one consolidated UNASSESSED alert, the capacity alert."""
    now, states = ws.clock.now(), ws.states()
    p1 = sorted((s for s in states.values() if s.alert_state in OPEN_ALERT), key=lambda s: s.alert_raised_at)
    unassessed = [s for s in states.values() if s.priority is Priority.UNASSESSED and not s.resolved_by]
    oldest = min((ws.outcomes[s.ticket_id].ticket.ingested_at for s in unassessed), default=None)
    metric = ws.false_escalation_metric()
    return {
        "as_of": now.isoformat(),
        "p1": [{"ticket_id": s.ticket_id, "url": f"/tickets/{s.ticket_id}", "state": s.alert_state,
                "label": LABEL[s.alert_state], "raised_at": s.alert_raised_at,
                "raised_local": _local(s.alert_raised_at, ws), "age_seconds": _age(now, s.alert_raised_at),
                "claimed_by": s.claimed_by} for s in p1],
        "unassessed": {"count": len(unassessed), "oldest_local": _local(oldest, ws),
                       "url": "/"} if unassessed else None,
        "capacity": {"ratio": round(metric.ratio, 1), "threshold": metric.threshold, "day": metric.day.isoformat(),
                     "url": "/lead"} if metric.capacity_alert else None,
    }


def escalations(ws: Workspace) -> list[dict]:
    """Open P1s that reached the escalation time, acknowledged since or not (lead view)."""
    now = ws.clock.now()
    out = [s for s in ws.states().values() if s.escalated_at and not s.resolved_by and s.priority is Priority.P1]
    return [{"ticket_id": s.ticket_id, "url": f"/tickets/{s.ticket_id}",
             "raised_local": _local(s.alert_raised_at, ws), "escalated_local": _local(s.escalated_at, ws),
             "age_seconds": _age(now, s.alert_raised_at), "acknowledged_by": s.acknowledged_by,
             "acknowledged_local": _local(s.acknowledged_at, ws) if s.acknowledged_at else None,
             "claimed_by": s.claimed_by}
            for s in sorted(out, key=lambda s: s.escalated_at)]
