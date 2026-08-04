"""Complex-script rendering for display strings.

Terminals vary in how they shape Indic/CJK/Devanagari scripts and, more
importantly, in how wide they paint the result.  A fixed-cell terminal that
cannot fuse a Bengali conjunct into one cell either overlaps glyphs or pads
each cluster — either way the string abandons the cell count ``rich`` assigned
it and the TUI columns drift.  To keep layout stable we romanise any
non-Latin script with :func:`unidecode` (``তুমি`` -> ``tumi``), which occupies
exactly one cell per ASCII letter in every terminal.  Pure Latin / accented
strings are untouched.
"""

from __future__ import annotations

import re

try:  # pragma: no cover - exercised differently under test / runtime
    from unidecode import unidecode as _unidecode
except ImportError:  # pragma: no cover
    _unidecode = lambda text: text  # noqa: E731 - graceful degradation

# Non-Latin scripts that only look reliable when the terminal can shape them.
# Deliberately excludes Latin-1/Latin Ext and legacy so accents and em-dashes
# are never romanised.
_NON_LATIN = re.compile(
    "["
    r"\u0370-\u03FF"  # Greek & Coptic
    r"\u0400-\u04FF"  # Cyrillic
    r"\u0530-\u058F"  # Armenian
    r"\u0590-\u05FF"  # Hebrew
    r"\u0600-\u06FF"  # Arabic
    r"\u0900-\u0DFF"  # Indic scripts (Devanagari .. Sinhala)
    r"\u0E00-\u0E7F"  # Thai
    r"\u10A0-\u10FF"  # Georgian
    r"\u1100-\u11FF"  # Hangul Jamo
    r"\u3040-\u30FF"  # Hiragana / Katakana
    r"\u3130-\u318F"  # Hangul compatibility
    r"\u3400-\u4DBF"  # CJK Unified Ideographs Ext-A
    r"\u4E00-\u9FFF"  # CJK Unified Ideographs
    r"\uAC00-\uD7AF"  # Hangul syllables
    r"\uF900-\uFAFF"  # CJK compatibility ideographs
    "]"
)

_TRANSLITERATE = False


def set_enabled(enabled: bool) -> None:
    """Globally enable/disable romanisation of non-Latin display text."""
    global _TRANSLITERATE
    _TRANSLITERATE = bool(enabled)


def enabled() -> bool:
    """Whether transliteration is currently active."""
    return _TRANSLITERATE


def display(text: str) -> str:
    """Return *text* romanised if the mode is on and it needs it, else unchanged.

    The fast path returns the input untouched for pure-Latin strings so the
    regular-expression scan is skipped entirely.
    """
    if not _TRANSLITERATE or not text or not _NON_LATIN.search(text):
        return text
    return _unidecode(text)


__all__ = ["display", "enabled", "set_enabled"]
