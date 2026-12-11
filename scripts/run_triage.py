#!/usr/bin/env python3
"""Run triage over the supplied tickets and print the queue.

  .venv/bin/python scripts/run_triage.py --live      call Claude, record extractions to runs/extractions.jsonl
  .venv/bin/python scripts/run_triage.py --replay    reuse recorded extractions and judgements (no API calls)
  .venv/bin/python scripts/run_triage.py --replay --judge-live   replay extractions, re-judge related pairs live
  .venv/bin/python scripts/run_triage.py             no model: every ticket fails safe

Does not read eval/labels: evaluation is a separate step.
"""
from __future__ import annotations

import argparse
import os
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cityflo_triage.claude_client import (ClaudeExtractor, ClaudeRelationshipJudge, RecordingExtractor,  # noqa: E402
                                          RecordingJudge, ReplayExtractor, ReplayJudge, load_dotenv)
from cityflo_triage.extraction import PROMPT_VERSION, UnavailableExtractor  # noqa: E402
from cityflo_triage import recordings  # noqa: E402
from cityflo_triage.ingest import load_dataset  # noqa: E402
from cityflo_triage.related import UncertainJudge  # noqa: E402
from cityflo_triage.triage import triage_all  # noqa: E402

REC = recordings.paths(ROOT / "runs")  # by prompt version; baseline files are frozen
RECORD, JUDGEMENTS = REC["extractions"], REC["judgements"]


def main() -> int:
    ap = argparse.ArgumentParser()
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--live", action="store_true")
    mode.add_argument("--replay", action="store_true")
    ap.add_argument("--extract-version", default=None,
                    help="with --replay: which recorded prompt version to read, e.g. extract/v1 (the baseline)")
    ap.add_argument("--judge-live", action="store_true",
                    help="with --replay: re-judge related-ticket pairs live and record them (extractions replayed)")
    args = ap.parse_args()

    load_dotenv(ROOT / ".env")
    data = load_dataset(ROOT / "bundle" / "data")
    judge = UncertainJudge()
    if (args.live or args.judge_live) and not os.environ.get("ANTHROPIC_API_KEY"):
        print("ANTHROPIC_API_KEY is not set (shell or .env); refusing live calls.", file=sys.stderr)
        return 2
    if args.judge_live and not args.replay:
        print("--judge-live needs --replay", file=sys.stderr)
        return 2
    if args.live:
        recordings.prepare_live(REC, only=("extractions", "judgements"))
        extractor = RecordingExtractor(ClaudeExtractor(), RECORD)
        judge = RecordingJudge(ClaudeRelationshipJudge(), JUDGEMENTS)
    elif args.replay:
        version = args.extract_version or PROMPT_VERSION
        rec = recordings.paths(ROOT / "runs", extract=version)
        extractor = ReplayExtractor(rec["extractions"], version)
        if args.judge_live:
            recordings.prepare_live(rec, only=("judgements",))  # refuses the frozen baseline file
            judge = RecordingJudge(ClaudeRelationshipJudge(), rec["judgements"])
        else:
            judge = ReplayJudge(rec["judgements"])
    else:
        extractor = UnavailableExtractor()

    outcomes = triage_all(data.tickets, extractor, judge=judge)
    print(f"{'ticket':10} {'priority':11} {'auto':16} {'rule(s)'}")
    for o in outcomes:
        rules = ",".join(sorted({r.rule for r in o.final.reasons}))
        print(f"{o.ticket.ticket_id:10} {o.final.priority.value:11} {o.automation.resolution.value:16} {rules}"
              + (f"  [error: {o.extraction.error}]" if o.extraction.error else ""))
    print()
    print("priority:", dict(Counter(o.final.priority.value for o in outcomes)))
    print("extraction:", dict(Counter(o.extraction.status.value for o in outcomes)))
    print("automation:", dict(Counter(o.automation.resolution.value for o in outcomes)))
    print("net/model disagreements:", sum(1 for o in outcomes if o.own.disagreements))
    print("relationship links:", sorted({(c.earlier, c.later, j.relationship.value) for o in outcomes for c, j in o.links}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
