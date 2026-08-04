"""Tests for complex-script display transliteration."""

from __future__ import annotations

import pytest

from kobramusic.utils import scripts


@pytest.fixture(autouse=True)
def _reset_mode() -> None:
    scripts.set_enabled(False)
    yield
    scripts.set_enabled(False)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("তুমি হীনা গান", "tumi hiinaa gaan"),
        ("गाना तुम हो", "gaanaa tum ho"),
        ("স্বপ্ন", "sbpn"),
        ("東京タワー", "Dong Jing tawa-"),
        ("Надежда", "Nadezhda"),
    ],
)
def test_transliterates_complex_scripts(raw: str, expected: str) -> None:
    scripts.set_enabled(True)
    assert scripts.display(raw) == expected


def test_disabled_mode_passes_text_through() -> None:
    raw = "তুমি হীনা গান"
    assert scripts.display(raw) == raw


def test_latin_and_accents_untouched_when_enabled() -> None:
    scripts.set_enabled(True)
    for text in ("Hello, world!", "Björk – Army of Me", "Los Ángeles", "", "  "):  # noqa: RUF001
        assert scripts.display(text) == text


def test_em_dash_and_middle_dot_do_not_trigger() -> None:
    scripts.set_enabled(True)
    assert scripts.display("A. R. Rahman · Jodhaa Akbar") == "A. R. Rahman · Jodhaa Akbar"


def test_enabled_flag() -> None:
    assert scripts.enabled() is False
    scripts.set_enabled(True)
    assert scripts.enabled() is True