"""U0.3: durable writes, auditable recovery of an incomplete final record, one writer per log."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import textwrap

import pytest

from cityflo_triage.audit import (AuditLog, CorruptLogError, EventKind, IncompleteRecordError, LogLockedError,
                                  read_log, verify_chain)
from cityflo_triage.pipeline import Mode, run
from cityflo_triage.workspace import Workspace
from tests.test_workspace import write_dataset


def three_notes(path):
    with AuditLog(path) as log:
        for i in range(3):
            log.append(EventKind.NOTE_ADDED, {"text": f"note {i}"}, "TCK-1", actor="agent.a")
    return path.read_bytes()


# --- durable writes --------------------------------------------------------------------------

def test_every_append_is_forced_to_disk(tmp_path, monkeypatch):
    synced = []
    real = os.fsync
    monkeypatch.setattr(os, "fsync", lambda fd: (synced.append(fd), real(fd)))
    with AuditLog(tmp_path / "a.jsonl") as log:
        log.append(EventKind.NOTE_ADDED, {"text": "x"}, "TCK-1", actor="agent.a")
        first = len(synced)  # file + directory on creation
        log.append(EventKind.NOTE_ADDED, {"text": "y"}, "TCK-1", actor="agent.a")
    assert first >= 2 and len(synced) == first + 1


# --- incomplete final record -----------------------------------------------------------------

def test_torn_final_record_is_preserved_cut_and_audited(tmp_path):
    p = tmp_path / "a.jsonl"
    raw = three_notes(p)
    torn = raw[:-25]  # crash part-way through writing record 3
    p.write_bytes(torn)
    tail = torn[torn.rfind(b"\n") + 1:]
    with pytest.raises(IncompleteRecordError):  # never silently opened
        AuditLog(p)
    with AuditLog(p, recover=True) as log:
        rec = log.recovery
        assert rec["kind"] == "LOG_RECOVERED" and rec["payload"]["action"] == "torn_record_preserved"
        assert rec["payload"]["length"] == len(tail) and rec["payload"]["sha256"] == hashlib.sha256(tail).hexdigest()
        assert rec["payload"]["last_complete_seq"] == 2
        kept = tmp_path / rec["payload"]["recovery_file"]
        assert kept.read_bytes() == tail and oct(kept.stat().st_mode & 0o777) == "0o600"
        log.append(EventKind.NOTE_ADDED, {"text": "after recovery"}, "TCK-1", actor="agent.a")
    records = read_log(p)
    assert [r["kind"] for r in records] == ["NOTE_ADDED", "NOTE_ADDED", "LOG_RECOVERED", "NOTE_ADDED"]
    assert verify_chain(p) == (True, "4 records intact")


def test_complete_record_missing_only_its_newline_is_kept(tmp_path):
    p = tmp_path / "a.jsonl"
    p.write_bytes(three_notes(p)[:-1])
    with AuditLog(p, recover=True) as log:
        assert log.recovery["payload"]["action"] == "newline_restored"
        assert log.recovery["payload"]["recovered_seq"] == 3
    assert [r["payload"].get("text") for r in read_log(p)][:3] == ["note 0", "note 1", "note 2"]
    assert verify_chain(p) == (True, "4 records intact")
    assert not list(tmp_path.glob("*.partial"))


def test_corrupt_middle_record_is_never_auto_repaired(tmp_path):
    p = tmp_path / "a.jsonl"
    lines = three_notes(p).split(b"\n")
    lines[1] = lines[1][:30]  # damaged, but followed by a newline: not a crash artefact
    damaged = b"\n".join(lines)
    p.write_bytes(damaged)
    with pytest.raises(CorruptLogError):
        AuditLog(p, recover=True)
    assert p.read_bytes() == damaged  # untouched
    ok, msg = verify_chain(p)
    assert not ok and "line 2" in msg


def test_verify_reports_a_torn_file_instead_of_crashing(tmp_path):
    p = tmp_path / "a.jsonl"
    p.write_bytes(three_notes(p)[:-25])
    ok, msg = verify_chain(p)
    assert not ok and "incomplete final record" in msg


def test_workspace_recovers_its_actions_log_on_start(tmp_path):
    data, actions = tmp_path / "data", tmp_path / "actions.jsonl"
    write_dataset(data, {"TCK-S-1": "The AC was weak."})
    r = run(Mode.OFFLINE, data_dir=data, runs_dir=tmp_path / "runs")
    with Workspace(r, actions) as w:
        w.add_note("TCK-S-1", "agent.a", "first")
        w.add_note("TCK-S-1", "agent.a", "second")
    actions.write_bytes(actions.read_bytes()[:-10])
    with Workspace(r, actions) as w:
        assert w.recovery["payload"]["action"] == "torn_record_preserved"
        assert [n.payload["text"] for n in w.state("TCK-S-1").notes] == ["first"]
        assert w.integrity()["actions"][0]


# --- one writer per log ----------------------------------------------------------------------

def test_second_writer_in_the_same_process_is_refused(tmp_path):
    p = tmp_path / "a.jsonl"
    first = AuditLog(p)
    with pytest.raises(LogLockedError, match="already open for writing"):
        AuditLog(p)
    first.close()
    with AuditLog(p) as again:  # released on close
        again.append(EventKind.NOTE_ADDED, {"text": "x"}, "TCK-1", actor="agent.a")


def test_second_workspace_on_the_same_actions_log_is_refused(tmp_path):
    data, actions = tmp_path / "data", tmp_path / "actions.jsonl"
    write_dataset(data, {"TCK-S-1": "The AC was weak."})
    r = run(Mode.OFFLINE, data_dir=data, runs_dir=tmp_path / "runs")
    with Workspace(r, actions):
        with pytest.raises(LogLockedError):
            Workspace(r, actions)


def test_second_writer_in_another_process_is_refused(tmp_path):
    p = tmp_path / "a.jsonl"
    probe = textwrap.dedent(f"""
        import sys
        from pathlib import Path
        from cityflo_triage.audit import AuditLog, LogLockedError
        try:
            AuditLog(Path({str(p)!r}))
        except LogLockedError as e:
            print("refused:", e); sys.exit(3)
        sys.exit(0)
    """)
    with AuditLog(p):
        res = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, timeout=30,
                             cwd=os.getcwd(), env={**os.environ, "PYTHONPATH": os.getcwd()})
        assert res.returncode == 3, res.stderr
        assert f"pid {os.getpid()}" in res.stdout
    res = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, timeout=30,
                         cwd=os.getcwd(), env={**os.environ, "PYTHONPATH": os.getcwd()})
    assert res.returncode == 0, res.stdout + res.stderr  # free once the first writer closes


def test_closed_log_refuses_writes(tmp_path):
    log = AuditLog(tmp_path / "a.jsonl")
    log.close()
    with pytest.raises(Exception, match="closed"):
        log.append(EventKind.NOTE_ADDED, {"text": "x"}, "TCK-1", actor="agent.a")


def test_records_are_still_plain_jsonl(tmp_path):
    p = tmp_path / "a.jsonl"
    three_notes(p)
    assert all(json.loads(line)["kind"] == "NOTE_ADDED" for line in p.read_text().splitlines())
