import json
import os

from rpl_activities.src.shared.mistake_matcher import MistakeMatcher
from shared.enums import LanguageWithVersion


def test_bundled_patterns_load_from_any_working_directory(tmp_path, monkeypatch):
    # The path used to be relative to the working directory, which is / in the API image.
    monkeypatch.chdir(tmp_path)
    assert MistakeMatcher().patterns


def test_every_bundled_pattern_uses_a_language_label_the_api_stores():
    # A pattern labelled with anything else (it was python_3.12 in the dev seed) never matches.
    labels = {language.value for language in LanguageWithVersion}
    for pattern in MistakeMatcher().patterns:
        assert pattern["language"] in labels, pattern


def test_both_python_labels_get_the_indentation_hint():
    matcher = MistakeMatcher()
    for label in ("python_3.7", "python_3.10"):
        hints = matcher.match(language=label, output="IndentationError: unexpected indent")
        assert hints, label
