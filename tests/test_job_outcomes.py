"""Each file job ends with an explicit outcome that the worker counts in the queue stats."""
import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import pytest

import subgen
from subgen import DeduplicatedQueue, LanguageCode

OUTCOMES = ("written", "no_speech", "skipped", "failed")


@pytest.fixture()
def pipeline(monkeypatch):
    """A real queue served by the real worker pool; only the Whisper call is stubbed."""
    q = DeduplicatedQueue()
    monkeypatch.setattr(subgen, "task_queue", q)
    monkeypatch.setattr(subgen, "transcribe_backend", "whispercpp")
    monkeypatch.setattr(subgen, "start_model", lambda: None)
    monkeypatch.setattr(subgen, "delete_model", lambda: None)
    monkeypatch.setattr(subgen, "handle_multiple_audio_tracks", lambda *a, **k: None)
    monkeypatch.setattr(subgen, "_media_file_to_wav", lambda path: b"RIFF")
    monkeypatch.setattr(subgen, "skip_if_target_subtitle_exists", True)
    subgen._ensure_workers()
    return q


def _run(q, path):
    q.put({"path": str(path), "type": "transcribe", "transcribe_or_translate": "transcribe",
           "force_language": LanguageCode.ENGLISH})
    joined = threading.Thread(target=q.join, daemon=True)
    joined.start()
    joined.join(10)
    assert not joined.is_alive(), "worker did not finish the job"


def _counts(q):
    stats = q.stats()
    return {name: stats[name] for name in OUTCOMES}


def _video(tmp_path, name="show.mkv"):
    video = tmp_path / name
    video.write_bytes(b"x")
    return video


def test_file_with_speech_counts_as_written(pipeline, monkeypatch, tmp_path):
    monkeypatch.setattr(subgen, "_transcribe_whispercpp", lambda *a, **k: subgen.TranscriptionResult(
        segments=[{"start": 0.0, "end": 1.0, "text": "Hi."}], language="en"))
    _run(pipeline, _video(tmp_path))
    assert list(tmp_path.glob("show*.srt"))
    assert _counts(pipeline) == {"written": 1, "no_speech": 0, "skipped": 0, "failed": 0}
    assert pipeline.stats()["completed"] == 1


def test_empty_segments_count_as_no_speech(pipeline, monkeypatch, tmp_path):
    monkeypatch.setattr(subgen, "_transcribe_whispercpp",
                        lambda *a, **k: subgen.TranscriptionResult(segments=[], language="en"))
    _run(pipeline, _video(tmp_path))
    assert not list(tmp_path.glob("*.srt"))
    assert _counts(pipeline) == {"written": 0, "no_speech": 1, "skipped": 0, "failed": 0}


def test_a_failed_job_is_counted_and_the_worker_takes_the_next_one(pipeline, monkeypatch, tmp_path):
    def transcribe(audio, task, language, display_name):
        if display_name == "bad.mkv":
            raise RuntimeError("model crashed")
        return subgen.TranscriptionResult(segments=[{"start": 0.0, "end": 1.0, "text": "Hi."}], language="en")
    monkeypatch.setattr(subgen, "_transcribe_whispercpp", transcribe)
    _run(pipeline, _video(tmp_path, "bad.mkv"))
    assert _counts(pipeline) == {"written": 0, "no_speech": 0, "skipped": 0, "failed": 1}
    _run(pipeline, _video(tmp_path, "good.mkv"))
    assert list(tmp_path.glob("good*.srt")) and not list(tmp_path.glob("bad*.srt"))
    assert _counts(pipeline) == {"written": 1, "no_speech": 0, "skipped": 0, "failed": 1}
    assert pipeline.stats()["completed"] == 2


def test_planned_subtitle_that_appeared_while_queued_counts_as_skipped(pipeline, monkeypatch, tmp_path):
    video = _video(tmp_path)
    (tmp_path / "show.en.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nold\n")
    monkeypatch.setattr(subgen, "planned_subtitle_path", lambda path, lang: str(tmp_path / "show.en.srt"))
    called = []
    monkeypatch.setattr(subgen, "_transcribe_whispercpp", lambda *a, **k: called.append(a))
    _run(pipeline, video)
    assert not called
    assert _counts(pipeline) == {"written": 0, "no_speech": 0, "skipped": 1, "failed": 0}
