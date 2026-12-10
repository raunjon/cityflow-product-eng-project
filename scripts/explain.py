#!/usr/bin/env python3
"""Reconstruct a ticket's decisions from an audit log.

  .venv/bin/python scripts/explain.py TCK-0021            latest run's log
  .venv/bin/python scripts/explain.py TCK-0021 --log runs/audit/<run>.jsonl
  .venv/bin/python scripts/explain.py --verify [--log ...] check the hash chain
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cityflo_triage.audit import explain, read_log, verify_chain  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("ticket_id", nargs="?")
    ap.add_argument("--log", type=Path)
    ap.add_argument("--verify", action="store_true")
    a = ap.parse_args()
    log = a.log or max((ROOT / "runs" / "audit").glob("*.jsonl"), default=None, key=lambda p: p.stat().st_mtime)
    if log is None:
        print("no audit logs in runs/audit", file=sys.stderr)
        return 2
    ok, msg = verify_chain(log)
    print(f"{log.name}: chain {'OK' if ok else 'BROKEN'} — {msg}", file=sys.stderr)
    if a.verify:
        return 0 if ok else 1
    if not a.ticket_id:
        ap.error("ticket_id required unless --verify")
    try:
        records = read_log(log)
    except ValueError as e:  # incomplete final record or corrupt line (audit.AuditError)
        print(f"cannot read {log.name}: {e}", file=sys.stderr)
        return 1
    print(explain(records, a.ticket_id))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
