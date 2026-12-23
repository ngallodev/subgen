"""The external-subtitle matcher must only count sidecars that belong to the video stem.

A bare startswith() lets "episode2.eng.srt" count as coverage for "episode.mkv", and a
prefix match can't tell "batman returns.en.srt" from a subtitle of "batman.mkv". The
subtitle stem has to be the video stem, or the video stem followed by a separator and a
known tag (a language, a marker subgen writes, or a model name).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import pytest

import subgen
from language_code import LanguageCode
from subgen import has_external_subtitle_in_language


def _make(tmp_path, video_name, *sidecars):
    video = tmp_path / video_name
    video.touch()
    for name in sidecars:
        (tmp_path / name).touch()
    return str(video)


def _english(video):
    return has_external_subtitle_in_language(video, LanguageCode.ENGLISH)


def test_common_prefix_title_does_not_count(tmp_path):
    video = _make(tmp_path, "episode.mkv", "episode2.eng.srt")
    assert _english(video) is False


@pytest.mark.parametrize("video_name, sidecar", [
    ("batman.mkv", "batman returns.en.srt"),
    ("batman.mkv", "batman 2.eng.srt"),
    ("batman.mkv", "batman.returns.en.srt"),
    ("batman begins.mkv", "batman.en.srt"),
    ("episode.mkv", "episode 2.eng.srt"),
    ("episode.mkv", "episode.2.en.srt"),
])
def test_a_longer_title_sharing_the_stem_does_not_count(tmp_path, video_name, sidecar):
    assert _english(_make(tmp_path, video_name, sidecar)) is False


def test_the_longer_title_counts_for_itself(tmp_path):
    video = _make(tmp_path, "batman returns.mkv", "batman returns.en.srt")
    assert _english(video) is True


def test_exact_stem_still_counts(tmp_path):
    video = _make(tmp_path, "episode.mkv", "episode.eng.srt")
    assert _english(video) is True


def test_dotted_stem_still_counts(tmp_path):
    video = _make(tmp_path, "Movie.2020.mkv", "Movie.2020.en.srt")
    assert _english(video) is True


def test_prefix_sharing_a_dotted_stem_does_not_count(tmp_path):
    video = _make(tmp_path, "Movie.2020.mkv", "Movie.20201.en.srt")
    assert _english(video) is False


@pytest.mark.parametrize("sidecar", [
    "episode-en.srt",
    "episode_en.srt",
    "episode en.srt",
    "episode English.srt",
])
def test_separator_styles_count(tmp_path, sidecar):
    assert _english(_make(tmp_path, "episode.mkv", sidecar)) is True


def test_trailing_space_in_the_video_stem_is_ignored(tmp_path):
    video = _make(tmp_path, "episode .mkv", "episode.en.srt")
    assert _english(video) is True


@pytest.mark.parametrize("sidecar", [
    "episode.subgen.small.en.srt",  # how subgen itself names its output
    "episode.subgen.medium.EN.srt",
    "episode.small.en.srt",         # model tag without the subgen marker
    "episode.large-v3.en.srt",
    "episode.Small.en.srt",         # model names ignore case
])
def test_subgen_and_model_tags_count(tmp_path, sidecar):
    assert _english(_make(tmp_path, "episode.mkv", sidecar)) is True


def test_unknown_tag_after_the_stem_does_not_count(tmp_path):
    video = _make(tmp_path, "episode.mkv", "episode.1080p.en.srt")
    assert _english(video) is False


def test_extra_tag_from_config_counts(tmp_path, monkeypatch):
    monkeypatch.setattr(subgen, "extra_subtitle_tags", ["(sub-english).xyz"])
    video = _make(tmp_path, "episode.mkv", "episode(sub-english).xyz.en.srt")
    assert _english(video) is True


def test_extra_tag_alone_marks_the_sidecar_as_a_subtitle(tmp_path, monkeypatch):
    monkeypatch.setattr(subgen, "extra_subtitle_tags", ["(sub-english).xyz"])
    video = _make(tmp_path, "episode.mkv", "episode(sub-english).xyz.srt")
    assert has_external_subtitle_in_language(video, LanguageCode.NONE) is True


def test_unconfigured_extra_tag_does_not_count(tmp_path):
    video = _make(tmp_path, "episode.mkv", "episode(sub-english).xyz.en.srt")
    assert _english(video) is False
