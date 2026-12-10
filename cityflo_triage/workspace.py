"""Persistent agent state (docs/ui-plan.md U0.1).

A run's assessment log is rewritten on every pipeline run; what humans do must outlive it. Human
actions therefore go to one persistent, hash-chained actions log, and a ticket's current state is a
*projection*: the run's assessment plus every human action on that ticket, in order.

- An action never rewrites an assessment. An override changes the projected priority; the
  assessed priority stays visible next to it.
- Every action records the run and a fingerprint of the ticket it was made against: its text and
  the structured fields that change decisions (booking, claimed amount, rider, creation time).
  Refund decisions also record a fingerprint of the refund evidence (trip rows, flags, outcomes).
  If either differs from the current run, the action is shown as `stale`, with the reason.
- The log is tamper-evident, not tamper-proof (see audit.py).
- Delivery is separate from automation: a recorded reply is not a delivered reply. The prototype
  has no outbound channel, so nothing writes REPLY_DELIVERED; the projection honours it if a real
  channel ever does.
- Claims, resolution and the P1 alert lifecycle are events in the same persistent log. Alert times
  are stored, so restarting the app never resets an escalation timer. Time comes from an
  injectable clock, so the 2- and 5-minute rules are tested without waiting.
- Raising a resolved ticket to P1 reopens it (TICKET_REOPENED) and starts a fresh alert cycle: the
  earlier alert and acknowledgement belonged to the closed case. Within an open case the earliest
  alert time stands. Any other priority change on a resolved ticket is refused.
- Every write checks state and records its event as one step under a lock shared by all writers in
  the process, so two agents can't both claim a ticket. One writer per actions log is enforced
  (audit.py): a second process or a second Workspace on the same log is refused. Close a Workspace
  (or use it as a context manager) to release the log.
- Limitation, documented not fixed: compound actions are not transactional. Raising a resolved
  ticket to P1 writes TICKET_REOPENED, then PRIORITY_CHANGED, then P1_ALERT_RAISED; a crash in
  between leaves the ticket reopened at its old priority (consistent, but not what was asked).
  Each single event is durable and atomic. See docs/future-improvements.md §5.
- Opening recovers an incomplete final record of the actions log, auditably (audit.py); the
  recovery record is kept on `recovery`.
- The false-escalation metric counts human-confirmed outcomes only (ui-plan §3.3).
"""
from __future__ import annotations

import hashlib
import functools
import json
import math
import threading
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Protocol
from zoneinfo import ZoneInfo

from .audit import SAFETY_OUTCOMES, AuditError, AuditLog, EventKind, read_log, verify_chain
from .automation.framework import Resolution
from .claude_client import fingerprint
from .domain import Priority, Ticket
from .pipeline import RUNS, RunResult
from .refunds import verified_fare

DEFAULT_ACTIONS = RUNS / "workspace" / "actions.jsonl"
DEFAULT_CONFIG = Path(__file__).resolve().parent.parent / "config" / "workspace.json"


class Clock(Protocol):
    def now(self) -> datetime: ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(timezone.utc)


@dataclass(frozen=True)
class WorkspaceConfig:
    version: str
    realert_after: timedelta
    escalate_after: timedelta
    ratio_alert: float
    min_adjudicated: int
    tz: ZoneInfo

    @classmethod
    def load(cls, path: Path = DEFAULT_CONFIG) -> "WorkspaceConfig":
        c = json.loads(path.read_text(encoding="utf-8"))
        return cls(c["version"], timedelta(seconds=c["realert_after_seconds"]),
                   timedelta(seconds=c["escalate_after_seconds"]), float(c["false_escalation_ratio_alert"]),
                   int(c["min_adjudicated_p1"]), ZoneInfo(c["metric_timezone"]))


class AlertState:
    NONE = "NONE"  # never P1
    ACTIVE = "ACTIVE"  # P1, unacknowledged, within the acknowledgement target
    REALERTED = "REALERTED"
    ESCALATED = "ESCALATED"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    CLEARED = "CLEARED"  # was alerted, no longer P1 or resolved, never acknowledged
NO_CHANNEL = "no outbound channel in the prototype"


def _hash(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()[:16]


def ticket_state_fingerprint(ticket: Ticket) -> str:
    """What an agent's action depends on. Wider than the model-input fingerprint (claude_client),
    which stays text-only so recorded extractions keep replaying."""
    return _hash({"model_input": fingerprint(ticket), "booking_ref": ticket.booking_ref,
                  "claimed_amount_inr": ticket.claimed_amount_inr, "rider_id": ticket.rider_id,
                  "created_at": ticket.created_at})


def refund_evidence_fingerprint(assessment) -> str | None:
    """The evidence a refund decision was made against: booking, trip-derived evidence, flags, outcomes."""
    if assessment is None or not assessment.outcomes:
        return None
    return _hash({"booking_ref": assessment.claims.booking_ref,
                  "outcomes": [{"claim": o.claim.claim_type.value if o.claim else None, "outcome": o.outcome.value,
                                "amount_inr": o.amount_inr, "evidence": o.evidence_summary,
                                "flags": [(f.flag.value, f.fields, f.detail) for f in o.flags]}
                               for o in assessment.outcomes]})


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
    stale: bool  # made against a different ticket or refund evidence than the current run's
    stale_reason: str = ""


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
    claimed_by: str | None = None
    claimed_at: str | None = None
    resolved_by: str | None = None
    resolved_at: str | None = None
    safety_outcome: str | None = None
    alert_raised_at: str | None = None
    realerted_at: str | None = None
    escalated_at: str | None = None
    timeline: list[dict] = field(default_factory=list)  # system and human events, oldest first

    @property
    def alert_state(self) -> str:
        if self.alert_raised_at is None:
            return AlertState.NONE
        if self.acknowledged_by:
            return AlertState.ACKNOWLEDGED
        if self.priority is not Priority.P1 or self.resolved_by:
            return AlertState.CLEARED
        if self.escalated_at:
            return AlertState.ESCALATED
        return AlertState.REALERTED if self.realerted_at else AlertState.ACTIVE


@dataclass(frozen=True)
class EscalationMetric:
    """False escalations to confirmed P1s for one day, from human-confirmed outcomes only."""

    day: date
    false_escalations: int
    confirmed: int
    min_adjudicated: int
    threshold: float
    ratio: float | None  # None when unavailable
    reason: str

    @property
    def available(self) -> bool:
        return self.ratio is not None

    @property
    def adjudicated(self) -> int:
        return self.false_escalations + self.confirmed

    @property
    def capacity_alert(self) -> bool:
        return self.ratio is not None and self.ratio > self.threshold


def project(run: RunResult, actions: list[dict]) -> dict[str, TicketState]:
    states: dict[str, TicketState] = {}
    evidence = {tid: refund_evidence_fingerprint(a) for tid, a in run.refunds.items()}
    for o in run.triage:
        t = o.ticket
        recorded = bool(o.automation and o.automation.resolution is Resolution.AUTO_RESPONDED and o.automation.reply)
        states[t.ticket_id] = TicketState(
            t.ticket_id, ticket_state_fingerprint(t), o.final.priority, o.final.priority, False, reply_recorded=recorded,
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
        reasons = []
        if ctx.get("ticket_state_fingerprint") != s.fingerprint:
            reasons.append("ticket changed since this action")
        if rec["kind"] == EventKind.REFUND_DECIDED.value and \
                ctx.get("refund_evidence_fingerprint") != evidence.get(s.ticket_id):
            reasons.append("refund evidence changed since this decision")
        view = ActionView(rec["seq"], rec["at"], rec["kind"], rec["actor"], rec["payload"], ctx.get("run_id"),
                          bool(reasons), "; ".join(reasons))
        s.timeline.append({"source": "actions", "seq": rec["seq"], "at": rec["at"], "kind": rec["kind"],
                           "actor": rec["actor"], "run_id": view.run_id, "stale": view.stale,
                           "stale_reason": view.stale_reason,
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
        elif kind == EventKind.TICKET_CLAIMED.value:
            s.claimed_by, s.claimed_at = rec["actor"], rec["at"]
        elif kind == EventKind.TICKET_RELEASED.value:
            s.claimed_by = s.claimed_at = None
        elif kind == EventKind.TICKET_RESOLVED.value:
            s.resolved_by, s.resolved_at = rec["actor"], rec["at"]
            s.safety_outcome = rec["payload"].get("safety_outcome")
            s.claimed_by = s.claimed_at = None
        elif kind == EventKind.TICKET_REOPENED.value:
            s.resolved_by = s.resolved_at = s.safety_outcome = None
            s.alert_raised_at = s.realerted_at = s.escalated_at = None  # fresh alert cycle
            s.acknowledged_by = s.acknowledged_at = None
        elif kind == EventKind.P1_ALERT_RAISED.value and s.alert_raised_at is None:
            s.alert_raised_at = rec["at"]  # earliest stands, across runs and reassessments
        elif kind == EventKind.P1_REALERTED.value and s.realerted_at is None:
            s.realerted_at = rec["at"]
        elif kind == EventKind.P1_ESCALATED.value and s.escalated_at is None:
            s.escalated_at = rec["at"]
    for s in states.values():
        s.timeline.sort(key=lambda e: (e["at"], e["source"] != "run", e["seq"]))
    return states


def _locked(method):
    """Run a writer's state check and its event append(s) atomically."""
    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    return wrapper


class Workspace:
    """The UI's single entry point for reading state and recording human actions."""

    def __init__(self, run: RunResult, actions_path: Path = DEFAULT_ACTIONS, clock: Clock | None = None,
                 config: WorkspaceConfig | None = None):
        self.run = run
        self.log = AuditLog(actions_path, recover=True)
        self.recovery = self.log.recovery
        self.outcomes = {o.ticket.ticket_id: o for o in run.triage}
        self._lock = threading.RLock()  # re-entrant: change_priority calls _act and tick
        self.clock = clock or SystemClock()
        self.config = config or WorkspaceConfig.load()
        self.tick()

    # --- alert lifecycle ------------------------------------------------------------------------

    @_locked
    def tick(self) -> list[dict]:
        """Raise, re-alert and escalate P1 alerts that are due. Idempotent: each event is logged once.
        Callers (the UI's requests and alert polling) run it before reading state."""
        now, written = self.clock.now(), []
        for s in self.states().values():
            if s.priority is not Priority.P1 or s.resolved_by:
                continue
            if s.alert_raised_at is None:
                written.append(self._system(EventKind.P1_ALERT_RAISED, s.ticket_id,
                                            {"assessed_priority": s.assessed_priority.value,
                                             "overridden": s.overridden}))
                continue
            if s.acknowledged_by:
                continue
            raised = datetime.fromisoformat(s.alert_raised_at)
            for kind, done, after in ((EventKind.P1_REALERTED, s.realerted_at, self.config.realert_after),
                                      (EventKind.P1_ESCALATED, s.escalated_at, self.config.escalate_after)):
                if done is None and now - raised >= after:
                    payload = {"alert_raised_at": s.alert_raised_at, "due_at": (raised + after).isoformat()}
                    if kind is EventKind.P1_ESCALATED:
                        payload["escalated_to"] = "support lead"
                    written.append(self._system(kind, s.ticket_id, payload))
        return written

    # --- false-escalation metric (ui-plan §3.3) -------------------------------------------------

    def false_escalation_metric(self, day: date | None = None) -> EscalationMetric:
        tz = self.config.tz
        day = day or self.clock.now().astimezone(tz).date()
        latest: dict[str, str] = {}  # ticket -> its last adjudication that day
        for rec in self.actions():
            if datetime.fromisoformat(rec["at"]).astimezone(tz).date() != day:
                continue
            p, kind, tid = rec["payload"], rec["kind"], rec["ticket_id"]
            if kind == EventKind.PRIORITY_CHANGED.value and p.get("false_escalation"):
                latest[tid] = "false"
            elif kind == EventKind.TICKET_RESOLVED.value and p.get("safety_outcome") in SAFETY_OUTCOMES:
                latest[tid] = "false" if p["safety_outcome"] == "false_escalation" else "confirmed"
        false_n = sum(v == "false" for v in latest.values())
        confirmed = len(latest) - false_n
        m = dict(day=day, false_escalations=false_n, confirmed=confirmed, min_adjudicated=self.config.min_adjudicated,
                 threshold=self.config.ratio_alert)
        if len(latest) < self.config.min_adjudicated:
            return EscalationMetric(**m, ratio=None, reason=f"unavailable: {len(latest)} human-confirmed P1 "
                                    f"outcomes, fewer than {self.config.min_adjudicated}")
        if confirmed == 0:
            return EscalationMetric(**m, ratio=None, reason="unavailable: no confirmed P1 (ratio undefined)")
        return EscalationMetric(**m, ratio=false_n / confirmed, reason="")

    # --- claims and resolution ------------------------------------------------------------------

    @_locked
    def claim(self, ticket_id: str, actor: str) -> dict:
        s = self.state(ticket_id)
        if s.resolved_by:
            raise AuditError(f"{ticket_id} is resolved")
        if s.claimed_by:
            raise AuditError(f"{ticket_id} is already claimed by {s.claimed_by}")
        return self._act(EventKind.TICKET_CLAIMED, ticket_id, actor)

    @_locked
    def claim_next(self, actor: str, order) -> dict | None:
        """Claim the first ticket that `order(states)` lists and nobody holds. The choice and the
        claim happen under one lock, so concurrent callers never get the same ticket and a P1 raised
        a moment earlier is already in the order. Returns the claim record, or None if none is free."""
        states = self.states()
        for tid in order(states):
            s = states[tid]
            if not s.claimed_by and not s.resolved_by:
                return self._act(EventKind.TICKET_CLAIMED, tid, actor)
        return None

    @_locked
    def release(self, ticket_id: str, actor: str) -> dict:
        s = self.state(ticket_id)
        if s.claimed_by != (actor or "").strip():
            raise AuditError(f"{ticket_id} is not claimed by {actor}")
        return self._act(EventKind.TICKET_RELEASED, ticket_id, actor)

    @_locked
    def resolve(self, ticket_id: str, actor: str, safety_outcome: str | None = None, comment: str = "") -> dict:
        self.tick()  # an alert this ends first records any re-alert or escalation already due
        s = self.state(ticket_id)
        if s.claimed_by != (actor or "").strip():
            raise AuditError(f"{ticket_id} must be claimed by {actor} before resolving")
        if s.priority is Priority.P1 and safety_outcome not in SAFETY_OUTCOMES:
            raise AuditError(f"resolving a P1 needs safety_outcome in {sorted(SAFETY_OUTCOMES)}")
        if s.priority is not Priority.P1 and safety_outcome is not None:
            raise AuditError("safety_outcome is recorded only when resolving a P1")
        payload = {"priority": s.priority.value, "comment": comment}
        if safety_outcome is not None:
            payload["safety_outcome"] = safety_outcome
        return self._act(EventKind.TICKET_RESOLVED, ticket_id, actor, **payload)

    def close(self) -> None:
        self.log.close()

    def __enter__(self) -> "Workspace":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    @property
    def actions_path(self) -> Path:
        return self.log.path

    @_locked
    def actions(self) -> list[dict]:  # locked so a read never sees a half-written line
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

    @_locked
    def acknowledge(self, ticket_id: str, actor: str) -> dict:
        self.tick()  # a late acknowledgement must not erase an escalation that was already due
        s = self.state(ticket_id)
        if s.priority is not Priority.P1:
            raise AuditError(f"{ticket_id} is {s.priority.value}, not P1: nothing to acknowledge")
        if s.acknowledged_by:
            raise AuditError(f"{ticket_id} already acknowledged by {s.acknowledged_by}")
        return self._act(EventKind.P1_ACKNOWLEDGED, ticket_id, actor)

    @_locked
    def change_priority(self, ticket_id: str, actor: str, to: str, reason_code: str | None = None,
                        comment: str = "") -> dict:
        self.tick()  # a downgrade ends the alert: record any re-alert or escalation already due
        s = self.state(ticket_id)
        if to == s.priority.value:
            raise AuditError(f"{ticket_id} is already {to}")
        if s.resolved_by:
            if to != Priority.P1.value:
                raise AuditError(f"{ticket_id} is resolved: only raising it to P1 (which reopens it) is allowed")
            self._act(EventKind.TICKET_REOPENED, ticket_id, actor, reason="raised to P1",
                      resolved_by=s.resolved_by, resolved_at=s.resolved_at)
        payload = {"from": s.priority.value, "to": to, "comment": comment}  # "from" is server-side, never client
        if reason_code is not None:
            payload["reason_code"] = reason_code
        rec = self._act(EventKind.PRIORITY_CHANGED, ticket_id, actor, **payload)
        if to == Priority.P1.value:
            self.tick()  # a raise to P1 alerts at once, not at the next poll
        return rec

    @_locked
    def add_note(self, ticket_id: str, actor: str, text: str) -> dict:
        if not text.strip():
            raise AuditError("a note needs text")
        return self._act(EventKind.NOTE_ADDED, ticket_id, actor, text=text.strip())

    @_locked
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
            if not isinstance(amount_inr, (int, float)) or not math.isfinite(amount_inr) or amount_inr < 0:
                raise AuditError("amount must be a finite, non-negative number")
            fare = verified_fare(ra)
            payload["above_fare"] = None if fare is None else amount_inr > fare  # None: no reliable fare
        return self._act(EventKind.REFUND_DECIDED, ticket_id, actor,
                         _evidence=refund_evidence_fingerprint(ra), **payload)

    def _require(self, ticket_id: str) -> None:
        if ticket_id not in self.outcomes:
            raise AuditError(f"unknown ticket {ticket_id}")

    def _act(self, kind: EventKind, ticket_id: str, actor: str, _evidence: str | None = None, **payload) -> dict:
        self._require(ticket_id)
        payload["context"] = {"run_id": self.run.run_id,
                              "ticket_state_fingerprint": ticket_state_fingerprint(self.outcomes[ticket_id].ticket)}
        if _evidence is not None:
            payload["context"]["refund_evidence_fingerprint"] = _evidence
        return self.log.human_action(kind, ticket_id, actor.strip() if actor else actor, at=self.clock.now(),
                                     **payload)

    def _system(self, kind: EventKind, ticket_id: str, payload: dict) -> dict:
        payload["context"] = {"run_id": self.run.run_id,
                              "ticket_state_fingerprint": ticket_state_fingerprint(self.outcomes[ticket_id].ticket)}
        return self.log.append(kind, payload, ticket_id, actor="system", at=self.clock.now())
