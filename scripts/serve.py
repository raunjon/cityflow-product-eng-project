#!/usr/bin/env python3
"""Serve the agent UI: one process, any number of agents in their own browsers.

    .venv/bin/python scripts/serve.py                 # replay recorded assessments (no API key needed)
    .venv/bin/python scripts/serve.py --mode offline  # no model at all: everything fails safe

Needs the dataset in bundle/data (scripts/fetch_bundle.sh). Human actions persist in
runs/workspace/actions.jsonl; a second server on the same log is refused (one writer per log).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import uvicorn  # noqa: E402

from cityflo_triage.pipeline import ROOT, Mode, run  # noqa: E402
from cityflo_triage.web import create_app  # noqa: E402
from cityflo_triage.workspace import DEFAULT_ACTIONS, Workspace  # noqa: E402


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--mode", choices=[m.value for m in Mode],
                   default=Mode.REPLAY.value, help="live calls the model and needs ANTHROPIC_API_KEY")
    p.add_argument("--data", type=Path, default=ROOT / "bundle" / "data")
    p.add_argument("--actions", type=Path, default=DEFAULT_ACTIONS)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    a = p.parse_args()
    with Workspace(run(Mode(a.mode), data_dir=a.data), a.actions) as ws:
        if ws.recovery:
            print(f"actions log recovered on start: {ws.recovery['payload']['action']}", file=sys.stderr)
        uvicorn.run(create_app(ws), host=a.host, port=a.port, workers=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
