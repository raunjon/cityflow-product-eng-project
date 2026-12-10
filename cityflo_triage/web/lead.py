"""The lead view's U6 slots: downgrades with the false-escalation metric (ui-plan §3.3), the
integrity of both logs (§3.1), and the run's provenance."""
from __future__ import annotations

from datetime import datetime

from ..audit import AuditError, EventKind, read_log
from ..workspace import Workspace

UNAVAILABLE = "unavailable — insufficient human-confirmed outcomes"
ALTERED = "integrity check failed — log altered"


def lead_view(ws: Workspace) -> dict:
    tz = ws.config.tz

    def local(at: str) -> str:
        return datetime.fromisoformat(at).astimezone(tz).strftime("%Y-%m-%d %H:%M")

    downgrades = [{"ticket_id": r["ticket_id"], "at": local(r["at"]), "actor": r["actor"],
                   "from": r["payload"].get("from"), "to": r["payload"].get("to"),
                   "reason_code": r["payload"].get("reason_code"), "comment": r["payload"].get("comment", ""),
                   "false_escalation": bool(r["payload"].get("false_escalation"))}
                  for r in ws.actions()
                  if r["kind"] == EventKind.PRIORITY_CHANGED.value and r["payload"].get("downgrade")]
    downgrades.reverse()  # newest first
    integrity = {name: {"intact": ok, "detail": detail}
                 for name, (ok, detail) in ws.integrity().items()}
    try:
        started = read_log(ws.run.audit_path)[0]
        provenance = {"at": local(started["at"]), **started["payload"]} \
            if started["kind"] == EventKind.RUN_STARTED.value else None
    except (AuditError, IndexError):
        provenance = None
    return {"metric": ws.false_escalation_metric(), "unavailable_label": UNAVAILABLE, "downgrades": downgrades,
            "integrity": integrity, "altered_label": ALTERED, "provenance": provenance,
            "run_id": ws.run.run_id}
