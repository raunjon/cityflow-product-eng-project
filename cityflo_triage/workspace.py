"""Persistent agent state (docs/ui-plan.md U0.1).

A run's assessment log is rewritten on every pipeline run; what humans do must outlive it. Human
actions therefore go to one persistent, hash-chained actions log, and a ticket's current state is a
*projection*: the run's assessment plus every human action on that ticket, in order.

- An action never rewrites an assessment. An override changes the projected priority; the
  assessed priority stays visible next to it.
- Every action records the run and ticket fingerprint it was made against, so a later reader can
  tell whether the agent saw the same ticket the current run assessed (`stale`).
- The log is tamper-evident, not tamper-proof (see audit.py).
- Delivery is separate from automation: a recorded reply is not a delivered reply. The prototype
  has no outbound channel, so nothing writes REPLY_DELIVERED; the projection honours it if a real
  channel ever does.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .audit import AuditError, AuditLog, EventKind, read_log, verify_chain
from .automation.framework import Resolution
from .claude_client import fingerprint
from .domain import Priority
from .pipeline import RUNS, RunResult

DEFAULT_ACTIONS = RUNS / "workspace" / "actions.jsonl"
NO_CHANNEL = "no outbound channel in the prototype"


class Delivery:
    NOT_APPLICABLE = "NOT_APPLICABLE"  # no automatic reply was recorded
    NOT_DELIVERED = "NOT_DELIVERED"
    DELIVERED = "DELIVERED"


@dataclass
class ActionView:
    seq: int
    at: str
    kind: str
    actor: str
    payload: dict
    run_id: str | None
    stale: bool  # made against a different version of the ticket than the current run assessed


@dataclass
class TicketState:
    ticket_id: str
    fingerprint: str
    assessed_priority: Priority  # what triage decided; never changed by humans
    priority: Priority  # after human overrides
    overridden: bool
    acknowledged_by: str | None = None
    acknowledged_at: str | None = None
    notes: list[ActionView] = field(default_factory=list)
    overrides: list[ActionView] = field(default_factory=list)
    refund_decisions: list[ActionView] = field(default_factory=list)
    reply_recorded: bool = False
    delivery: str = Delivery.NOT_APPLICABLE
    delivery_detail: str = ""
    timeline: list[dict] = field(default_factory=list)  # system and human events, oldest first


def project(run: RunResult, actions: list[dict]) -> dict[str, TicketState]:
    states: dict[str, TicketState] = {}
    for o in run.triage:
        t = o.ticket
        recorded = bool(o.automation and o.automation.resolution is Resolution.AUTO_RESPONDED and o.automation.reply)
        states[t.ticket_id] = TicketState(
            t.ticket_id, fingerprint(t), o.final.priority, o.final.priority, False, reply_recorded=recorded,
            delivery=Delivery.NOT_DELIVERED if recorded else Delivery.NOT_APPLICABLE,
            delivery_detail=NO_CHANNEL if recorded else "")
    for rec in read_log(run.audit_path):
        s = states.get(rec.get("ticket_id") or "")
        if s is not None:
            s.timeline.append({"source": "run", "seq": rec["seq"], "at": rec["at"], "kind": rec["kind"],
                               "actor": rec["actor"], "run_id": run.run_id})
    for rec in actions:
        s = states.get(rec.get("ticket_id") or "")
        if s is None:
            continue  # ticket not in this run's data; kept in the log, not shown
        ctx = rec["payload"].get("context", {})
        view = ActionView(rec["seq"], rec["at"], rec["kind"], rec["actor"], rec["payload"], ctx.get("run_id"),
                          ctx.get("ticket_fingerprint") != s.fingerprint)
        s.timeline.append({"source": "actions", "seq": rec["seq"], "at": rec["at"], "kind": rec["kind"],
                           "actor": rec["actor"], "run_id": view.run_id, "stale": view.stale,
                           "payload": {k: v for k, v in rec["payload"].items() if k != "context"}})
        kind = rec["kind"]
        if kind == EventKind.PRIORITY_CHANGED.value:
            s.priority = Priority(rec["payload"]["to"])
            s.overridden = s.priority != s.assessed_priority
            s.overrides.append(view)
        elif kind == EventKind.P1_ACKNOWLEDGED.value and s.acknowledged_by is None:
            s.acknowledged_by, s.acknowledged_at = rec["actor"], rec["at"]
        elif kind == EventKind.NOTE_ADDED.value:
            s.notes.append(view)
        elif kind == EventKind.REFUND_DECIDED.value:
            s.refund_decisions.append(view)
        elif kind == EventKind.REPLY_DELIVERED.value and s.reply_recorded:
            s.delivery, s.delivery_detail = Delivery.DELIVERED, rec["payload"].get("channel", "")
    for s in states.values():
        s.timeline.sort(key=lambda e: (e["at"], e["source"] != "run", e["seq"]))
    return states


class Workspace:
    """The UI's single entry point for reading state and recording human actions."""

    def __init__(self, run: RunResult, actions_path: Path = DEFAULT_ACTIONS):
        self.run = run
        self.log = AuditLog(actions_path)
        self.outcomes = {o.ticket.ticket_id: o for o in run.triage}

    @property
    def actions_path(self) -> Path:
        return self.log.path

    def actions(self) -> list[dict]:
        return read_log(self.log.path) if self.log.path.exists() else []

    def states(self) -> dict[str, TicketState]:
        return project(self.run, self.actions())

    def state(self, ticket_id: str) -> TicketState:
        self._require(ticket_id)
        return self.states()[ticket_id]

    def integrity(self) -> dict[str, tuple[bool, str]]:
        out = {"run": verify_chain(self.run.audit_path)}
        out["actions"] = verify_chain(self.log.path) if self.log.path.exists() else (True, "0 records intact")
        return out

    # --- human actions: validated here and in AuditLog.human_action ---------------------------

    def acknowledge(self, ticket_id: str, actor: str) -> dict:
        s = self.state(ticket_id)
        if s.priority is not Priority.P1:
            raise AuditError(f"{ticket_id} is {s.priority.value}, not P1: nothing to acknowledge")
        if s.acknowledged_by:
            raise AuditError(f"{ticket_id} already acknowledged by {s.acknowledged_by}")
        return self._act(EventKind.P1_ACKNOWLEDGED, ticket_id, actor)

    def change_priority(self, ticket_id: str, actor: str, to: str, reason_code: str | None = None,
                        comment: str = "") -> dict:
        s = self.state(ticket_id)
        if to == s.priority.value:
            raise AuditError(f"{ticket_id} is already {to}")
        payload = {"from": s.priority.value, "to": to, "comment": comment}  # "from" is server-side, never client
        if reason_code is not None:
            payload["reason_code"] = reason_code
        return self._act(EventKind.PRIORITY_CHANGED, ticket_id, actor, **payload)

    def add_note(self, ticket_id: str, actor: str, text: str) -> dict:
        if not text.strip():
            raise AuditError("a note needs text")
        return self._act(EventKind.NOTE_ADDED, ticket_id, actor, text=text.strip())

    def decide_refund(self, ticket_id: str, actor: str, decision: str, reason: str,
                      amount_inr: float | None = None) -> dict:
        self._require(ticket_id)
        ra = self.run.refunds.get(ticket_id)
        if ra is None or not ra.outcomes:
            raise AuditError(f"{ticket_id} has no refund reconciliation to decide on")
        payload = {"decision": decision, "reason": reason.strip(), "amount_inr": amount_inr,
                   "system_outcomes": [o.outcome.value for o in ra.outcomes],
                   "policy_version": ra.outcomes[0].policy_version}
        if amount_inr is not None:
            if amount_inr < 0:
                raise AuditError("amount cannot be negative")
            fare = ra.outcomes[0].evidence_summary.get("fare_inr")
            payload["above_fare"] = fare is not None and amount_inr > fare
        return self._act(EventKind.REFUND_DECIDED, ticket_id, actor, **payload)

    def _require(self, ticket_id: str) -> None:
        if ticket_id not in self.outcomes:
            raise AuditError(f"unknown ticket {ticket_id}")

    def _act(self, kind: EventKind, ticket_id: str, actor: str, **payload) -> dict:
        self._require(ticket_id)
        payload["context"] = {"run_id": self.run.run_id,
                              "ticket_fingerprint": fingerprint(self.outcomes[ticket_id].ticket)}
        return self.log.human_action(kind, ticket_id, actor.strip() if actor else actor, **payload)
