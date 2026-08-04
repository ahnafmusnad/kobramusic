"""LRC parsing and lyrics model tests."""

from __future__ import annotations

from kobramusic.models.lyrics import Lyrics

LRC = """[ti:Test Song]
[ar:Test Artist]
[offset:-500]
[00:01.50]First line
[00:05.00]Second line
[00:10.25]Third line
"""

PLAIN = """Just a plain
set of lyrics
without timestamps
"""


class TestParsing:
    def test_metadata(self):
        lyrics = Lyrics.parse(LRC)
        assert lyrics.title == "Test Song"
        assert lyrics.artist == "Test Artist"
        assert lyrics.offset == 0.5

    def test_lines(self):
        lyrics = Lyrics.parse(LRC)
        timed = [line for line in lyrics.lines if line.is_synced]
        assert len(timed) == 3
        assert timed[0].text == "First line"
        assert timed[0].time == 1.5

    def test_plain_text_is_unsynced(self):
        lyrics = Lyrics.parse(PLAIN)
        assert lyrics.is_synced is False
        assert lyrics.is_empty is False
        assert len(lyrics.lines) == 3

    def test_multiple_timestamps_expand(self):
        lyrics = Lyrics.parse("[00:01.00][00:30.00]Chorus")
        assert len([line for line in lyrics.lines if line.is_synced]) == 2

    def test_empty_document(self):
        assert Lyrics.parse("").is_empty is True
        assert Lyrics.empty().is_empty is True


class TestLookup:
    def test_index_at(self):
        lyrics = Lyrics.parse(LRC)
        lyrics.offset = 0.0
        assert lyrics.index_at(0.5) == -1
        assert lyrics.index_at(2.0) == 0
        assert lyrics.index_at(6.0) == 1
        assert lyrics.index_at(60.0) == 2

    def test_line_at(self):
        lyrics = Lyrics.parse(LRC)
        lyrics.offset = 0.0
        assert lyrics.line_at(6.0).text == "Second line"

    def test_window_is_bounded(self):
        lyrics = Lyrics.parse(LRC)
        lyrics.offset = 0.0
        window = lyrics.window(6.0, before=1, after=1)
        assert 1 <= len(window) <= 3

    def test_seek_target(self):
        lyrics = Lyrics.parse(LRC)
        lyrics.offset = 0.0
        assert lyrics.seek_target(1) == 5.0

    def test_duration(self):
        lyrics = Lyrics.parse(LRC)
        assert lyrics.duration == 10.25


class TestMutation:
    def test_shift(self):
        lyrics = Lyrics.parse(LRC)
        before = lyrics.offset
        lyrics.shift(1.5)
        assert lyrics.offset == before + 1.5

    def test_set_line(self):
        lyrics = Lyrics.parse(LRC)
        assert lyrics.set_line(0, "Changed") is True
        assert lyrics.lines[0].text == "Changed"
        assert lyrics.set_line(999, "nope") is False


class TestSerialisation:
    def test_to_lrc_roundtrip(self):
        lyrics = Lyrics.parse(LRC)
        document = lyrics.to_lrc()
        assert "[ti:Test Song]" in document
        assert "[00:01.50]First line" in document

        restored = Lyrics.parse(document)
        assert restored.title == "Test Song"
        assert restored.is_synced is True

    def test_dict_roundtrip(self):
        lyrics = Lyrics.parse(LRC)
        restored = Lyrics.from_dict(lyrics.to_dict())
        assert restored.artist == "Test Artist"
        assert len(restored.lines) == len(lyrics.lines)
