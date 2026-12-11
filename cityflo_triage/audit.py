"""Audit trail (brief §3): for every consequential output, what the model saw, what it said,
which rule decided, and what a human later did.

Append-only JSONL, one file per run, hash-chained: tamper-evident, not tamper-proof. An edit or
deletion is detectable (`verify_chain`); a full rewrite with recomputed hashes is not. Records
include the exact model input, so they contain rider PII: the runs/ directory is git-ignored and
must be stored like the ticket system itself.

Reliability (docs/ui-plan.md U0.3):
- every append is flushed and fsync'ed before it returns;
- one writer per log: opening a log takes an exclusive lock on `<log>.lock`, so a second process
  or a second AuditLog/Workspace on the same file is refused, not coordinated;
- an incomplete final record (a crash mid-write) is never silently dropped. Opening with
  `recover=True` keeps a complete record that only lost its newline, or moves the torn bytes to a
  recovery file next to the log, cuts the log back to the last complete record and appends a
  LOG_RECOVERED event describing what happened. Without `recover`, opening refuses. Corruption
  anywhere else is not auto-repaired: the log refuses to open.
- the `.partial` recovery file is written and synced before the log is cut, so it is the durable
  marker of a recovery: on every open, a recovery file no LOG_RECOVERED event refers to (a crash
  interrupted the recovery) is recorded then. Without `recover`, opening refuses.
- a write whose outcome is uncertain (any error once writing starts, e.g. a failed fsync) makes
  the writer unusable: later appends raise until the log is reopened, which reloads the true
  state from disk instead of reusing stale counters.
- close() waits for an in-flight append before releasing the writer lock.
"""
from __future__ import annotations

import dataclasses
import fcntl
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
    LOG_RECOVERED = "LOG_RECOVERED"  # an incomplete final record was handled when the log was opened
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


class LogLockedError(AuditError):
    """Another process or object already has this log open for writing."""


class CorruptLogError(AuditError):
    """A complete line that isn't a valid record: never auto-repaired."""


class IncompleteRecordError(AuditError):
    """The log ends in a partial record (a write was interrupted)."""

    def __init__(self, path: Path, offset: int, length: int, detail: str = ""):
        super().__init__(f"{path.name}: " + (detail or f"incomplete final record at byte {offset} ({length} bytes)")
                         + "; open with recover=True to recover it auditably")
        self.offset, self.length = offset, length


def _split(raw: bytes) -> tuple[bytes, bytes]:
    """(complete lines, trailing bytes after the last newline)."""
    cut = raw.rfind(b"\n") + 1
    return raw[:cut], raw[cut:]


def _parse(path: Path, complete: bytes) -> list[dict]:
    out = []
    for n, line in enumerate(complete.split(b"\n"), 1):
        if not line.strip():
            continue
        try:
            out.append(json.loads(line.decode("utf-8")))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            raise CorruptLogError(f"{path.name} line {n}: not a valid record ({e.__class__.__name__})") from e
    return out


def _fsync_dir(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _acquire(path: Path):
    lock_path = path.with_name(path.name + ".lock")
    fh = open(lock_path, "a+", encoding="utf-8")
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fh.seek(0)
        holder = fh.read().strip() or "unknown"
        fh.close()
        raise LogLockedError(f"{path.name} is already open for writing (holder pid {holder}); "
                             "one writer per log") from None
    os.chmod(lock_path, 0o600)
    fh.seek(0)
    fh.truncate()
    fh.write(str(os.getpid()))
    fh.flush()
    return fh


class AuditLog:
    def __init__(self, path: Path, recover: bool = False):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()  # seq and prev_hash live in memory: one append at a time
        self._prev, self._seq = GENESIS, 0
        self.recovery: dict | None = None  # the LOG_RECOVERED record, if opening recovered the log
        self._broken: str | None = None  # set when a write's outcome is uncertain
        self._referenced: set[str] = set()  # recovery files already recorded in the log
        self._lockfh = _acquire(path)
        try:
            if path.exists():
                self._load(recover)
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        lock = getattr(self, "_lock", None)
        if lock is None:
            return
        with lock:  # never release the writer lock under an in-flight append
            fh, self._lockfh = getattr(self, "_lockfh", None), None
            if fh is not None:
                fh.close()  # releases the flock

    def __enter__(self) -> "AuditLog":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def __del__(self) -> None:
        self.close()

    def _load(self, recover: bool) -> None:
        complete, tail = _split(self.path.read_bytes())
        for rec in _parse(self.path, complete):
            self._prev, self._seq = rec["hash"], rec["seq"]
            if rec.get("kind") == EventKind.LOG_RECOVERED.value and rec["payload"].get("recovery_file"):
                self._referenced.add(rec["payload"]["recovery_file"])
        if tail:
            if not recover:
                raise IncompleteRecordError(self.path, len(complete), len(tail))
            self._recover(complete, tail)
        orphans = sorted(f for f in self.path.parent.glob(f"{self.path.name}.recovered-*.partial")
                         if f.name not in self._referenced)
        if orphans and not recover:
            raise IncompleteRecordError(self.path, len(complete), 0,
                                        f"recovery file {orphans[0].name} is not recorded in the log")
        for f in orphans:  # a crash interrupted an earlier recovery after the cut
            data = f.read_bytes()
            self.recovery = self._append(EventKind.LOG_RECOVERED, {
                "action": "recovery_completed_after_interruption", "recovery_file": f.name,
                "length": len(data), "sha256": hashlib.sha256(data).hexdigest()}, None, "system", None)
            self._referenced.add(f.name)

    def _recover(self, complete: bytes, tail: bytes) -> None:
        offset, digest = len(complete), hashlib.sha256(tail).hexdigest()
        rec = None
        try:
            rec = json.loads(tail.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            pass
        whole = (isinstance(rec, dict) and rec.get("prev_hash") == self._prev and rec.get("seq") == self._seq + 1
                 and rec.get("hash") == _digest({k: v for k, v in rec.items() if k != "hash"}))
        if whole:  # the record was fully written; only its newline is missing
            with self.path.open("ab") as fh:
                fh.write(b"\n")
                fh.flush()
                os.fsync(fh.fileno())
            self._prev, self._seq = rec["hash"], rec["seq"]
            payload = {"action": "newline_restored", "recovered_seq": rec["seq"], "offset": offset,
                       "length": len(tail), "sha256": digest}
        else:  # torn: keep the bytes beside the log, then cut back to the last complete record
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            keep = self.path.with_name(f"{self.path.name}.recovered-{stamp}-{digest[:12]}.partial")
            with open(keep, "wb") as fh:
                fh.write(tail)
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(keep, 0o600)
            os.truncate(self.path, offset)
            with self.path.open("ab") as fh:
                os.fsync(fh.fileno())
            _fsync_dir(self.path.parent)
            payload = {"action": "torn_record_preserved", "offset": offset, "length": len(tail), "sha256": digest,
                       "recovery_file": keep.name, "last_complete_seq": self._seq}
        self.recovery = self._append(EventKind.LOG_RECOVERED, payload, None, "system", None)
        if payload.get("recovery_file"):
            self._referenced.add(payload["recovery_file"])

    def append(self, kind: EventKind, payload: dict, ticket_id: str | None = None, actor: str = "system",
               at: datetime | None = None) -> dict:
        with self._lock:
            return self._append(kind, payload, ticket_id, actor, at)

    def _append(self, kind: EventKind, payload: dict, ticket_id: str | None, actor: str,
                at: datetime | None) -> dict:
        if self._lockfh is None:
            raise AuditError(f"{self.path.name} is closed")
        if self._broken:
            raise AuditError(f"{self.path.name}: {self._broken}; reopen the log before writing again")
        at = (at or datetime.now(timezone.utc)).astimezone(timezone.utc)
        body = {"seq": self._seq + 1, "at": at.isoformat(), "kind": kind.value,
                "ticket_id": ticket_id, "actor": actor, "payload": _plain(payload), "prev_hash": self._prev}
        rec = {**body, "hash": _digest(body)}
        line = json.dumps(rec, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n"  # may raise: nothing written
        new = not self.path.exists()
        try:
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(line)
                fh.flush()
                os.fsync(fh.fileno())  # durable before the caller is told it happened
            if new:
                os.chmod(self.path, 0o600)  # contains rider PII
                _fsync_dir(self.path.parent)
        except BaseException as e:
            # The record may or may not be on disk: never write again on these in-memory counters.
            self._broken = f"outcome of record seq {rec['seq']} is uncertain ({e.__class__.__name__}: {e})"
            raise AuditError(f"{self.path.name}: {self._broken}; reopen the log before writing again") from e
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
    """All records. Raises IncompleteRecordError for a torn final record, CorruptLogError otherwise."""
    complete, tail = _split(path.read_bytes())
    records = _parse(path, complete)
    if tail:
        raise IncompleteRecordError(path, len(complete), len(tail))
    return records


def verify_chain(path: Path) -> tuple[bool, str]:
    prev, seq = GENESIS, 0
    try:
        records = read_log(path)
    except AuditError as e:  # incomplete final record or corrupt line: report, don't crash
        return False, str(e)
    for rec in records:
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
            "journey_date_reference": v.journey_date_reference,
            "booking_date_reference": v.booking_date_reference,  # same value; name kept for older readers
            "knowledge_topic": v.knowledge_topic},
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
