"""Job identity and waiter ownership for the blocking upload endpoints.

A request either joins the equivalent active job or starts one. The job owns its
result container, so a waiter's timeout can never orphan another waiter, and the
queue lock makes the join-or-start decision atomic.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import subgen
from subgen import (
    DeduplicatedQueue,
    TaskResult,
    _queue_upload_job,
    _upload_task_key,
)


def _job(path="k", **kwargs):
    return {"path": path, "type": "asr", **kwargs}


def test_upload_key_is_not_a_file_path():
    key = _upload_task_key("asr", "abc123", True)
    assert key != "/tv/show.mkv"
    assert not key.startswith("/")


def test_upload_key_includes_encode():
    assert _upload_task_key("asr", "abc", True) != _upload_task_key("asr", "abc", False)


def test_upload_key_includes_the_video_source():
    # video_file drives the timestamp offset applied to the result, so two sources
    # must never share one job.
    assert _upload_task_key("asr", "abc", True, "/tv/a.mkv") != _upload_task_key("asr", "abc", True, "/tv/b.mkv")
    assert _upload_task_key("asr", "abc", True, "/tv/a.mkv") == _upload_task_key("asr", "abc", True, "/tv/a.mkv")
    assert _upload_task_key("asr", "abc", True) != _upload_task_key("asr", "abc", True, "/tv/a.mkv")


def test_upload_key_is_stable_for_same_inputs():
    assert _upload_task_key("oai", "abc", True) == _upload_task_key("oai", "abc", True)


def test_active_item_is_visible_from_put_until_mark_done():
    q = DeduplicatedQueue()
    job = _job(result_container=TaskResult())
    assert q.put(job) is True
    assert q.get_active_item("k") is job
    popped = q.get()
    assert q.get_active_item("k") is job  # still active while processing
    q.task_done()
    q.mark_done(popped)
    assert q.get_active_item("k") is None


def test_equivalent_request_joins_the_active_job(monkeypatch):
    q = DeduplicatedQueue()
    monkeypatch.setattr(subgen, "task_queue", q)
    first = _queue_upload_job(_job())
    second = _queue_upload_job(_job())
    assert second is first
    assert q.qsize() == 1
    assert q.get_active_item("k")["result_container"] is first


def test_new_job_after_completion_gets_a_new_container(monkeypatch):
    q = DeduplicatedQueue()
    monkeypatch.setattr(subgen, "task_queue", q)
    first = _queue_upload_job(_job())
    item = q.get()
    q.task_done()
    q.mark_done(item)
    second = _queue_upload_job(_job())
    assert second is not first


def test_different_keys_are_separate_jobs(monkeypatch):
    q = DeduplicatedQueue()
    monkeypatch.setattr(subgen, "task_queue", q)
    assert _queue_upload_job(_job("asr-a")) is not _queue_upload_job(_job("asr-b"))


def test_upload_priority_mapping():
    assert subgen._upload_priority(None) == 1
    assert subgen._upload_priority(0) == 1  # 0 is the detect lane; uploads floor at 1
    assert subgen._upload_priority(1) == 1
    assert subgen._upload_priority(5) == 5
    assert subgen._upload_priority(9) == 9


def test_upload_key_includes_priority():
    low = _upload_task_key("asr", "abc", True, None, 1)
    high = _upload_task_key("asr", "abc", True, None, 5)
    assert low != high


def test_queue_honours_an_explicit_job_priority():
    q = DeduplicatedQueue()
    q.put({"path": "/a.mkv", "type": "transcribe", "priority": 0})
    q.put({"path": "asr-1", "type": "asr"})
    assert q.get()["path"] == "/a.mkv"
