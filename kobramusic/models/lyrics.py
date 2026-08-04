"""Lyrics models with LRC parsing and rendering.

Supports the common LRC dialects: simple ``[mm:ss.xx]`` timestamps, multiple
timestamps per line, ID tags (``[ar:]``, ``[ti:]``, ``[offset:]``) and plain
unsynchronised text.
"""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass, field
from typing import Any, Final

_TIMESTAMP_RE: Final = re.compile(r"\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]")
_ID_TAG_RE: Final = re.compile(r"^\[([a-zA-Z#]+):\s*(.*?)\s*\]$")


@dataclass(slots=True, frozen=True)
class LyricsLine:
    """One line of lyrics, optionally anchored to a timestamp."""

    text: str
    time: float | None = None

    @property
    def is_synced(self) -> bool:
        return self.time is not None

    @property
    def is_blank(self) -> bool:
        return not self.text.strip()

    def timestamp_text(self) -> str:
        if self.time is None:
            return ""
        minutes, seconds = divmod(self.time, 60)
        return f"[{int(minutes):02d}:{seconds:05.2f}]"


@dataclass(slots=True)
class Lyrics:
    """A parsed lyrics document."""

    lines: list[LyricsLine] = field(default_factory=list)
    title: str | None = None
    artist: str | None = None
    album: str | None = None
    author: str | None = None
    offset: float = 0.0
    source: str = "unknown"
    raw: str | None = None

    #: Cached ascending list of timestamps, for O(log n) lookups.
    _times: list[float] = field(default_factory=list, repr=False)

    def __post_init__(self) -> None:
        self._reindex()

    def _reindex(self) -> None:
        self._times = [line.time for line in self.lines if line.time is not None]
        self._times.sort()

    # ------------------------------------------------------------ properties --
    @property
    def is_synced(self) -> bool:
        return bool(self._times)

    @property
    def is_empty(self) -> bool:
        return not any(not line.is_blank for line in self.lines)

    @property
    def duration(self) -> float | None:
        return self._times[-1] if self._times else None

    def plain_text(self) -> str:
        return "\n".join(line.text for line in self.lines)

    # -------------------------------------------------------------- queries --
    def index_at(self, position: float) -> int:
        """Return the index of the line active at ``position`` seconds.

        Returns ``-1`` before the first timestamped line.  Uses binary search so
        it is cheap enough to call on every UI tick.
        """
        if not self.is_synced:
            return -1
        target = position - self.offset
        slot = bisect.bisect_right(self._times, target) - 1
        if slot < 0:
            return -1
        active_time = self._times[slot]
        for index, line in enumerate(self.lines):
            if line.time is not None and abs(line.time - active_time) < 1e-6:
                return index
        return -1

    def line_at(self, position: float) -> LyricsLine | None:
        index = self.index_at(position)
        return self.lines[index] if index >= 0 else None

    def window(self, position: float, *, before: int = 4, after: int = 6) -> list[tuple[int, LyricsLine]]:
        """Return ``(index, line)`` pairs around the currently active line."""
        current = self.index_at(position)
        if current < 0:
            current = 0
        start = max(0, current - before)
        end = min(len(self.lines), current + after + 1)
        return [(i, self.lines[i]) for i in range(start, end)]

    def seek_target(self, index: int) -> float | None:
        """Playback position that starts line ``index`` (for click-to-seek)."""
        if 0 <= index < len(self.lines):
            line = self.lines[index]
            if line.time is not None:
                return max(0.0, line.time + self.offset)
        return None

    # ------------------------------------------------------------- mutation --
    def shift(self, delta: float) -> None:
        """Adjust global timing by ``delta`` seconds (positive = later)."""
        self.offset += delta

    def set_line(self, index: int, text: str) -> bool:
        if not 0 <= index < len(self.lines):
            return False
        self.lines[index] = LyricsLine(text=text, time=self.lines[index].time)
        return True

    # -------------------------------------------------------------- parsing --
    @classmethod
    def parse(cls, content: str, *, source: str = "file") -> Lyrics:
        """Parse LRC or plain-text lyrics."""
        lyrics = cls(source=source, raw=content)
        lines: list[LyricsLine] = []

        for raw_line in content.splitlines():
            stripped = raw_line.strip()
            if not stripped:
                lines.append(LyricsLine(text=""))
                continue

            timestamps = list(_TIMESTAMP_RE.finditer(stripped))
            if not timestamps:
                id_tag = _ID_TAG_RE.match(stripped)
                if id_tag:
                    lyrics._apply_id_tag(id_tag.group(1).lower(), id_tag.group(2))
                    continue
                lines.append(LyricsLine(text=stripped))
                continue

            text = _TIMESTAMP_RE.sub("", stripped).strip()
            for match in timestamps:
                minutes = int(match.group(1))
                seconds = int(match.group(2))
                fraction_raw = match.group(3) or "0"
                fraction = int(fraction_raw) / (10 ** len(fraction_raw))
                lines.append(LyricsLine(text=text, time=minutes * 60 + seconds + fraction))

        lines.sort(key=lambda item: (item.time is None, item.time or 0.0))
        lyrics.lines = lines
        lyrics._reindex()
        return lyrics

    def _apply_id_tag(self, key: str, value: str) -> None:
        match key:
            case "ti":
                self.title = value
            case "ar":
                self.artist = value
            case "al":
                self.album = value
            case "by":
                self.author = value
            case "offset":
                try:
                    # LRC offsets are milliseconds, positive means "earlier".
                    self.offset = -int(value) / 1000.0
                except ValueError:
                    pass

    def to_lrc(self) -> str:
        """Serialise back to an LRC document, preserving metadata tags."""
        out: list[str] = []
        if self.title:
            out.append(f"[ti:{self.title}]")
        if self.artist:
            out.append(f"[ar:{self.artist}]")
        if self.album:
            out.append(f"[al:{self.album}]")
        if self.author:
            out.append(f"[by:{self.author}]")
        if abs(self.offset) > 1e-6:
            out.append(f"[offset:{int(-self.offset * 1000)}]")
        for line in self.lines:
            if line.time is not None:
                out.append(f"{line.timestamp_text()}{line.text}")
            elif line.text:
                out.append(line.text)
            else:
                out.append("")
        return "\n".join(out) + "\n"

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "artist": self.artist,
            "album": self.album,
            "author": self.author,
            "offset": self.offset,
            "source": self.source,
            "lines": [{"text": line.text, "time": line.time} for line in self.lines],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Lyrics:
        lyrics = cls(
            title=data.get("title"),
            artist=data.get("artist"),
            album=data.get("album"),
            author=data.get("author"),
            offset=float(data.get("offset", 0.0) or 0.0),
            source=data.get("source", "cache"),
            lines=[
                LyricsLine(text=item.get("text", ""), time=item.get("time"))
                for item in data.get("lines", [])
            ],
        )
        lyrics._reindex()
        return lyrics

    @classmethod
    def empty(cls) -> Lyrics:
        return cls(lines=[], source="none")
