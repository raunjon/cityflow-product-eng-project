#!/usr/bin/env python3
"""Verify decisions.jsonl against the raw Claude Code session log.

For each ledger line, checks that:
  * `quote` appears verbatim in the user message numbered by `anchor` ("turn N"), and
  * that message's uuid starts with `message_uuid_prefix` (when given).

"Turn N" = the N-th human-authored message in the session log, including messages sent mid-turn (logged as queued commands). Tool results, system
reminders and other non-human entries are not counted.

Usage: python3 scripts/check_decisions.py <session.jsonl> [decisions.jsonl]

An entry with a `session` field (a session id) is checked against `<session>.jsonl` in the same
directory as the given log: a conversation rewound or resumed in the app continues in a new log
file. Entries without it are checked against the given log.
Exits non-zero on any mismatch. Stdlib only.
"""
import json
import sys
from pathlib import Path


def human_messages(log_path: Path):
    msgs = []
    for line in log_path.read_text(encoding="utf-8").splitlines():
        try:
            o = json.loads(line)
        except json.JSONDecodeError:
            continue
        if o.get("isSidechain"):
            continue
        # Messages the user sends mid-turn are logged as queued-command attachments.
        att = o.get("attachment")
        if o.get("type") == "attachment" and isinstance(att, dict) and att.get("type") == "queued_command" \
                and isinstance(att.get("prompt"), str):
            msgs.append((o.get("uuid", ""), att["prompt"]))
            continue
        if o.get("type") != "user" or o.get("isMeta") or o.get("isCompactSummary"):  # summaries are not user turns
            continue
        c = o.get("message", {}).get("content")
        if isinstance(c, list):
            if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in c):
                continue
            texts = [b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text"]
            if not texts:
                continue
            c = "\n".join(texts)
        if not isinstance(c, str):
            continue
        head = c[:40]
        if c.startswith("<") and any(k in head for k in ("system-reminder", "command-", "local-command")) \
                and "\n" not in c.strip():
            continue
        msgs.append((o.get("uuid", ""), c))
    return msgs


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    log = Path(sys.argv[1])
    ledger = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(__file__).resolve().parent.parent / "decisions.jsonl"
    logs = {log.stem: human_messages(log)}
    bad = 0
    for i, line in enumerate(ledger.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        e = json.loads(line)
        session = e.get("session", log.stem)
        if session not in logs:
            other = log.parent / f"{session}.jsonl"
            logs[session] = human_messages(other) if other.exists() else []
        msgs = logs[session]
        try:
            n = int(e["anchor"].split()[-1])
            uuid, text = msgs[n - 1]
        except (KeyError, ValueError, IndexError):
            print(f"FAIL line {i}: bad anchor {e.get('anchor')!r}")
            bad += 1
            continue
        ok_quote = e["quote"] in text
        prefix = e.get("message_uuid_prefix")
        ok_uuid = (not prefix) or uuid.startswith(prefix)
        status = "PASS" if ok_quote and ok_uuid else "FAIL"
        if status == "FAIL":
            bad += 1
        print(f"{status} line {i:>2} {e['anchor']:<8} quote={'ok' if ok_quote else 'NOT FOUND'} "
              f"uuid={'ok' if ok_uuid else 'MISMATCH'}  {e['decision'][:70]}")
    print(f"\n{sum(map(len, logs.values()))} human messages in {len(logs)} log(s); {bad} failure(s)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
