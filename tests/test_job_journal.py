"""Integration tests for the opt-in durable queue (real sqlite file, real DeduplicatedQueue)."""
import asyncio
import logging
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import pytest

import subgen
from job_journal import MAX_ATTEMPTS, JobJournal
from language_code import LanguageCode
from subgen import DeduplicatedQueue


def _task(path, **extra):
    t = {"path": path, "transcribe_or_translate": "transcribe",
         "force_language": LanguageCode.FRENCH,
         "audio_tracks": [{"index": 1, "language": LanguageCode.NONE, "default": True}]}
    t.update(extra)
    return t


def _queue(db):
    """A fresh queue plus a journal, as lifespan wires them after a process start."""
    q = DeduplicatedQueue()
    j = JobJournal.open(str(db))
    q.journal = j
    return q, j


def _restart(db):
    j = JobJournal.open(str(db))
    restored = j.recover()
    q = DeduplicatedQueue()
    q.journal = j
    for job in restored:
        q.put(job)
    return q, j


def _drain(q):
    out = []
    while not q.empty():
        out.append(q.get(timeout=1))
    return out


def test_queued_jobs_restored_in_order_with_enums(tmp_path):
    db = tmp_path / "q.db"
    q, j = _queue(db)
    paths = ["/m/c.mkv", "/m/a.mkv", "/m/b.mkv"]
    for p in paths:
        assert q.put(_task(p))
    j._db.close()

    q2, _ = _restart(db)
    jobs = _drain(q2)
    assert [t["path"] for t in jobs] == paths
    assert jobs[0]["force_language"] is LanguageCode.FRENCH
    assert "audio_tracks" not in jobs[0]  # stale probe data is not journaled


def test_finished_jobs_are_not_restored(tmp_path):
    db = tmp_path / "q.db"
    q, j = _queue(db)
    q.put(_task("/m/a.mkv"))
    q.put(_task("/m/b.mkv"))
    q.mark_done(q.get(timeout=1))
    j._db.close()
    q2, _ = _restart(db)
    assert [t["path"] for t in _drain(q2)] == ["/m/b.mkv"]


def test_running_job_from_previous_run_is_retried_then_failed(tmp_path):
    db = tmp_path / "q.db"
    q, j = _queue(db)
    q.put(_task("/m/a.mkv"))
    q.get(timeout=1)  # now 'running', never marked done: simulated crash
    j._db.close()
    for attempt in range(1, MAX_ATTEMPTS):
        q, j = _restart(db)
        assert [t["path"] for t in _drain(q)] == ["/m/a.mkv"], attempt
        j._db.close()  # the worker picked it up (running) and the process crashed again
    q, j = _restart(db)
    assert _drain(q) == []
    state = sqlite3.connect(str(db)).execute("SELECT state FROM jobs").fetchone()[0]
    assert state == "failed"


def test_pending_rows_do_not_consume_attempts(tmp_path):
    db = tmp_path / "q.db"
    q, j = _queue(db)
    q.put(_task("/m/a.mkv"))
    j._db.close()
    for _ in range(MAX_ATTEMPTS + 2):
        q, j = _restart(db)
        assert q.get_queued_tasks() == ["/m/a.mkv"]  # queued, never picked up
        j._db.close()


def test_path_mapped_nonexistent_paths_are_journaled(tmp_path):
    db = tmp_path / "q.db"
    q, j = _queue(db)
    p = "/definitely/not/mounted/here/show.mkv"
    assert not os.path.exists(p)
    q.put(_task(p))
    j._db.close()
    q2, _ = _restart(db)
    assert [t["path"] for t in _drain(q2)] == [p]


def test_asr_jobs_and_duplicates_are_not_journaled(tmp_path):
    db = tmp_path / "q.db"
    q, j = _queue(db)
    q.put({"path": "asr-1", "type": "asr", "audio_content": b"\x00\x01"})
    assert q.put(_task("/m/a.mkv"))
    assert not q.put(_task("/m/a.mkv"))
    rows = sqlite3.connect(str(db)).execute("SELECT path FROM jobs").fetchall()
    assert rows == [("/m/a.mkv",)]


def test_unserializable_job_warns_and_still_queues(tmp_path, caplog):
    q, j = _queue(tmp_path / "q.db")
    with caplog.at_level(logging.WARNING):
        assert q.put(_task("/m/a.mkv", extra=object()))
    assert "Could not journal" in caplog.text
    assert q.get(timeout=1)["path"] == "/m/a.mkv"


def test_corrupt_db_falls_back_to_memory(tmp_path, caplog):
    db = tmp_path / "q.db"
    db.write_bytes(b"this is not a sqlite database" * 100)
    with caplog.at_level(logging.ERROR):
        assert JobJournal.open(str(db)) is None
    assert "unusable" in caplog.text
    q = DeduplicatedQueue()
    assert q.put(_task("/m/a.mkv"))
    assert q.get(timeout=1)["path"] == "/m/a.mkv"


def test_lifespan_restores_when_enabled(tmp_path, monkeypatch):
    db = tmp_path / "q.db"
    q, j = _queue(db)
    q.put(_task("/m/a.mkv"))
    j._db.close()
    fresh = DeduplicatedQueue()
    monkeypatch.setattr(subgen, "task_queue", fresh)
    monkeypatch.setattr(subgen, "durable_queue_path", str(db))
    monkeypatch.setattr(subgen, "transcribe_folders", None)

    async def run():
        async with subgen.lifespan(subgen.app):
            pass
    asyncio.run(run())
    assert fresh.journal is not None
    assert fresh.get_queued_tasks() == ["/m/a.mkv"]


def test_disabled_creates_no_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(subgen, "durable_queue_path", "")
    monkeypatch.setattr(subgen, "transcribe_folders", None)
    fresh = DeduplicatedQueue()
    monkeypatch.setattr(subgen, "task_queue", fresh)

    async def run():
        async with subgen.lifespan(subgen.app):
            pass
    asyncio.run(run())
    fresh.put(_task("/m/a.mkv"))
    assert fresh.journal is None
    assert list(tmp_path.iterdir()) == []


def test_tokens_not_stored_and_reinjected_from_env(tmp_path, monkeypatch):
    db = tmp_path / "q.db"
    q, j = _queue(db)
    q.put(_task("/m/a.mkv", plex_item_id="42", plex_server="http://plex.invalid:32400", plex_token="SECRET-P"))
    q.put(_task("/m/b.mkv", jellyfin_item_id="j1", jellyfin_server="http://jf.invalid", jellyfin_token="SECRET-J"))
    j._db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    j._db.close()
    raw = b"".join(f.read_bytes() for f in tmp_path.glob("q.db*"))
    for secret in (b"SECRET-P", b"SECRET-J", b"plex.invalid", b"jf.invalid"):
        assert secret not in raw

    monkeypatch.setattr(subgen, "plextoken", "ENV-P")
    monkeypatch.setattr(subgen, "plexserver", "http://env-plex")
    monkeypatch.setattr(subgen, "jellyfintoken", "ENV-J")
    monkeypatch.setattr(subgen, "jellyfinserver", "http://env-jf")
    fresh = DeduplicatedQueue()
    monkeypatch.setattr(subgen, "task_queue", fresh)
    monkeypatch.setattr(subgen, "durable_queue_path", str(db))
    monkeypatch.setattr(subgen, "transcribe_folders", None)

    async def run():
        async with subgen.lifespan(subgen.app):
            pass
    asyncio.run(run())
    a, b = _drain(fresh)
    assert (a["plex_token"], a["plex_server"], a["plex_item_id"]) == ("ENV-P", "http://env-plex", "42")
    assert (b["jellyfin_token"], b["jellyfin_server"]) == ("ENV-J", "http://env-jf")
    assert "audio_tracks" not in a
