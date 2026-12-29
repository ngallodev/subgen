"""The explorer's simulator (docs/explorer/assets/checks.js) must agree with subgen.py.

Opt in with SUBGEN_EXPLORER_TESTS=1 (python tools/build_explorer.py --test does). It needs node and ffmpeg.

Every scenario runs twice on the same inputs:
  * Python: real media made with ffmpeg (language-tagged audio, subtitle streams with language tags and forced
    disposition) and real sidecar files in a temp folder, sent through the real admission path gen_subtitles_queue()
    with the workers held. Only the module settings are changed (monkeypatch). Nothing in subgen.py is patched:
    the outcome is read from task_queue and the skip message from the log.
  * JavaScript: the same scenario through checks.js under node.
The outcome, the deciding step and the message must match, and both must match what the scenario says it exercises.
A scenario whose steps have a JS fingerprint that no longer matches the code is skipped, with the reason.
"""
import importlib
import json
import logging
import os
import queue
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

if os.environ.get("SUBGEN_EXPLORER_TESTS") != "1":
    pytest.skip("explorer tests are opt-in: set SUBGEN_EXPLORER_TESTS=1 (python tools/build_explorer.py --test)", allow_module_level=True)
if not shutil.which("node"):
    pytest.skip("node is not installed", allow_module_level=True)
if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
    pytest.skip("ffmpeg/ffprobe not available", allow_module_level=True)


def _import_real(name):
    """Import the real package that conftest replaces with MagicMock, without leaving it in sys.modules."""
    def family():
        return [k for k in sys.modules if k == name or k.startswith(name + ".")]

    saved = {k: sys.modules.pop(k) for k in family()}
    try:
        return importlib.import_module(name)
    except ImportError:
        return None
    finally:
        for k in family():
            del sys.modules[k]
        sys.modules.update(saved)


real_ffmpeg = _import_real("ffmpeg")
if real_ffmpeg is None:
    pytest.skip("real ffmpeg-python not installed", allow_module_level=True)

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import subgen  # noqa: E402
from explorer import extract, validate  # noqa: E402
from language_code import LanguageCode  # noqa: E402

CHECKS_JS = ROOT / "docs" / "explorer" / "assets" / "checks.js"
RUNNER = ROOT / "tests" / "explorer_checks_runner.js"

# Every setting the model reads, at the value the scenarios start from. Both sides get these values explicitly.
BASE = {
    "TRANSCRIBE_OR_TRANSLATE": "transcribe", "LRC_FOR_AUDIO_FILES": True, "SKIP_UNKNOWN_LANGUAGE": False,
    "SKIP_IF_NO_LANGUAGE_BUT_SUBTITLES_EXIST": False, "LIMIT_TO_PREFERRED_AUDIO_LANGUAGE": False,
    "PREFERRED_AUDIO_LANGUAGES": "eng", "SKIP_IF_AUDIO_LANGUAGES": "", "SKIP_IF_TARGET_SUBTITLES_EXIST": True,
    "SUBTITLE_LANGUAGE_NAME": "", "SKIP_ONLY_SUBGEN_SUBTITLES": False, "IGNORE_FORCED_SUBTITLES": True,
    "SKIP_IF_INTERNAL_SUBTITLES_LANGUAGE": "", "SKIP_SUBTITLE_LANGUAGES": "", "SKIP_IF_EXTERNAL_SUBTITLES_EXIST": False,
    "SHOW_IN_SUBNAME_SUBGEN": True, "SHOW_IN_SUBNAME_MODEL": True, "WHISPER_MODEL": "medium",
    "SUBTITLE_LANGUAGE_NAMING_TYPE": "ISO_639_2_B", "FORCE_DETECTED_LANGUAGE_TO": "",
    "SHOULD_WHISPER_DETECT_AUDIO_LANGUAGE": False,
}


def _langs(value):
    return [LanguageCode.from_string(c) for c in value.split("|")]


# env-style value -> the module global that holds it
APPLY = {
    "TRANSCRIBE_OR_TRANSLATE": ("transcribe_or_translate", lambda v: v.lower()),
    "LRC_FOR_AUDIO_FILES": ("lrc_for_audio_files", bool),
    "SKIP_UNKNOWN_LANGUAGE": ("skip_unknown_language", bool),
    "SKIP_IF_NO_LANGUAGE_BUT_SUBTITLES_EXIST": ("skip_if_no_audio_language_but_subtitles_exist", bool),
    "LIMIT_TO_PREFERRED_AUDIO_LANGUAGE": ("limit_to_preferred_audio_languages", bool),
    "PREFERRED_AUDIO_LANGUAGES": ("preferred_audio_languages", _langs),
    "SKIP_IF_AUDIO_LANGUAGES": ("skip_audio_languages", lambda v: _langs(v) if v else []),
    "SKIP_IF_TARGET_SUBTITLES_EXIST": ("skip_if_target_subtitle_exists", bool),
    "SUBTITLE_LANGUAGE_NAME": ("subtitle_language_name", str),
    "SKIP_ONLY_SUBGEN_SUBTITLES": ("only_match_subgen_subtitles", bool),
    "IGNORE_FORCED_SUBTITLES": ("ignore_forced_subtitles", bool),
    "SKIP_IF_INTERNAL_SUBTITLES_LANGUAGE": ("skip_if_internal_sub_language", LanguageCode.from_string),
    "SKIP_SUBTITLE_LANGUAGES": ("skip_subtitle_languages", lambda v: _langs(v) if v else []),
    "SKIP_IF_EXTERNAL_SUBTITLES_EXIST": ("skip_if_external_sub_exists", bool),
    "SHOW_IN_SUBNAME_SUBGEN": ("show_in_subname_subgen", bool),
    "SHOW_IN_SUBNAME_MODEL": ("show_in_subname_model", bool),
    "WHISPER_MODEL": ("whisper_model", str),
    "SUBTITLE_LANGUAGE_NAMING_TYPE": ("subtitle_language_naming_type", str),
    "FORCE_DETECTED_LANGUAGE_TO": ("force_detected_language_to", LanguageCode.from_string),
    "SHOULD_WHISPER_DETECT_AUDIO_LANGUAGE": ("should_whisper_detect_audio_language", bool),
}

# the line each check logs when it skips -> the check that logged it (written out here, not taken from the model)
MESSAGE_TO_CHECK = [
    (r"LRC file already exists", "1"),
    (r"Audio language unknown and SKIP_UNKNOWN_LANGUAGE", "2"),
    (r"Audio language unknown but internal subtitles", "2"),
    (r"No preferred audio tracks found", "3a"),
    (r"Contains a skipped audio language", "3b"),
    (r"Subtitles already exist", "4"),
    (r"Generated subtitle '.*' already exists", "4"),
    (r"Internal subtitles in .* already exist", "5a"),
    (r"Contains a skipped subtitle language", "5b"),
    (r"External subtitles in .* already exist", "6"),
]

ENG = {"lang": "eng", "default": True}
UNK = {"lang": None, "default": True}


def sc(sid, expect, settings=None, ext=".mkv", audio=None, subs=None, sidecars=None, lrc=False, force="", queued=False,
       later=(), later_lrc=False):
    """expect = (outcome, deciding step): outcome is queued, queued-detect, skipped or rejected; the step is the
    skip check id (skipped) or the gate (rejected), or None."""
    env = dict(BASE)
    env.update(settings or {})
    return {
        "id": sid, "expect": list(expect), "settings": env, "force": force, "queued": queued,
        "file": {"name": "movie" + ext, "audio": [{"codec": "aac", **t} for t in (audio if audio is not None else [ENG])],
                 "subs": subs or [], "sidecars": sidecars or [], "lrc": lrc},
        "later": {"sidecars": list(later), "lrc": later_lrc} if (later or later_lrc) else None,
    }


Q = ("queued", None)
OFF = {"SKIP_IF_TARGET_SUBTITLES_EXIST": False}
SCENARIOS = [
    # nothing fires
    sc("base-queued", Q),
    # admission gates
    sc("gate-already-queued", ("rejected", "task_queue.is_active"), queued=True),
    sc("gate-not-media-extension", ("rejected", "has_audio"), ext=".txt"),
    sc("gate-no-audio-stream", ("rejected", "has_audio"), audio=[]),
    # 1: LRC for audio files
    sc("1-fires-audio-file-with-lrc", ("skipped", "1"), ext=".mka", lrc=True),
    sc("1-not-without-lrc", Q, ext=".mka"),
    sc("1-not-when-setting-off", Q, ext=".mka", lrc=True, settings={"LRC_FOR_AUDIO_FILES": False}),
    sc("1-not-for-video-file", Q, lrc=True),
    # 2: unknown audio language
    sc("2-fires-skip-unknown-language", ("skipped", "2"), audio=[UNK], settings={"SKIP_UNKNOWN_LANGUAGE": True}),
    sc("2-fires-unknown-but-subtitles-exist", ("skipped", "2"), audio=[UNK], subs=[{"lang": "deu", "forced": False}],
       settings={"SKIP_IF_NO_LANGUAGE_BUT_SUBTITLES_EXIST": True}),
    sc("2-not-unknown-without-subtitles", Q, audio=[UNK], settings={"SKIP_IF_NO_LANGUAGE_BUT_SUBTITLES_EXIST": True}),
    sc("2-not-unknown-only-forced-subtitle", Q, audio=[UNK], subs=[{"lang": "deu", "forced": True}],
       settings={"SKIP_IF_NO_LANGUAGE_BUT_SUBTITLES_EXIST": True}),
    sc("2-detect-language-job", ("queued-detect", None), audio=[UNK], settings={"SHOULD_WHISPER_DETECT_AUDIO_LANGUAGE": True}),
    # 3a / 3b: audio languages
    sc("3a-fires-no-preferred-track", ("skipped", "3a"), audio=[{"lang": "jpn", "default": True}],
       settings={"LIMIT_TO_PREFERRED_AUDIO_LANGUAGE": True}),
    sc("3a-not-preferred-track-present", Q, audio=[{"lang": "jpn", "default": True}, {"lang": "eng", "default": False}],
       settings={"LIMIT_TO_PREFERRED_AUDIO_LANGUAGE": True}),
    sc("3a-fires-unknown-audio", ("skipped", "3a"), audio=[UNK], settings={"LIMIT_TO_PREFERRED_AUDIO_LANGUAGE": True}),
    sc("3b-fires-skipped-audio-language", ("skipped", "3b"), audio=[{"lang": "jpn", "default": True}],
       settings={"SKIP_IF_AUDIO_LANGUAGES": "jpn"}),
    sc("3b-fires-on-second-track", ("skipped", "3b"), audio=[ENG, {"lang": "jpn", "default": False}],
       settings={"SKIP_IF_AUDIO_LANGUAGES": "jpn|fra"}),
    sc("3b-not-other-language", Q, settings={"SKIP_IF_AUDIO_LANGUAGES": "jpn|fra"}),
    # 4: a subtitle in the target language exists
    sc("4-fires-embedded", ("skipped", "4"), subs=[{"lang": "eng", "forced": False}]),
    sc("4-not-when-setting-off", Q, subs=[{"lang": "eng", "forced": False}], settings=OFF),
    sc("4-not-embedded-other-language", Q, subs=[{"lang": "fra", "forced": False}]),
    sc("4-not-embedded-forced-ignored", Q, subs=[{"lang": "eng", "forced": True}]),
    sc("4-fires-embedded-forced-counted", ("skipped", "4"), subs=[{"lang": "eng", "forced": True}],
       settings={"IGNORE_FORCED_SUBTITLES": False}),
    sc("4-fires-sidecar-iso-639-2", ("skipped", "4"), sidecars=["movie.eng.srt"]),
    sc("4-fires-sidecar-iso-639-1", ("skipped", "4"), sidecars=["movie.en.srt"]),
    sc("4-fires-sidecar-language-name", ("skipped", "4"), sidecars=["movie.English.srt"]),
    sc("4-not-sidecar-forced-name", Q, sidecars=["movie.eng.forced.srt"]),
    sc("4-not-sidecar-of-another-video", Q, sidecars=["movie2.eng.srt"]),
    sc("4-not-sidecar-wrong-extension", Q, sidecars=["movie.eng.txt"]),
    sc("4-fires-sidecar-in-subs-folder", ("skipped", "4"), sidecars=["Subs/movie.eng.srt"]),
    sc("4-not-sidecar-two-folders-down", Q, sidecars=["Subs/more/movie.eng.srt"]),
    sc("4-only-subgen-ignores-plain-sidecar", Q, sidecars=["movie.eng.srt"], settings={"SKIP_ONLY_SUBGEN_SUBTITLES": True}),
    sc("4-only-subgen-counts-subgen-sidecar", ("skipped", "4"), sidecars=["movie.subgen.eng.srt"],
       settings={"SKIP_ONLY_SUBGEN_SUBTITLES": True}),
    sc("4-only-subgen-ignores-embedded", Q, subs=[{"lang": "eng", "forced": False}], settings={"SKIP_ONLY_SUBGEN_SUBTITLES": True}),
    sc("4-fires-generated-name-exists", ("skipped", "4"), sidecars=["movie.subgen.medium.Dub1.srt"],
       settings={"SUBTITLE_LANGUAGE_NAME": "Dub1"}),
    sc("4-fires-custom-language-name", ("skipped", "4"), sidecars=["movie.fra.srt"], settings={"SUBTITLE_LANGUAGE_NAME": "French"}),
    sc("4-fires-unknown-audio-any-sidecar", ("skipped", "4"), audio=[UNK], sidecars=["movie.eng.srt"]),
    sc("4-not-unknown-audio-with-named-output", Q, audio=[UNK], sidecars=["movie.eng.srt"], settings={"SUBTITLE_LANGUAGE_NAME": "French"}),
    # language choice feeds check 4
    sc("lang-forced-by-request", ("skipped", "4"), sidecars=["movie.fra.srt"], force="fra"),
    sc("lang-force-detected-to", ("skipped", "4"), audio=[UNK], sidecars=["movie.fra.srt"], settings={"FORCE_DETECTED_LANGUAGE_TO": "fra"}),
    sc("lang-preferred-track", ("skipped", "4"), audio=[{"lang": "jpn", "default": True}, {"lang": "eng", "default": False}],
       sidecars=["movie.eng.srt"]),
    sc("lang-default-track", ("skipped", "4"), audio=[{"lang": "fra", "default": True}], sidecars=["movie.fra.srt"],
       settings={"PREFERRED_AUDIO_LANGUAGES": "jpn"}),
    sc("lang-translate-targets-english", ("skipped", "4"), audio=[{"lang": "jpn", "default": True}], sidecars=["movie.eng.srt"],
       settings={"TRANSCRIBE_OR_TRANSLATE": "translate"}),
    sc("lang-translate-ignores-source-language", Q, audio=[{"lang": "jpn", "default": True}], sidecars=["movie.jpn.srt"],
       settings={"TRANSCRIBE_OR_TRANSLATE": "translate"}),
    # 5a / 5b: embedded subtitle languages
    sc("5a-fires-internal-language", ("skipped", "5a"), subs=[{"lang": "fra", "forced": False}],
       settings={"SKIP_IF_INTERNAL_SUBTITLES_LANGUAGE": "fra"}),
    sc("5a-not-other-language", Q, subs=[{"lang": "deu", "forced": False}], settings={"SKIP_IF_INTERNAL_SUBTITLES_LANGUAGE": "fra"}),
    sc("5a-not-forced-ignored", Q, subs=[{"lang": "fra", "forced": True}], settings={"SKIP_IF_INTERNAL_SUBTITLES_LANGUAGE": "fra"}),
    sc("5b-fires-skipped-subtitle-language", ("skipped", "5b"), subs=[{"lang": "fra", "forced": False}],
       settings={"SKIP_SUBTITLE_LANGUAGES": "fra|deu"}),
    sc("5b-not-other-language", Q, subs=[{"lang": "spa", "forced": False}], settings={"SKIP_SUBTITLE_LANGUAGES": "fra|deu"}),
    sc("5b-not-forced-ignored", Q, subs=[{"lang": "fra", "forced": True}], settings={"SKIP_SUBTITLE_LANGUAGES": "fra"}),
    # 6: external subtitle in the named language
    sc("6-fires-external-named-language", ("skipped", "6"), sidecars=["movie.fra.srt"],
       settings={**OFF, "SKIP_IF_EXTERNAL_SUBTITLES_EXIST": True, "SUBTITLE_LANGUAGE_NAME": "French"}),
    sc("6-not-when-setting-off", Q, sidecars=["movie.fra.srt"], settings={**OFF, "SUBTITLE_LANGUAGE_NAME": "French"}),
    sc("6-not-without-valid-name", Q, sidecars=["movie.fra.srt"], settings={**OFF, "SKIP_IF_EXTERNAL_SUBTITLES_EXIST": True}),
    # the recheck when a worker takes the job off the queue
    sc("recheck-sidecar-appeared", Q, later=["movie.eng.srt"]),
    sc("recheck-nothing-appeared", Q, later=["movie.fra.srt"]),
    sc("recheck-off-when-setting-off", Q, later=["movie.eng.srt"], settings=OFF),
    sc("recheck-lrc-appeared", Q, ext=".mka", later_lrc=True),
    sc("recheck-translate-targets-english", Q, audio=[{"lang": "jpn", "default": True}], later=["movie.eng.srt"],
       settings={"TRANSCRIBE_OR_TRANSLATE": "translate"}),
]

assert len(SCENARIOS) >= 30 and len({s["id"] for s in SCENARIOS}) == len(SCENARIOS)


class HeldQueue(subgen.DeduplicatedQueue):
    """The real queue with the workers held: get() never hands out a job, so admitted jobs stay observable."""
    def get(self, block=True, timeout=None):
        time.sleep(0.05)
        raise queue.Empty


def _make_media(path, audio, subs):
    """Tiny mkv/audio file with language-tagged audio streams and subtitle streams (language tag, forced disposition)."""
    folder = path.parent
    srt = folder / ".stream.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:00,500\nhi\n")
    cmd = ["ffmpeg", "-v", "error", "-y"]
    is_audio_file = path.suffix == ".mka"
    if not is_audio_file:
        cmd += ["-f", "lavfi", "-i", "color=c=black:s=64x64:d=1"]
    for _ in audio:
        cmd += ["-f", "lavfi", "-i", "sine=d=1"]
    for _ in subs:
        cmd += ["-i", str(srt)]
    n = 0
    if not is_audio_file:
        cmd += ["-map", "0:v"]
        n = 1
    for i in range(len(audio)):
        cmd += ["-map", f"{n + i}:a"]
    n += len(audio)
    for i in range(len(subs)):
        cmd += ["-map", f"{n + i}:s"]
    for i, t in enumerate(audio):
        if t["lang"]:
            cmd += [f"-metadata:s:a:{i}", f"language={t['lang']}"]
        cmd += [f"-disposition:a:{i}", "default" if t["default"] else "0"]
    for i, t in enumerate(subs):
        if t["lang"]:
            cmd += [f"-metadata:s:s:{i}", f"language={t['lang']}"]
        cmd += [f"-disposition:s:{i}", "forced" if t["forced"] else "0"]
    if is_audio_file:
        cmd += ["-c:a", "aac"]
    else:
        cmd += ["-c:v", "mpeg4", "-c:a", "aac", "-c:s", "srt"]
    cmd += [str(path)]
    subprocess.run(cmd, check=True)
    srt.unlink()


def _touch(folder, name):
    p = folder / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("1\n00:00:00,000 --> 00:00:00,500\nhi\n")


def _checked_by(message):
    for pattern, check in MESSAGE_TO_CHECK:
        if re.search(pattern, message):
            return check
    return None


@pytest.fixture(scope="module")
def js_results():
    data = {k: v for k, v in extract.extract_all(ROOT).items() if k in ("languages", "literals")}
    payload = {"data": {"languages": data["languages"], **data["literals"]}, "scenarios": SCENARIOS}
    tmp = ROOT / ".explorer-parity-input.json"
    tmp.write_text(json.dumps(payload))
    try:
        run = subprocess.run(["node", str(RUNNER), str(CHECKS_JS), str(tmp)], capture_output=True, text=True, timeout=120)
    finally:
        tmp.unlink()
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


@pytest.fixture(scope="module")
def stale():
    """Steps of checks.js whose recorded fingerprint no longer matches the code."""
    code = validate.code_fingerprints(extract.extract_all(ROOT))
    js = validate.js_fingerprints(CHECKS_JS.read_text(encoding="utf-8"))
    return {k for k in set(code) | set(js) if code.get(k) != js.get(k)}


@pytest.fixture
def real_subgen(monkeypatch):
    monkeypatch.setattr(subgen, "ffmpeg", real_ffmpeg)
    subgen.probe_cache.configure("")
    yield
    subgen.probe_cache.configure("")


@pytest.mark.parametrize("scenario", SCENARIOS, ids=[s["id"] for s in SCENARIOS])
def test_simulator_matches_code(scenario, js_results, stale, real_subgen, monkeypatch, tmp_path, caplog):
    js = js_results[scenario["id"]]
    assert "error" not in js, js.get("error")
    behind = sorted(set(js["used"]) & stale)
    if behind:
        pytest.skip("checks.js may be out of date for " + ", ".join(behind) + " (fingerprint differs from the code)")

    f = scenario["file"]
    path = tmp_path / f["name"]
    if path.suffix == ".txt":
        path.write_text("not media")
    else:
        _make_media(path, f["audio"], f["subs"])
    for name in f["sidecars"]:
        _touch(tmp_path, name)
    if f["lrc"]:
        _touch(tmp_path, "movie.lrc")

    for name, value in scenario["settings"].items():
        attr, convert = APPLY[name]
        monkeypatch.setattr(subgen, attr, convert(value))
    held = HeldQueue()
    monkeypatch.setattr(subgen, "task_queue", held)
    if scenario["queued"]:
        assert held.put({"path": str(path), "type": "transcribe"})

    force = LanguageCode.from_string(scenario["force"]) if scenario["force"] else LanguageCode.NONE
    with caplog.at_level(logging.DEBUG):
        caplog.clear()
        queued = subgen.gen_subtitles_queue(str(path), "transcribe", force)
    records = [r.getMessage() for r in caplog.records]
    skip = [m for m in records if m.startswith("Skipping " + f["name"] + ":")]

    # what the real code did
    if queued:
        item = [i for i in held.queue][0][2]
        outcome, step, message = ("queued-detect" if item.get("type", "transcribe") == "detect_language" else "queued"), None, None
    elif skip:
        outcome, step, message = "skipped", _checked_by(skip[0]), skip[0]
    else:
        outcome, message = "rejected", None
        step = "task_queue.is_active" if any(m.startswith("Ignored:") for m in records) else "has_audio"
    assert skip == [] or len(skip) == 1, skip

    expect_outcome, expect_step = scenario["expect"]
    assert (outcome, step) == (expect_outcome, expect_step), "the scenario does not exercise what it says: " + json.dumps(records[-4:])

    # the simulator
    assert js["outcome"] == outcome
    assert (js["checkId"] if outcome == "skipped" else js["rejectedBy"]) == step
    assert js["message"] == message

    language = subgen.choose_transcribe_language(str(path), force)
    if outcome != "rejected":
        assert js["language"] == (language.iso_639_1 if language else None)

    # the recheck: only a job that was queued is rechecked, after the later files exist
    if outcome == "queued":
        later = scenario["later"] or {"sidecars": [], "lrc": False}
        for name in later["sidecars"]:
            _touch(tmp_path, name)
        if later["lrc"]:
            _touch(tmp_path, "movie.lrc")
        with caplog.at_level(logging.DEBUG):
            caplog.clear()
            skips = subgen._planned_subtitle_exists(str(path), language, scenario["settings"]["TRANSCRIBE_OR_TRANSLATE"].lower())
        recheck_message = next((r.getMessage() for r in caplog.records if r.getMessage().startswith("Skipping " + f["name"] + ":")), None)
        assert js["recheck"]["skips"] == skips
        if recheck_message is not None:
            assert js["recheck"]["message"] == recheck_message
