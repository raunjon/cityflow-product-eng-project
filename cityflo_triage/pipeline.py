"""One entry point for a full run: ingest → triage → automation → refunds → audit log.

Used by the scripts and the UI so they can't drift apart.
"""
from __future__ import annotations

import os
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path

from . import recordings
from .audit import AuditLog, EventKind, assessment_payload, git_revision, sha256_file
from .claude_client import (MODEL, ClaudeExtractor, ClaudeRelationshipJudge, RecordingExtractor, RecordingJudge,
                            ReplayExtractor, ReplayJudge, load_dotenv)
from .extraction import PROMPT_VERSION, UnavailableExtractor
from .ingest import Dataset, load_dataset
from .refunds import RefundAssessment, reconcile_all
from .refunds.claims import (CLAIM_PROMPT_VERSION, ClaudeClaimExtractor, RecordingClaimExtractor,
                             ReplayClaimExtractor, UnavailableClaimExtractor)
from .refunds.reconcile import RefundPolicy
from .related import UncertainJudge
from .safety_net import SafetyNet
from .triage import TriageOutcome, triage_all

ROOT = Path(__file__).resolve().parent.parent
RUNS = ROOT / "runs"
TRIAGE_POLICY_VERSION = "triage-policy/v0.1"


class Mode(StrEnum):
    LIVE = "live"  # call Claude, record everything
    REPLAY = "replay"  # reuse recordings; no API calls
    OFFLINE = "offline"  # no model: everything fails safe


@dataclass
class RunResult:
    run_id: str
    mode: Mode
    dataset: Dataset
    triage: list[TriageOutcome]
    refunds: dict[str, RefundAssessment]
    audit_path: Path


def run(mode: Mode = Mode.REPLAY, data_dir: Path = ROOT / "bundle" / "data", runs_dir: Path = RUNS,
        extract_version: str = PROMPT_VERSION, claims_version: str = CLAIM_PROMPT_VERSION) -> RunResult:
    """`extract_version` and `claims_version` pick which recordings a replay reads (the frozen baseline is
    "extract/v1" and "claims/v1"). Live runs always use the current prompts."""
    if mode is Mode.LIVE and (extract_version, claims_version) != (PROMPT_VERSION, CLAIM_PROMPT_VERSION):
        raise ValueError(f"live runs use the current prompts {PROMPT_VERSION} and {CLAIM_PROMPT_VERSION}, "
                         f"not {extract_version} and {claims_version}")  # invalid whatever the credentials
    load_dotenv(ROOT / ".env")
    if mode is Mode.LIVE and not os.environ.get("ANTHROPIC_API_KEY"):
        raise RuntimeError("ANTHROPIC_API_KEY is not set (shell or .env)")
    rec = recordings.paths(runs_dir, extract=extract_version, claims=claims_version)
    if mode is Mode.LIVE:
        recordings.prepare_live(rec)
        extractor = RecordingExtractor(ClaudeExtractor(), rec["extractions"])
        judge = RecordingJudge(ClaudeRelationshipJudge(), rec["judgements"])
        claims = RecordingClaimExtractor(ClaudeClaimExtractor(), rec["claims"])
    elif mode is Mode.REPLAY:
        extractor, judge = ReplayExtractor(rec["extractions"], extract_version), ReplayJudge(rec["judgements"])
        claims = ReplayClaimExtractor(rec["claims"], claims_version)
    else:
        extractor, judge, claims = UnavailableExtractor(), UncertainJudge(), UnavailableClaimExtractor()

    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6]
    audit = AuditLog(runs_dir / "audit" / f"{run_id}.jsonl")
    net, policy = SafetyNet(), RefundPolicy.load()
    data = load_dataset(data_dir)
    audit.append(EventKind.RUN_STARTED, {
        "mode": mode.value, "code_revision": git_revision(ROOT), "model": MODEL,
        "prompt_versions": {"extract": extract_version, "claims": claims_version},
        "policy_versions": {"triage": TRIAGE_POLICY_VERSION, "refund": policy.version, "safety_net": net.version},
        "inputs": {name: sha256_file(data_dir / name) for name in ("tickets.jsonl", "trips.csv")},
        "ingest_issues": data.issues, "ticket_count": len(data.tickets), "trip_count": len(data.trips),
    })
    triage = triage_all(data.tickets, extractor, judge=judge, net=net)
    refunds = reconcile_all([(o.ticket, o.validated.intent if o.validated else None,
                              bool(o.validated and o.validated.has("billing_dispute"))) for o in triage],
                            data.trips, claims, policy)
    for o in sorted(triage, key=lambda x: (x.ticket.ingested_at, x.ticket.ticket_id)):
        audit.append(EventKind.TICKET_ASSESSED, assessment_payload(o, refunds.get(o.ticket.ticket_id)),
                     ticket_id=o.ticket.ticket_id)
    audit.close()  # release the run log's writer lock (also released if the run raises: AuditLog.__del__)
    return RunResult(run_id, mode, data, triage, refunds, audit.path)
