"""Audit trail (brief §3): for every consequential output, what the model saw, what it said,
which rule decided, and what a human later did.

Append-only JSONL, one file per run, hash-chained: tamper-evident, not tamper-proof. An edit or
deletion is detectable (`verify_chain`); a full rewrite with recomputed hashes is not. Records include the exact model input, so they contain rider PII: the
runs/ directory is git-ignored and must be stored like the ticket system itself.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import subprocess
import threading
from datetime import date, datetime, timezone
from enum import Enum, StrEnum
from pathlib import Path
from typing import Any

GENESIS = "0" * 64


def _plain(o: Any) -> Any:
    """JSON-safe, deterministic representation of our dataclasses/enums."""
    if dataclasses.is_dataclass(o) and not isinstance(o, type):
        return {f.name: _plain(getattr(o, f.name)) for f in dataclasses.fields(o)}
    if isinstance(o, Enum):
        return o.value
    if isinstance(o, (datetime, date)):
        return o.isoformat()
    if isinstance(o, dict):
        return {str(k): _plain(v) for k, v in o.items()}
    if isinstance(o, (list, tuple, set, frozenset)):
        items = [_plain(v) for v in o]
        return sorted(items, key=lambda x: json.dumps(x, sort_keys=True)) if isinstance(o, (set, frozenset)) else items
    if hasattr(o, "items") and callable(o.items):  # MappingProxyType
        return {str(k): _plain(v) for k, v in o.items()}
    return o


def _digest(body: dict) -> str:
    # allow_nan=False: NaN/Infinity are not JSON and must never reach the log (raises before writing).
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False, allow_nan=False).encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def git_revision(root: Path) -> str:
    try:
        rev = subprocess.run(["git", "-C", str(root), "rev-parse", "--short", "HEAD"], capture_output=True,
                             text=True, timeout=5).stdout.strip()
        dirty = subprocess.run(["git", "-C", str(root), "status", "--porcelain"], capture_output=True,
                               text=True, timeout=5).stdout.strip()
        return f"{rev}{'+uncommitted' if dirty else ''}" or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


class EventKind(StrEnum):
    RUN_STARTED = "RUN_STARTED"
    TICKET_ASSESSED = "TICKET_ASSESSED"
    # Written only by a real outbound channel (none in the prototype): a reply reached the rider.
    REPLY_DELIVERED = "REPLY_DELIVERED"
    # Human actions (written by the UI). Each needs an actor; some need a reason.
    P1_ACKNOWLEDGED = "P1_ACKNOWLEDGED"
    PRIORITY_CHANGED = "PRIORITY_CHANGED"
    REFUND_DECIDED = "REFUND_DECIDED"
    NOTE_ADDED = "NOTE_ADDED"
    TICKET_CLAIMED = "TICKET_CLAIMED"
    TICKET_RELEASED = "TICKET_RELEASED"
    TICKET_RESOLVED = "TICKET_RESOLVED"
    TICKET_REOPENED = "TICKET_REOPENED"  # a resolved ticket raised to P1 goes back to the queue
    # Alert lifecycle (system, persisted so restarts don't reset timers).
    P1_ALERT_RAISED = "P1_ALERT_RAISED"
    P1_REALERTED = "P1_REALERTED"
    P1_ESCALATED = "P1_ESCALATED"


# Reason codes for a human lowering priority (triage-policy §8: false escalation tracking).
DOWNGRADE_REASONS = frozenset({"no_safety_issue", "duplicate", "misread", "resolved_elsewhere", "other"})
# Resolving a P1 records whether the safety call was right (human-confirmed outcome, ui-plan §3.3).
SAFETY_OUTCOMES = frozenset({"safety_confirmed", "false_escalation"})
REFUND_DECISIONS = frozenset({"approve", "deny", "partial", "refer_finance", "need_info"})
PRIORITY_RANK = {"P1": 0, "UNASSESSED": 1, "P2": 2, "P3": 3}


class AuditError(ValueError):
    pass


class AuditLog:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()  # seq and prev_hash live in memory: one append at a time
        self._prev, self._seq = GENESIS, 0
        if path.exists():
            for rec in read_log(path):
                self._prev, self._seq = rec["hash"], rec["seq"]

    def append(self, kind: EventKind, payload: dict, ticket_id: str | None = None, actor: str = "system",
               at: datetime | None = None) -> dict:
        with self._lock:
            return self._append(kind, payload, ticket_id, actor, at)

    def _append(self, kind: EventKind, payload: dict, ticket_id: str | None, actor: str,
                at: datetime | None) -> dict:
        at = (at or datetime.now(timezone.utc)).astimezone(timezone.utc)
        body = {"seq": self._seq + 1, "at": at.isoformat(), "kind": kind.value,
                "ticket_id": ticket_id, "actor": actor, "payload": _plain(payload), "prev_hash": self._prev}
        rec = {**body, "hash": _digest(body)}
        new = not self.path.exists()
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n")
        if new:
            os.chmod(self.path, 0o600)  # contains rider PII
        self._prev, self._seq = rec["hash"], rec["seq"]
        return rec

    # --- human actions ------------------------------------------------------------------------

    def human_action(self, kind: EventKind, ticket_id: str, actor: str, at: datetime | None = None,
                     **payload) -> dict:
        """Validates the rules a human action must follow before it is recorded."""
        if not actor or actor == "system":
            raise AuditError("human actions need a named actor")
        if kind is EventKind.PRIORITY_CHANGED:
            old, new = payload.get("from"), payload.get("to")
            if old not in PRIORITY_RANK or new not in PRIORITY_RANK:
                raise AuditError("priority change needs valid 'from' and 'to'")
            if PRIORITY_RANK[new] > PRIORITY_RANK[old]:  # lowering
                if payload.get("reason_code") not in DOWNGRADE_REASONS:
                    raise AuditError(f"lowering priority needs reason_code in {sorted(DOWNGRADE_REASONS)}")
                payload["downgrade"] = True
                payload["false_escalation"] = old == "P1" and payload["reason_code"] in ("no_safety_issue", "misread")
        elif kind is EventKind.REFUND_DECIDED:
            if payload.get("decision") not in REFUND_DECISIONS:
                raise AuditError(f"refund decision must be one of {sorted(REFUND_DECISIONS)}")
            if not payload.get("reason"):
                raise AuditError("refund decision needs a reason")
        elif kind is EventKind.TICKET_RESOLVED:
            outcome = payload.get("safety_outcome")
            if outcome is not None and outcome not in SAFETY_OUTCOMES:
                raise AuditError(f"safety_outcome must be one of {sorted(SAFETY_OUTCOMES)}")
        elif kind not in (EventKind.P1_ACKNOWLEDGED, EventKind.NOTE_ADDED, EventKind.TICKET_CLAIMED,
                          EventKind.TICKET_RELEASED, EventKind.TICKET_REOPENED):
            raise AuditError(f"{kind} is not a human action")
        return self.append(kind, payload, ticket_id, actor, at)


def read_log(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def verify_chain(path: Path) -> tuple[bool, str]:
    prev, seq = GENESIS, 0
    for rec in read_log(path):
        body = {k: v for k, v in rec.items() if k != "hash"}
        if rec.get("prev_hash") != prev:
            return False, f"seq {rec.get('seq')}: broken link (record removed or reordered)"
        if rec.get("seq") != seq + 1:
            return False, f"seq {rec.get('seq')}: expected {seq + 1}"
        if _digest(body) != rec.get("hash"):
            return False, f"seq {rec.get('seq')}: content changed after writing"
        prev, seq = rec["hash"], rec["seq"]
    return True, f"{seq} records intact"


# --- assessment record ----------------------------------------------------------------------

def assessment_payload(o, refund=None) -> dict:
    """Everything needed to reconstruct one ticket's triage, automation and refund decisions.
    `o` is a TriageOutcome; `refund` a RefundAssessment or None."""
    from .extraction import render_ticket
    from .claude_client import fingerprint
    t, v = o.ticket, o.validated
    p = {
        "ticket": {"ticket_id": t.ticket_id, "channel": t.channel, "rider_id": t.rider_id,
                   "booking_ref": t.booking_ref, "created_at": t.created_at, "ingested_at": t.ingested_at,
                   "fingerprint": fingerprint(t)},
        "model_input": render_ticket(t),  # exactly what the model saw (contains PII)
        "extraction": o.extraction,
        "validation": None if v is None else {
            "complete": v.complete, "problems": v.problems, "intent": v.intent, "intent_quote": v.intent_quote,
            "facts": {k: f for k, f in v.facts.items() if f.present},  # absent facts omitted for brevity
            "manipulation_spans": v.manipulation_spans, "excluded_by_manipulation": v.excluded_by_manipulation,
            "booking_date_reference": v.booking_date_reference, "knowledge_topic": v.knowledge_topic},
        "safety_net": {"version": o.net.version, "hits": o.net.hits},
        "priority": {"own": o.own, "final": o.final, "incident_id": o.incident_id},
        "related": [{"candidate": c, "judgement": j} for c, j in o.links],
        "automation": o.automation,
        "refund": None,
    }
    if refund is not None:
        p["refund"] = {"trigger": refund.trigger, "claim_extraction": refund.claim_record,
                       "claims": refund.claims, "outcomes": refund.outcomes, "booking_entry": {
                           "status": refund.booking_entry.status, "trigger": refund.booking_entry.trigger}}
    return p


# --- reconstruction -------------------------------------------------------------------------

def explain(records: list[dict], ticket_id: str) -> str:
    """Plain-text reconstruction of one ticket's decisions from the audit log alone."""
    run = next((r for r in records if r["kind"] == EventKind.RUN_STARTED.value), None)
    assessed = [r for r in records if r["kind"] == EventKind.TICKET_ASSESSED.value and r["ticket_id"] == ticket_id]
    if not assessed:
        return f"{ticket_id}: not in this audit log"
    a = assessed[-1]["payload"]
    L: list[str] = []
    w = L.append
    w(f"=== {ticket_id}  (audit seq {assessed[-1]['seq']}, hash {assessed[-1]['hash'][:12]})")
    if run:
        rp = run["payload"]
        w(f"run: mode={rp['mode']} code={rp['code_revision']} model={rp['model']} prompts={rp['prompt_versions']}")
        w(f"     policies={rp['policy_versions']}")
    t = a["ticket"]
    w(f"ticket: channel={t['channel']} rider={t['rider_id']} booking={t['booking_ref']} "
      f"created_at={t['created_at']} ingested_at={t['ingested_at']}")
    w("\n-- what the model saw")
    w(a["model_input"])
    ex = a["extraction"]
    w(f"\n-- what the model said: status={ex['status']} model={ex['model']} prompt={ex['prompt_version']}"
      f"{' (replayed)' if ex.get('replayed') else ''}{' error=' + ex['error'] if ex.get('error') else ''}")
    v = a["validation"]
    if v:
        w(f"intent: {v['intent']}  quote: {v['intent_quote']!r}")
        for name, f in sorted(v["facts"].items()):
            status = "USED" if f["usable"] else f"NOT USED ({f['problem']})"
            w(f"  fact {name}: {status}  quote={f['quote']!r}  basis={f['basis']!r}")
        if v["manipulation_spans"]:
            w(f"  manipulation spans (data, not instructions): {v['manipulation_spans']}")
        if v["problems"]:
            w(f"  validation problems: {v['problems']}  complete={v['complete']}")
    net = a["safety_net"]
    w(f"\n-- safety net ({net['version']}): " + (", ".join(f"{h['category']}←{h['matched']!r} in {h['segment']}"
                                                            for h in net["hits"]) or "no hits"))
    pr = a["priority"]
    w(f"\n-- priority: {pr['final']['priority']} (own {pr['own']['priority']}, incident {pr['incident_id']})")
    for r in pr["final"]["reasons"]:
        w(f"  rule {r['rule']}: {r['detail']}" + (f"  evidence={r['evidence']!r}" if r["evidence"] else ""))
    for d in pr["own"]["disagreements"]:
        w(f"  disagreement logged: {d}")
    for link in a["related"]:
        c, j = link["candidate"], link["judgement"]
        w(f"  related {c['earlier']}→{c['later']} on {c['matched_on']}: {j['relationship']} by {j['judged_by']} "
          f"({j['basis']})")
    au = a["automation"]
    w(f"\n-- automation: {au['resolution']}  eligibility={au['eligibility']['eligible']} "
      f"({au['eligibility']['reason']})  data={au['data_status']}  {au['detail']}")
    if au.get("reply"):
        w(f"  reply {au['reply']['template_id']}@{au['reply']['version']}: {au['reply']['text']!r}")
    rf = a["refund"]
    if rf:
        w(f"\n-- refund ({rf['trigger']}; booking {rf['claims']['booking_ref']}; {rf['booking_entry']['status']}: "
          f"{rf['booking_entry']['trigger']})")
        if not rf["outcomes"]:
            w("  no money claim found")
        for o in rf["outcomes"]:
            claim = o["claim"]
            w(f"  claim {claim['claim_type'] if claim else '(none)'} {claim['quote']!r}" if claim else "  claim: (none)")
            w(f"    outcome {o['outcome']}" + (f" ₹{o['amount_inr']:.0f}" if o["amount_inr"] is not None else "")
              + f"  clause={o['clause']}  verification={o['verification']}  policy={o['policy_version']}")
            w(f"    reason: {o['reason']}")
            for fl in o["flags"]:
                w(f"    flag {fl['flag']} {fl['fields']}: {fl['detail']}")
            if o["other_failures"]:
                w(f"    other failures in records: {o['other_failures']}")
    human = [r for r in records if r["ticket_id"] == ticket_id and r["kind"] not in
             (EventKind.TICKET_ASSESSED.value, EventKind.RUN_STARTED.value)]
    if human:
        w("\n-- human actions")
        for r in human:
            w(f"  {r['at']} {r['actor']}: {r['kind']} {r['payload']}")
    return "\n".join(L)
