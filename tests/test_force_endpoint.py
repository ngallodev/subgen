"""Integration tests for POST /force: real app, real DeduplicatedQueue, real media from ffmpeg.

has_audio() needs real av, so (like the other media tests) the real av/ffmpeg are
loaded in place of conftest's mocks. Workers are kept from consuming the queue so
queued tasks can be inspected.
"""
import importlib
import os
import queue
import shutil
import subprocess
import sys
import time

import pytest

if not shutil.which("ffmpeg"):
    pytest.skip("ffmpeg not available", allow_module_level=True)

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))


_REAL_MODULES = {}  # every real av/av.*/ffmpeg/ffmpeg.* module, installed into sys.modules by the env fixture


def _import_real(name):
    """Import the real package that conftest replaces with MagicMock, without leaving it in sys.modules.

    Submodules (av.stream, ...) are purged first and removed afterwards, so each test module gets
    a fully consistent real package (a stale cached av.stream would leave the fresh `av` without
    a `stream` attribute) and no real submodules leak into other test modules.
    """
    def family():
        return [k for k in sys.modules if k == name or k.startswith(name + ".")]

    saved = {k: sys.modules.pop(k) for k in family()}
    try:
        module = importlib.import_module(name)
        _REAL_MODULES.update({k: sys.modules[k] for k in family()})
        return module
    except ImportError:
        return None
    finally:
        for k in family():
            del sys.modules[k]
        sys.modules.update(saved)


real_av = _import_real("av")
real_ffmpeg = _import_real("ffmpeg")
if real_av is None or real_ffmpeg is None:
    pytest.skip("real av / ffmpeg-python not installed", allow_module_level=True)

from fastapi.testclient import TestClient  # noqa: E402
import subgen  # noqa: E402
from language_code import LanguageCode  # noqa: E402


class _NoWorkerQueue(subgen.DeduplicatedQueue):
    """Real queue, but blocking get() (the workers' call) never hands out tasks, so nothing transcribes.
    Non-blocking get_nowait() still works for draining in the tests."""
    def get(self, block=True, timeout=None):
        if block:
            time.sleep(0.05)
            raise queue.Empty
        return super().get(block=False)


def _media(path, audio=True):
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=64x64:d=1"]
    if audio:
        cmd += ["-f", "lavfi", "-i", "sine=d=1", "-metadata:s:a:0", "language=eng"]
    cmd += ["-c:v", "mpeg4"] + (["-c:a", "aac"] if audio else []) + [str(path)]
    subprocess.run(cmd, check=True)
    return str(path)


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setattr(subgen, "av", real_av)
    monkeypatch.setattr(subgen, "ffmpeg", real_ffmpeg)
    for mod_name, mod in _REAL_MODULES.items():
        monkeypatch.setitem(sys.modules, mod_name, mod)
    q = _NoWorkerQueue()
    monkeypatch.setattr(subgen, "task_queue", q)
    monkeypatch.setattr(subgen, "use_path_mapping", False)
    monkeypatch.setattr(subgen, "should_whisper_detect_audio_language", False)
    monkeypatch.setattr(subgen, "skip_if_target_subtitle_exists", True)
    monkeypatch.setattr(subgen, "transcribe_or_translate", "transcribe")
    return TestClient(subgen.app), q


def _tasks(q):
    out = []
    while not q.empty():
        out.append(q.get_nowait())
    return out


def test_forces_file_that_skip_rules_would_skip(env, tmp_path):
    client, q = env
    f = _media(tmp_path / "movie.mkv")
    (tmp_path / "movie.eng.srt").write_text("existing")
    assert subgen.should_skip_file(f, LanguageCode.ENGLISH)

    r = client.post("/force", params={"file": f})
    assert r.status_code == 200
    assert r.json() == {"queued": True, "file": f, "task": "transcribe", "language": None}
    tasks = _tasks(q)
    assert [t["path"] for t in tasks] == [f]
    assert tasks[0]["force_language"] == LanguageCode.ENGLISH  # from the audio track metadata


def test_batch_skips_same_file(env, tmp_path):
    client, q = env
    _media(tmp_path / "movie.mkv")
    (tmp_path / "movie.eng.srt").write_text("existing")
    assert client.post("/batch", params={"directory": str(tmp_path)}).status_code == 200
    assert _tasks(q) == []


def test_ignores_subgen_skip_marker(env, tmp_path):
    client, q = env
    d = tmp_path / "skipme"
    d.mkdir()
    (d / ".subgen_skip").write_text("")
    f = _media(d / "ep.mkv")
    assert subgen._is_in_skipped_dir(f)
    assert client.post("/force", params={"file": f}).status_code == 200
    assert [t["path"] for t in _tasks(q)] == [f]


def test_missing_file_404(env, tmp_path):
    client, _ = env
    assert client.post("/force", params={"file": str(tmp_path / "nope.mkv")}).status_code == 404


def test_directory_400(env, tmp_path):
    client, _ = env
    assert client.post("/force", params={"file": str(tmp_path)}).status_code == 400


def test_empty_file_param_400(env):
    client, _ = env
    assert client.post("/force", params={"file": "  "}).status_code == 400


def test_bad_extension_400(env, tmp_path):
    client, q = env
    f = tmp_path / "notes.txt"
    f.write_text("hi")
    assert client.post("/force", params={"file": str(f)}).status_code == 400
    assert _tasks(q) == []


def test_bad_task_400(env, tmp_path):
    client, q = env
    f = _media(tmp_path / "movie.mkv")
    assert client.post("/force", params={"file": f, "task": "dub"}).status_code == 400
    assert _tasks(q) == []


def test_no_audio_422(env, tmp_path):
    client, q = env
    f = _media(tmp_path / "silent.mkv", audio=False)
    assert client.post("/force", params={"file": f}).status_code == 422
    assert _tasks(q) == []


def test_already_queued_409(env, tmp_path):
    client, q = env
    f = _media(tmp_path / "movie.mkv")
    assert client.post("/force", params={"file": f}).status_code == 200
    assert client.post("/force", params={"file": f}).status_code == 409
    assert len(_tasks(q)) == 1


def test_translate_task_recorded(env, tmp_path):
    client, q = env
    f = _media(tmp_path / "movie.mkv")
    r = client.post("/force", params={"file": f, "task": "translate"})
    assert r.status_code == 200 and r.json()["task"] == "translate"
    assert _tasks(q)[0]["transcribe_or_translate"] == "translate"


def test_force_language_recorded(env, tmp_path):
    client, q = env
    f = _media(tmp_path / "movie.mkv")
    r = client.post("/force", params={"file": f, "forceLanguage": "es"})
    assert r.status_code == 200 and r.json()["language"] == "es"
    assert _tasks(q)[0]["force_language"] == LanguageCode.SPANISH


def test_detect_path_not_skipped_after_detection(env, monkeypatch, tmp_path):
    """No language known + detection on: a detect task is queued, and the transcribe task
    built from it is not subject to skip rules (the worker never calls should_skip_file)."""
    client, q = env
    f = _media(tmp_path / "movie.mkv")
    (tmp_path / "movie.srt").write_text("existing")
    monkeypatch.setattr(subgen, "should_whisper_detect_audio_language", True)
    monkeypatch.setattr(subgen, "choose_transcribe_language", lambda *a, **k: LanguageCode.NONE)

    assert client.post("/force", params={"file": f}).status_code == 200
    detect = _tasks(q)[0]
    assert detect["type"] == "detect_language"

    monkeypatch.setattr(subgen, "start_model", lambda: None)
    monkeypatch.setattr(subgen, "delete_model", lambda: None)
    monkeypatch.setattr(subgen, "transcribe_backend", "whispercpp")
    monkeypatch.setattr(subgen, "extract_audio_segment_to_memory", lambda *a, **k: b"")
    monkeypatch.setattr(subgen, "detect_language_whispercpp", lambda wav: "fr")
    skip_calls = []
    monkeypatch.setattr(subgen, "should_skip_file", lambda *a, **k: skip_calls.append(a) or True)

    nxt = subgen.detect_language_task(detect["path"], original_task_data=detect)
    assert nxt["type"] == "transcribe"
    assert nxt["force_language"] == LanguageCode.FRENCH
    assert skip_calls == []
    q.mark_done(detect)  # as the worker does before queueing the follow-up
    assert q.put(nxt)
