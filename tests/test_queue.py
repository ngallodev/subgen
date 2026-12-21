"""Tests for DeduplicatedQueue."""
import sys
import os
import threading
import time
import json

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import pytest

# conftest.py has already patched sys.modules; safe to import subgen now
import subgen
from subgen import DeduplicatedQueue


@pytest.fixture()
def q():
    return DeduplicatedQueue()


def _task(path, task_type="transcribe"):
    return {"path": path, "type": task_type, "transcribe_or_translate": "transcribe", "force_language": None}


class TestPut:
    def test_new_item_returns_true(self, q):
        assert q.put(_task("/a/b.mkv")) is True

    def test_duplicate_while_queued_returns_false(self, q):
        q.put(_task("/a/b.mkv"))
        assert q.put(_task("/a/b.mkv")) is False

    def test_different_paths_both_accepted(self, q):
        assert q.put(_task("/a/b.mkv")) is True
        assert q.put(_task("/a/c.mkv")) is True

    def test_same_timestamp_ties_preserve_fifo_without_comparing_dicts(self, q, monkeypatch):
        monkeypatch.setattr(time, "time", lambda: 1700000000.0)
        assert q.put(_task("/a/1.mkv")) is True
        assert q.put(_task("/a/2.mkv")) is True
        assert q.put(_task("/a/3.mkv")) is True
        assert [q.get()["path"] for _ in range(3)] == ["/a/1.mkv", "/a/2.mkv", "/a/3.mkv"]

    def test_duplicate_while_processing_returns_false(self, q):
        q.put(_task("/a/b.mkv"))
        q.get()  # moves to _processing
        assert q.put(_task("/a/b.mkv")) is False


class TestPriority:
    def test_detect_language_before_transcribe(self, q):
        q.put({"path": "/a.mkv", "type": "transcribe", "transcribe_or_translate": "transcribe", "force_language": None})
        q.put({"path": "/b.mkv", "type": "detect_language"})
        first = q.get()
        assert first["type"] == "detect_language"

    def test_asr_before_transcribe(self, q):
        q.put({"path": "/a.mkv", "type": "transcribe", "transcribe_or_translate": "transcribe", "force_language": None})
        q.put({"path": "asr-abc", "type": "asr"})
        first = q.get()
        assert first["type"] == "asr"

    def test_full_priority_order(self, q):
        q.put({"path": "/c.mkv", "type": "transcribe", "transcribe_or_translate": "transcribe", "force_language": None})
        q.put({"path": "asr-xyz", "type": "asr"})
        q.put({"path": "/d.mkv", "type": "detect_language"})
        assert q.get()["type"] == "detect_language"
        assert q.get()["type"] == "asr"
        assert q.get()["type"] == "transcribe"


class TestMarkDone:
    def test_mark_done_allows_requeue(self, q):
        task = _task("/a/b.mkv")
        q.put(task)
        popped = q.get()
        q.mark_done(popped)
        assert q.put(task) is True

    def test_without_mark_done_blocks_requeue(self, q):
        task = _task("/a/b.mkv")
        q.put(task)
        q.get()  # now _processing, but not marked done
        assert q.put(task) is False


class TestIsActive:
    def test_active_while_queued(self, q):
        q.put(_task("/a/b.mkv"))
        assert q.is_active("/a/b.mkv") is True

    def test_active_while_processing(self, q):
        q.put(_task("/a/b.mkv"))
        q.get()
        assert q.is_active("/a/b.mkv") is True

    def test_not_active_when_absent(self, q):
        assert q.is_active("/a/b.mkv") is False

    def test_not_active_after_done(self, q):
        task = _task("/a/b.mkv")
        q.put(task)
        popped = q.get()
        q.mark_done(popped)
        assert q.is_active("/a/b.mkv") is False


class TestStatusSnapshots:
    def test_get_queued_tasks_returns_list(self, q):
        q.put(_task("/a.mkv"))
        q.put(_task("/b.mkv"))
        assert len(q.get_queued_tasks()) == 2

    def test_get_processing_tasks_returns_list(self, q):
        q.put(_task("/a.mkv"))
        q.get()
        assert len(q.get_processing_tasks()) == 1


class TestConcurrency:
    def test_concurrent_puts_only_one_wins(self, q):
        successes = []
        lock = threading.Lock()

        def try_put():
            result = q.put(_task("/shared.mkv"))
            with lock:
                successes.append(result)

        threads = [threading.Thread(target=try_put) for _ in range(50)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert sum(successes) == 1, "Exactly one put should succeed for the same path"


class TestIsIdle:
    def test_idle_when_empty(self, q):
        assert q.is_idle() is True

    def test_not_idle_when_queued(self, q):
        q.put(_task("/a.mkv"))
        assert q.is_idle() is False

    def test_not_idle_between_pop_and_processing_registration(self, q):
        # Simulate the instant inside get(): the heap item is already popped but the path has
        # not been moved to _processing yet. is_idle must not report the system idle here.
        import queue as _queue
        q.put(_task("/a.mkv"))
        _queue.PriorityQueue.get(q)
        assert q.is_idle() is False
        q.task_done()

    def test_idle_after_task_done(self, q):
        q.put(_task("/a.mkv"))
        item = q.get()
        q.task_done()
        q.mark_done(item)
        assert q.is_idle() is True


class TestGenSubtitlesQueueReturn:
    def _patch_admission(self, monkeypatch, put_result):
        class FakeQueue:
            def is_active(self, path):
                return False

            def put(self, item):
                return put_result

        monkeypatch.setattr(subgen, "has_audio", lambda path: True)
        monkeypatch.setattr(subgen, "get_audio_tracks", lambda path: [])
        monkeypatch.setattr(subgen, "choose_transcribe_language", lambda path, lang, audio_tracks=None: lang)
        monkeypatch.setattr(subgen, "should_skip_file", lambda *a, **k: False)
        monkeypatch.setattr(subgen, "should_whisper_detect_audio_language", False)
        monkeypatch.setattr(subgen, "task_queue", FakeQueue())

    def test_reports_refused_put(self, monkeypatch):
        self._patch_admission(monkeypatch, put_result=False)
        assert subgen.gen_subtitles_queue("/a/b.mkv", "transcribe") is False

    def test_reports_accepted_put(self, monkeypatch):
        self._patch_admission(monkeypatch, put_result=True)
        assert subgen.gen_subtitles_queue("/a/b.mkv", "transcribe") is True


class TestPersistence:
    """File jobs survive a restart through the queue file; uploads don't."""

    def test_file_job_saved_until_done(self, tmp_path):
        f = tmp_path / "queue.json"
        q = DeduplicatedQueue(persist_path=str(f))
        q.put(_task("/tv/a.mkv"))
        assert [r["path"] for r in json.loads(f.read_text())] == ["/tv/a.mkv"]
        item = q.get()
        assert json.loads(f.read_text()), "an in-progress job stays saved until it finishes"
        q.mark_done(item)
        assert json.loads(f.read_text()) == []

    def test_uploads_not_saved(self, tmp_path):
        f = tmp_path / "queue.json"
        q = DeduplicatedQueue(persist_path=str(f))
        q.put({"path": "abc123", "type": "asr", "audio_content": b"x"})
        q.put({"path": "def456", "type": "detect_language", "audio_content": b"x"})
        assert not f.exists() or json.loads(f.read_text()) == []

    def test_record_is_json_safe(self, tmp_path):
        f = tmp_path / "queue.json"
        q = DeduplicatedQueue(persist_path=str(f))
        q.put({"path": "/tv/a.mkv", "type": "transcribe", "transcribe_or_translate": "translate",
               "force_language": subgen.LanguageCode.from_string("de"), "audio_tracks": [{"x": object()}],
               "plex_item_id": "42"})
        rec = json.loads(f.read_text())[0]
        assert rec == {"path": "/tv/a.mkv", "type": "transcribe", "transcribe_or_translate": "translate",
                       "force_language": "de", "plex_item_id": "42"}

    def test_take_saved_keeps_records_until_finish_restore(self, tmp_path):
        f = tmp_path / "queue.json"
        f.write_text(json.dumps([{"path": "/tv/a.mkv", "type": "transcribe"}, {"nope": 1}]))
        original = [{"path": "/tv/a.mkv", "type": "transcribe"}, {"nope": 1}]
        q = DeduplicatedQueue(persist_path=str(f))
        assert q.take_saved() == [{"path": "/tv/a.mkv", "type": "transcribe"}]
        assert json.loads(f.read_text()) == original, \
            "replay must not clear the durable list before the records are resolved"
        q.finish_restore()
        assert json.loads(f.read_text()) == []

    def test_second_stop_during_replay_keeps_unreplayed_records(self, tmp_path):
        f = tmp_path / "queue.json"
        original = [{"path": "/tv/a.mkv", "type": "transcribe"}, {"path": "/tv/b.mkv", "type": "transcribe"}]
        f.write_text(json.dumps(original))
        first = DeduplicatedQueue(persist_path=str(f))
        assert first.take_saved() == original
        # crash before finish_restore: the next process must see the same records
        second = DeduplicatedQueue(persist_path=str(f))
        assert second.take_saved() == original

    def test_admission_during_replay_is_saved(self, tmp_path):
        f = tmp_path / "queue.json"
        f.write_text(json.dumps([{"path": "/tv/a.mkv", "type": "transcribe"}, {"path": "/tv/b.mkv", "type": "transcribe"}]))
        q = DeduplicatedQueue(persist_path=str(f))
        q.take_saved()
        assert q.put(_task("/tv/new.mkv")) is True
        # simulated stop before finish_restore(): the next start must see the unreplayed
        # records and the job admitted during replay
        again = DeduplicatedQueue(persist_path=str(f))
        assert sorted(r["path"] for r in again.take_saved()) == ["/tv/a.mkv", "/tv/b.mkv", "/tv/new.mkv"]

    def test_replaying_saved_jobs_does_not_rewrite_the_snapshot_per_job(self, tmp_path):
        f = tmp_path / "queue.json"
        saved = [{"path": f"/tv/{n}.mkv", "type": "transcribe"} for n in range(50)]
        f.write_text(json.dumps(saved))
        q = DeduplicatedQueue(persist_path=str(f))
        for rec in q.take_saved():
            assert q.put(dict(rec)) is True
        assert q.stats()["persist_writes"] == 0, "the replayed jobs are already on disk"
        q.finish_restore()
        assert q.stats()["persist_writes"] == 1
        assert json.loads(f.read_text()) == saved

    def test_replaying_legacy_snapshot_with_tokens_does_not_rewrite_per_job(self, tmp_path):
        f = tmp_path / "queue.json"
        legacy = [{"path": f"/tv/{n}.mkv", "type": "transcribe", "plex_item_id": str(n),
                   "plex_server": "srv", "plex_token": "secret", "jellyfin_token": "secret2",
                   "_arrival": 12.5} for n in range(10)]
        f.write_text(json.dumps(legacy))
        q = DeduplicatedQueue(persist_path=str(f))
        saved = q.take_saved()
        assert len(saved) == 10
        assert not any("plex_token" in r or "jellyfin_token" in r or "_arrival" in r for r in saved)
        for rec in saved:
            assert q.put(dict(rec)) is True
        assert q.stats()["persist_writes"] == 0, "replay must not rewrite the file for each job"
        q.finish_restore()
        assert q.stats()["persist_writes"] == 1
        on_disk = f.read_text()
        assert "secret" not in on_disk and "_arrival" not in on_disk
        assert [r["plex_item_id"] for r in json.loads(on_disk)] == [str(n) for n in range(10)]

    def test_finish_restore_after_replay_admission_keeps_only_live_jobs(self, tmp_path):
        f = tmp_path / "queue.json"
        f.write_text(json.dumps([{"path": "/tv/old.mkv", "type": "transcribe"}]))
        q = DeduplicatedQueue(persist_path=str(f))
        q.take_saved()
        q.put(_task("/tv/new.mkv"))
        q.finish_restore()
        assert [r["path"] for r in json.loads(f.read_text())] == ["/tv/new.mkv"]

    def test_handoff_replaces_the_job_in_one_save(self, tmp_path):
        f = tmp_path / "queue.json"
        q = DeduplicatedQueue(persist_path=str(f))
        detect = {"path": "/tv/a.mkv", "type": "detect_language"}
        q.put(detect)
        popped = q.get()
        follow_up = {"path": "/tv/a.mkv", "type": "transcribe",
                     "transcribe_or_translate": "transcribe", "force_language": None}
        q.handoff(popped, follow_up)
        # The follow-up is counted before the old stage is marked done: the queue never
        # looks idle between detect and transcribe.
        assert q.unfinished_tasks == 2
        q.task_done()
        assert q.get_active_item("/tv/a.mkv") is follow_up
        assert json.loads(f.read_text()) == [{"path": "/tv/a.mkv", "type": "transcribe",
                                             "transcribe_or_translate": "transcribe", "force_language": None}]
        assert q.unfinished_tasks == 1

    def test_handoff_rejects_a_path_mismatch(self, tmp_path):
        q = DeduplicatedQueue()
        old = {"path": "/tv/a.mkv", "type": "detect_language"}
        q.put(old)
        popped = q.get()
        with pytest.raises(ValueError):
            q.handoff(popped, {"path": "/tv/b.mkv", "type": "transcribe"})
        q.task_done()

    def test_finish_restore_keeps_unresolved_records(self, tmp_path):
        f = tmp_path / "queue.json"
        original = [{"path": "/tv/a.mkv", "type": "transcribe"}, {"path": "/tv/b.mkv", "type": "transcribe"}]
        f.write_text(json.dumps(original))
        q = DeduplicatedQueue(persist_path=str(f))
        saved = q.take_saved()
        q.finish_restore({saved[0]["path"]})  # only the first record was resolved
        assert json.loads(f.read_text()) == [original[1]]

    def test_interrupted_restore_keeps_unreplayed_records(self, tmp_path, monkeypatch):
        for name in ("a.mkv", "b.mkv", "c.mkv"):
            (tmp_path / name).write_bytes(b"")
        f = tmp_path / "queue.json"
        records = [{"path": str(tmp_path / n), "type": "transcribe"} for n in ("a.mkv", "b.mkv", "c.mkv")]
        f.write_text(json.dumps(records))
        monkeypatch.setattr(subgen, "task_queue", DeduplicatedQueue(persist_path=str(f)))
        calls = []

        def admit(path, ttype, lang, **kwargs):
            calls.append(path)
            if len(calls) == 2:
                raise KeyboardInterrupt
            return subgen.task_queue.put({"path": path, "type": "transcribe", "force_language": lang})

        monkeypatch.setattr(subgen, "gen_subtitles_queue", admit)
        with pytest.raises(KeyboardInterrupt):
            subgen.restore_queue()
        # The first job is queued, the second was interrupted, the third never ran:
        # every one of them is still on disk for the next start.
        assert [r["path"] for r in json.loads(f.read_text())] == [r["path"] for r in records]

    def test_credentials_not_persisted(self, tmp_path):
        f = tmp_path / "queue.json"
        q = DeduplicatedQueue(persist_path=str(f))
        q.put({"path": "/tv/a.mkv", "type": "transcribe", "plex_item_id": "1", "plex_token": "secret",
               "jellyfin_item_id": "2", "jellyfin_token": "secret2"})
        assert json.loads(f.read_text()) == [{"path": "/tv/a.mkv", "type": "transcribe",
                                              "plex_item_id": "1", "jellyfin_item_id": "2"}]

    def test_unreadable_file_ignored(self, tmp_path):
        f = tmp_path / "queue.json"
        f.write_text("{broken")
        assert DeduplicatedQueue(persist_path=str(f)).take_saved() == []

    def test_no_path_means_memory_only(self, tmp_path):
        q = DeduplicatedQueue()
        q.put(_task("/tv/a.mkv"))
        assert q.take_saved() == []

    def test_restore_queue_requeues_existing_files(self, tmp_path, monkeypatch):
        video = tmp_path / "a.mkv"
        video.write_bytes(b"")
        f = tmp_path / "queue.json"
        f.write_text(json.dumps([
            {"path": str(video), "type": "transcribe", "transcribe_or_translate": "translate", "force_language": "de", "plex_item_id": "7"},
            {"path": str(tmp_path / "gone.mkv"), "type": "transcribe"},
        ]))
        calls = []
        monkeypatch.setattr(subgen, "task_queue", DeduplicatedQueue(persist_path=str(f)))
        monkeypatch.setattr(subgen, "gen_subtitles_queue", lambda p, t, lang, **kw: calls.append((p, t, lang, kw)) or True)
        assert subgen.restore_queue() == 1
        assert calls == [(str(video), "translate", subgen.LanguageCode.from_string("de"),
                          {"plex_item_id": "7", "plex_token": subgen.plextoken})]


class TestAging:
    """Aging key: base*W + arrival, with W=0 keeping strict priority."""

    @staticmethod
    def _job(path, task_type, arrival):
        return {"path": path, "type": task_type, "_arrival": arrival}

    def test_zero_keeps_strict_priority(self):
        q = DeduplicatedQueue(aging_seconds=0)
        q.put(self._job("/file.mkv", "transcribe", 0))
        q.put(self._job("asr-1", "asr", 100))
        assert q.get()["type"] == "asr"

    def test_old_file_overtakes_new_asr(self):
        q = DeduplicatedQueue(aging_seconds=10)
        q.put(self._job("/file.mkv", "transcribe", 0))   # key 2*10 + 0
        q.put(self._job("asr-1", "asr", 25))              # key 1*10 + 25
        assert q.get()["type"] == "transcribe"

    def test_recent_file_does_not_overtake_asr(self):
        q = DeduplicatedQueue(aging_seconds=10)
        q.put(self._job("/file.mkv", "transcribe", 20))  # key 40
        q.put(self._job("asr-1", "asr", 25))              # key 35
        assert q.get()["type"] == "asr"

    def test_fifo_within_a_lane(self):
        q = DeduplicatedQueue(aging_seconds=10)
        q.put(self._job("/a.mkv", "transcribe", 0))
        q.put(self._job("/b.mkv", "transcribe", 5))
        assert q.get()["path"] == "/a.mkv"

    def test_handoff_inherits_arrival(self):
        q = DeduplicatedQueue(aging_seconds=10)
        detect = {"path": "/a.mkv", "type": "detect_language", "_arrival": 100}
        q.put(detect)
        popped = q.get()
        follow = {"path": "/a.mkv", "type": "transcribe"}
        q.handoff(popped, follow)
        assert follow["_arrival"] == 100
        q.put(self._job("/b.mkv", "transcribe", 111))  # key 131 vs the follow-up's 120
        assert q.get()["path"] == "/a.mkv"

    def test_arrival_is_not_persisted(self, tmp_path):
        f = tmp_path / "queue.json"
        q = DeduplicatedQueue(persist_path=str(f), aging_seconds=10)
        q.put(_task("/tv/a.mkv"))
        assert "_arrival" not in json.loads(f.read_text())[0]


class TestLockSplitAndStats:
    def test_state_operations_do_not_wait_for_the_snapshot_write(self, tmp_path, monkeypatch):
        f = tmp_path / "queue.json"
        q = DeduplicatedQueue(persist_path=str(f))
        q.put(_task("/tv/seed.mkv"))

        started = threading.Event()
        release = threading.Event()
        original = q._write_snapshot

        def slow_write(records):
            started.set()
            release.wait(2)
            original(records)

        monkeypatch.setattr(q, "_write_snapshot", slow_write)
        writer = threading.Thread(target=lambda: q.put(_task("/tv/slow.mkv")))
        writer.start()
        assert started.wait(2)

        # The snapshot is being written, but _lock is free: a read and a
        # non-persisted (ASR) put must not wait for the filesystem.
        t0 = time.monotonic()
        assert q.is_active("/tv/seed.mkv") is True
        assert q.put({"path": "asr-1", "type": "asr"}) is True
        elapsed = time.monotonic() - t0

        release.set()
        writer.join(2)
        assert elapsed < 1.0, f"state operation blocked for {elapsed:.2f}s behind the write"
        assert [r["path"] for r in json.loads(f.read_text())] == ["/tv/seed.mkv", "/tv/slow.mkv"]

    def test_stats_count_admission_and_completion(self, tmp_path):
        q = DeduplicatedQueue(persist_path=str(tmp_path / "queue.json"))
        q.put(_task("/a.mkv"))
        q.put(_task("/a.mkv"))  # rejected duplicate
        item = q.get()
        q.task_done()
        q.mark_done(item)
        stats = q.stats()
        assert stats["admitted"] == 1 and stats["rejected"] == 1
        assert stats["dequeued"] == 1 and stats["completed"] == 1
        assert stats["persist_writes"] >= 2

    def test_failed_write_stays_pending_and_retries(self, tmp_path, monkeypatch):
        f = tmp_path / "queue.json"
        q = DeduplicatedQueue(persist_path=str(f))
        q.put(_task("/tv/a.mkv"))
        real_write = q._write_snapshot
        failures = [1]

        def flaky(records):
            if failures:
                failures.pop()
                return False
            return real_write(records)

        monkeypatch.setattr(q, "_write_snapshot", flaky)
        q.put(_task("/tv/b.mkv"))
        assert q._dirty is True, "a failed write must stay pending, not look durable"
        assert [r["path"] for r in json.loads(f.read_text())] == ["/tv/a.mkv"]
        q.put(_task("/tv/c.mkv"))  # the next snapshot-changing put retries and carries b along
        assert q._dirty is False
        assert [r["path"] for r in json.loads(f.read_text())] == ["/tv/a.mkv", "/tv/b.mkv", "/tv/c.mkv"]
        assert q.stats()["persist_writes"] == 2  # the seed write plus the successful retry

    def test_unwritable_path_accepts_counts_and_recovers(self, tmp_path):
        blocker = tmp_path / "blocked"
        blocker.write_text("a regular file, so the queue directory can't be created")
        f = blocker / "queue.json"
        q = DeduplicatedQueue(persist_path=str(f))
        assert q.put(_task("/tv/a.mkv")) is True
        assert q.put(_task("/tv/b.mkv")) is True
        assert q.stats()["persist_failures"] == 2
        assert q._dirty is True
        blocker.unlink()
        blocker.mkdir()
        assert q.put(_task("/tv/c.mkv")) is True
        assert q._dirty is False
        assert sorted(r["path"] for r in json.loads(f.read_text())) == ["/tv/a.mkv", "/tv/b.mkv", "/tv/c.mkv"]

    def test_concurrent_producers_converge_on_disk(self, tmp_path):
        f = tmp_path / "queue.json"
        q = DeduplicatedQueue(persist_path=str(f))

        def produce(t):
            for i in range(25):
                q.put(_task(f"/tv/{t}-{i}.mkv"))

        threads = [threading.Thread(target=produce, args=(t,)) for t in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert sorted(r["path"] for r in json.loads(f.read_text())) == sorted(q.get_queued_tasks())


class TestCounters:
    """admitted - completed == queued + processing, across file jobs, uploads and handoffs."""

    def _assert_invariant(self, q):
        stats = q.stats()
        assert stats["admitted"] - stats["completed"] == q.queued_count() + q.processing_count()

    def test_file_upload_join_and_handoff_are_counted(self, tmp_path):
        q = DeduplicatedQueue(persist_path=str(tmp_path / "queue.json"))
        upload = {"path": "up1", "type": "asr", "audio_content": b"x"}

        assert q.put(_task("/tv/a.mkv", "detect_language")) is True
        self._assert_invariant(q)
        assert q.stats()["admitted"] == 1

        first = q.put_upload(dict(upload))
        joined = q.put_upload(dict(upload))
        assert joined is first
        stats = q.stats()
        assert stats["admitted"] == 2 and stats["joined"] == 1 and stats["completed"] == 0
        self._assert_invariant(q)

        detect = q.get()
        assert detect["path"] == "/tv/a.mkv"
        follow_up = _task("/tv/a.mkv")
        assert q.handoff(detect, follow_up) is True
        stats = q.stats()
        assert stats["admitted"] == 3 and stats["completed"] == 1 and stats["handoffs"] == 1
        self._assert_invariant(q)

        for _ in range(2):
            item = q.get()
            q.mark_done(item)
            q.task_done()
        stats = q.stats()
        assert stats["admitted"] == 3 and stats["completed"] == 3 and stats["joined"] == 1
        assert q.queued_count() == 0 and q.processing_count() == 0
        self._assert_invariant(q)


class TestShutdown:
    def test_get_with_stop_leaves_the_backlog(self, q):
        import queue as _queue
        q.put(_task("/a.mkv"))
        stop = threading.Event()
        stop.set()
        with pytest.raises(_queue.Empty):
            q.get(block=True, timeout=1, stop=stop)
        assert len(q.get_queued_tasks()) == 1

    def test_get_wakes_on_stop(self, q):
        import queue as _queue
        stop = threading.Event()
        threading.Timer(0.1, stop.set).start()
        started = time.monotonic()
        with pytest.raises(_queue.Empty):
            q.get(block=True, timeout=5, stop=stop)
        assert time.monotonic() - started < 2

    def test_job_put_after_stop_is_left_queued(self, q):
        import queue as _queue
        stop = threading.Event()
        outcome = []

        def worker():
            try:
                outcome.append(q.get(block=True, timeout=5, stop=stop))
            except _queue.Empty:
                outcome.append("empty")

        t = threading.Thread(target=worker)
        t.start()
        time.sleep(0.1)  # let the worker block inside the heap wait
        stop.set()
        q.put(_task("/a.mkv"))
        t.join(2)
        assert outcome == ["empty"]
        assert q.get_queued_tasks() == ["/a.mkv"]
        assert q.processing_count() == 0 and q.stats()["dequeued"] == 0
        assert q.unfinished_tasks == 1
        item = q.get()
        assert item["path"] == "/a.mkv"
        q.task_done()
        assert q.unfinished_tasks == 0
        q.join()

    def test_restore_stops_on_shutdown_and_keeps_records(self, tmp_path, monkeypatch):
        f = tmp_path / "queue.json"
        records = [{"path": "/tv/a.mkv", "type": "transcribe"}, {"path": "/tv/b.mkv", "type": "transcribe"}]
        f.write_text(json.dumps(records))
        monkeypatch.setattr(subgen, "task_queue", DeduplicatedQueue(persist_path=str(f)))
        stop = threading.Event()
        stop.set()
        assert subgen.restore_queue(stop=stop) == 0
        assert json.loads(f.read_text()) == records

    def test_scan_stops_on_shutdown(self, tmp_path):
        (tmp_path / "a.mkv").touch()
        stop = threading.Event()
        stop.set()
        summary = subgen.transcribe_existing(str(tmp_path), stop=stop)
        assert summary["files_found"] == 0 and summary["queued"] == 0


def test_stop_workers_keeps_an_inflight_job(tmp_path, monkeypatch):
    f = tmp_path / "queue.json"
    q = DeduplicatedQueue(persist_path=str(f))
    monkeypatch.setattr(subgen, "task_queue", q)
    q.put(_task("/tv/a.mkv"))
    item = q.get()  # in progress: still saved until mark_done
    subgen._stop_workers(drain_seconds=0)
    assert [r["path"] for r in json.loads(f.read_text())] == ["/tv/a.mkv"]
    q.task_done()
    q.mark_done(item)
    # The stop event wakes idle workers within the poll interval and ends the pool.
    subgen._stop_workers(drain_seconds=1)
    assert all(not t.is_alive() for t in subgen._worker_threads)


class TestWorkerRefresh:
    def test_skipped_job_still_refreshes_plex(self, tmp_path, monkeypatch):
        video = tmp_path / "show.mkv"
        video.touch()
        open(subgen.name_subtitle(str(video), subgen.LanguageCode.ENGLISH), "w").close()
        monkeypatch.setattr(subgen, "skip_if_target_subtitle_exists", True)
        monkeypatch.setattr(subgen, "task_queue", DeduplicatedQueue())
        monkeypatch.setattr(subgen, "_worker_stop", threading.Event())
        generated = []
        refreshed = []
        monkeypatch.setattr(subgen, "gen_subtitles", lambda *a, **kw: generated.append(a))
        monkeypatch.setattr(subgen, "refresh_plex_metadata", lambda *a: refreshed.append(a))
        subgen.task_queue.put({"path": str(video), "type": "transcribe", "transcribe_or_translate": "transcribe",
                               "force_language": subgen.LanguageCode.ENGLISH,
                               "plex_item_id": "7", "plex_server": "srv", "plex_token": "tok"})
        worker = threading.Thread(target=subgen.transcription_worker)
        worker.start()
        try:
            deadline = time.monotonic() + 5
            while not refreshed and time.monotonic() < deadline:
                time.sleep(0.02)
        finally:
            subgen._worker_stop.set()
            worker.join(5)
        assert generated == []
        assert refreshed == [("7", "srv", "tok")]


def test_stop_workers_returns_while_a_snapshot_write_blocks(tmp_path, monkeypatch):
    f = tmp_path / "queue.json"
    q = DeduplicatedQueue(persist_path=str(f))
    monkeypatch.setattr(subgen, "task_queue", q)
    release = threading.Event()
    real_write = q._write_snapshot

    def slow_write(records):
        release.wait(10)
        return real_write(records)

    monkeypatch.setattr(q, "_write_snapshot", slow_write)
    # The put() writes synchronously, so this thread holds the snapshot writer lock while blocked.
    writer = threading.Thread(target=q.put, args=(_task("/tv/a.mkv"),), daemon=True)
    writer.start()
    time.sleep(0.1)
    started = time.monotonic()
    try:
        subgen._stop_workers(drain_seconds=0)
        assert time.monotonic() - started < 2
    finally:
        release.set()
        writer.join(5)
    assert [r["path"] for r in json.loads(f.read_text())] == ["/tv/a.mkv"]


def _wait_for(predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


class TestDelayedSave:
    def test_burst_of_puts_coalesces_into_few_writes(self, tmp_path):
        f = tmp_path / "queue.json"
        q = DeduplicatedQueue(persist_path=str(f), save_delay=0.2)
        paths = [f"/tv/{i:04d}.mkv" for i in range(2000)]
        started = time.monotonic()
        for p in paths:
            assert q.put(_task(p)) is True
        assert time.monotonic() - started < 3
        assert q.stats()["persist_writes"] < 50
        time.sleep(0.5)
        assert [r["path"] for r in json.loads(f.read_text())] == paths
        assert q.stats()["persist_writes"] < 50

    def test_mark_done_of_everything_empties_the_snapshot(self, tmp_path):
        f = tmp_path / "queue.json"
        q = DeduplicatedQueue(persist_path=str(f), save_delay=0.2)
        for i in range(20):
            q.put(_task(f"/tv/{i}.mkv"))
        assert _wait_for(lambda: f.exists() and len(json.loads(f.read_text())) == 20)
        for _ in range(20):
            item = q.get()
            q.task_done()
            q.mark_done(item)
        assert _wait_for(lambda: json.loads(f.read_text()) == [])

    def test_save_soon_skips_the_delay(self, tmp_path):
        f = tmp_path / "queue.json"
        q = DeduplicatedQueue(persist_path=str(f), save_delay=5.0)
        q.put(_task("/tv/a.mkv"))  # first write happens right away, then the delay applies
        assert _wait_for(lambda: f.exists())
        q.put(_task("/tv/b.mkv"))
        time.sleep(0.2)
        assert len(json.loads(f.read_text())) == 1  # still waiting out the delay
        started = time.monotonic()
        q.save_soon()
        assert time.monotonic() - started < 0.2  # doesn't wait for the write
        assert _wait_for(lambda: len(json.loads(f.read_text())) == 2, timeout=1.0)

    def test_failed_write_is_retried_by_the_writer(self, tmp_path):
        blocker = tmp_path / "blocked"
        blocker.write_text("a regular file, so the queue directory can't be created")
        f = blocker / "queue.json"
        q = DeduplicatedQueue(persist_path=str(f), save_delay=0.2)
        assert q.put(_task("/tv/a.mkv")) is True
        assert _wait_for(lambda: q.stats()["persist_failures"] >= 1)
        blocker.unlink()
        blocker.mkdir()
        assert _wait_for(lambda: f.exists(), timeout=2.0)  # no further put needed
        assert [r["path"] for r in json.loads(f.read_text())] == ["/tv/a.mkv"]
