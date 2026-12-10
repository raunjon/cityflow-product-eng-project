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


# --- review fixes (PR #3) ---------------------------------------------------------------------

def test_failed_fsync_makes_the_writer_unusable_until_reopened(tmp_path, monkeypatch):
    from cityflo_triage.audit import AuditError
    p = tmp_path / "a.jsonl"
    log = AuditLog(p)
    log.append(EventKind.NOTE_ADDED, {"i": 0}, "TCK-1", actor="agent.a")
    real, fail = os.fsync, [True]

    def flaky(fd):
        if fail:
            fail.pop()
            raise OSError("disk error")
        return real(fd)
    monkeypatch.setattr(os, "fsync", flaky)
    with pytest.raises(AuditError, match="uncertain"):
        log.append(EventKind.NOTE_ADDED, {"i": 1}, "TCK-1", actor="agent.a")
    with pytest.raises(AuditError, match="reopen"):  # no retry on stale counters
        log.append(EventKind.NOTE_ADDED, {"i": 2}, "TCK-1", actor="agent.a")
    log.close()
    with AuditLog(p, recover=True) as again:  # reopening reloads the true state from disk
        again.append(EventKind.NOTE_ADDED, {"i": 2}, "TCK-1", actor="agent.a")
    assert [r["seq"] for r in read_log(p)] == [1, 2, 3] and verify_chain(p)[0]


def test_recovery_interrupted_before_its_record_is_completed_on_next_open(tmp_path, monkeypatch):
    p = tmp_path / "a.jsonl"
    torn = three_notes(p)[:-25]
    p.write_bytes(torn)
    tail = torn[torn.rfind(b"\n") + 1:]
    real_append = AuditLog._append

    def crash(self, kind, *a, **kw):
        if kind is EventKind.LOG_RECOVERED:
            raise KeyboardInterrupt("crash after the cut, before LOG_RECOVERED")
        return real_append(self, kind, *a, **kw)
    monkeypatch.setattr(AuditLog, "_append", crash)
    with pytest.raises(KeyboardInterrupt):
        AuditLog(p, recover=True)
    monkeypatch.setattr(AuditLog, "_append", real_append)
    assert verify_chain(p) == (True, "2 records intact")  # looks intact: the gap Codex found
    with pytest.raises(IncompleteRecordError):  # an unrecorded recovery file blocks a plain open
        AuditLog(p)
    with AuditLog(p, recover=True) as log:
        rec = log.recovery
        assert rec["payload"]["action"] == "recovery_completed_after_interruption"
        assert rec["payload"]["sha256"] == hashlib.sha256(tail).hexdigest()
        assert (tmp_path / rec["payload"]["recovery_file"]).read_bytes() == tail
    with AuditLog(p, recover=True) as log:  # recorded once, not on every open
        assert log.recovery is None
    assert verify_chain(p) == (True, "3 records intact")


def test_close_waits_for_an_in_flight_append(tmp_path, monkeypatch):
    import threading
    import time
    p = tmp_path / "a.jsonl"
    log = AuditLog(p)
    log.append(EventKind.NOTE_ADDED, {"i": 0}, "TCK-1", actor="agent.a")
    entered, release, real = threading.Event(), threading.Event(), os.fsync

    def slow(fd):
        if threading.current_thread().name == "writer":
            entered.set()
            release.wait(5)
        return real(fd)
    monkeypatch.setattr(os, "fsync", slow)
    writer = threading.Thread(name="writer",
                              target=lambda: log.append(EventKind.NOTE_ADDED, {"i": 1}, "TCK-1", actor="agent.a"))
    writer.start()
    assert entered.wait(5)
    closer = threading.Thread(target=log.close)
    closer.start()
    time.sleep(0.2)
    assert closer.is_alive()  # the writer lock is held until the append finishes
    with pytest.raises(LogLockedError):
        AuditLog(p)
    release.set()
    writer.join(5)
    closer.join(5)
    with AuditLog(p) as again:
        again.append(EventKind.NOTE_ADDED, {"i": 2}, "TCK-1", actor="agent.b")
    assert [r["seq"] for r in read_log(p)] == [1, 2, 3] and verify_chain(p)[0]
