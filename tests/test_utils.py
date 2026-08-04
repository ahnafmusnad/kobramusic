"""Tests for the utility layer."""

from __future__ import annotations

from kobramusic.utils.fuzzy import fuzzy_filter, fuzzy_score
from kobramusic.utils.text import (
    ellipsize,
    format_bytes,
    format_count,
    format_duration,
    natural_key,
    parse_duration,
    sanitize_filename,
    slugify,
    truncate_middle,
)


class TestDuration:
    def test_none_and_negative(self):
        assert format_duration(None) == "--:--"
        assert format_duration(-5) == "--:--"

    def test_minutes_and_hours(self):
        assert format_duration(65) == "1:05"
        assert format_duration(3661) == "1:01:01"
        assert format_duration(59, always_hours=True) == "0:00:59"

    def test_roundtrip(self):
        assert parse_duration("1:05") == 65.0
        assert parse_duration("01:02:03") == 3723.0
        assert parse_duration("") is None


class TestFormatting:
    def test_bytes(self):
        assert format_bytes(0) == "0 B"
        assert format_bytes(1536).startswith("1.5")
        assert format_bytes(None) == "—"

    def test_counts(self):
        assert format_count(999) == "999"
        assert format_count(1500) == "1.5K"
        assert format_count(2_400_000).endswith("M")

    def test_ellipsize(self):
        assert ellipsize("hello world", 8) == "hello w…"
        assert ellipsize("short", 20) == "short"

    def test_truncate_middle(self):
        result = truncate_middle("/very/long/path/to/a/file.mp3", 16)
        assert "…" in result
        assert len(result) <= 16

    def test_indic_width_matches_renderer(self):
        """Bangla/Devanagari must measure the same way the UI renderer does."""
        from rich.cells import cell_len

        from kobramusic.utils.text import display_width

        for sample in ("তুমি হীনা গান", "तुम हो गाना", "অসমীয়া গীত"):
            assert display_width(sample) == cell_len(sample)

    def test_ellipsize_keeps_indic_syllables_whole(self):
        """Cell-accurate truncation keeps a Bangla syllable intact (base + mark)."""
        from kobramusic.utils.text import display_width

        title = "আমার মনের ভেতর যে গানটা"
        width = display_width(title) - 1
        truncated = ellipsize(title, width)
        assert truncated.endswith("…")
        # Zero-width vowel signs (া ি ী ূ ে...) never consume budget, so every
        # base consonant we keep carries its attached vowel sign.
        assert display_width(truncated) <= width
        assert display_width(truncated) > width - 2


class TestNormalisation:
    def test_slugify_strips_diacritics(self):
        assert slugify("Björk – Army of Me") == "bjork-army-of-me"

    def test_natural_sort(self):
        names = ["track10", "track2", "track1"]
        assert sorted(names, key=natural_key) == ["track1", "track2", "track10"]

    def test_sanitize_filename(self):
        assert "/" not in sanitize_filename("AC/DC - Thunderstruck")
        assert sanitize_filename("   ") == "untitled"
        assert sanitize_filename("CON").upper() != "CON"


class TestFuzzy:
    def test_empty_query_matches(self):
        assert fuzzy_score("", "anything").score == 1

    def test_subsequence_matches(self):
        assert fuzzy_score("abc", "alpha bravo charlie").score > 0

    def test_non_match(self):
        assert fuzzy_score("zzz", "alpha bravo").score == 0

    def test_prefix_outranks_scatter(self):
        prefix = fuzzy_score("adele", "Adele").score
        scatter = fuzzy_score("adele", "A Dark Eerie Lonely Evening").score
        assert prefix > scatter

    def test_filter_orders_by_score(self):
        items = ["Bohemian Rhapsody", "Rhapsody in Blue", "Boh"]
        ranked = fuzzy_filter("boh", items, key=lambda s: s)
        assert ranked[0][0] == "Boh"
