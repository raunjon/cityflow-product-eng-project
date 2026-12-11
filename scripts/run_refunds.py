#!/usr/bin/env python3
"""Refund reconciliation over the supplied data. Triage is replayed from runs/ (no calls).

  .venv/bin/python scripts/run_refunds.py --live     extract claims with Claude, record to runs/claims.jsonl
  .venv/bin/python scripts/run_refunds.py --replay   reuse recorded claim extractions
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cityflo_triage.claude_client import ReplayExtractor, ReplayJudge, load_dotenv  # noqa: E402
from cityflo_triage.ingest import load_dataset  # noqa: E402
from cityflo_triage.refunds import reconcile_all  # noqa: E402
from cityflo_triage import recordings  # noqa: E402
from cityflo_triage.refunds.claims import (ClaudeClaimExtractor, RecordingClaimExtractor,  # noqa: E402
                                           ReplayClaimExtractor)
from cityflo_triage.triage import triage_all  # noqa: E402

REC = recordings.paths(ROOT / "runs")  # by prompt version; baseline files are frozen
CLAIMS = REC["claims"]


def main() -> int:
    ap = argparse.ArgumentParser()
    m = ap.add_mutually_exclusive_group(required=True)
    m.add_argument("--live", action="store_true")
    m.add_argument("--replay", action="store_true")
    args = ap.parse_args()
    load_dotenv(ROOT / ".env")
    if args.live and not os.environ.get("ANTHROPIC_API_KEY"):
        print("ANTHROPIC_API_KEY is not set (shell or .env); refusing --live.", file=sys.stderr)
        return 2
    data = load_dataset(ROOT / "bundle" / "data")
    triage = triage_all(data.tickets, ReplayExtractor(REC["extractions"]), judge=ReplayJudge(REC["judgements"]))
    items = [(o.ticket, o.validated.intent if o.validated else None,
              bool(o.validated and o.validated.has("billing_dispute"))) for o in triage]
    if args.live:
        recordings.prepare_live(REC, only=("claims",))
        extractor = RecordingClaimExtractor(ClaudeClaimExtractor(), CLAIMS)
    else:
        extractor = ReplayClaimExtractor(CLAIMS)
    res = reconcile_all(items, data.trips, extractor)
    for tid in sorted(res):
        a = res[tid]
        print(f"{tid}  [{a.trigger}; booking {a.claims.booking_ref or '-'}; {a.booking_entry.status}]")
        if not a.outcomes:
            print("    (no refund claim: nothing to reconcile)")
        for o in a.outcomes:
            ct = o.claim.claim_type.value if o.claim else "(no claim)"
            amt = f" ₹{o.amount_inr:.0f}" if o.amount_inr is not None else ""
            print(f"    {ct:20} {o.outcome.value}{amt}  — {o.reason}"
                  + (f"  | other: {', '.join(o.other_failures)}" if o.other_failures else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
