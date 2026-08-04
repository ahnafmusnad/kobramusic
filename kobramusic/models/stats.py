"""Listening statistics models.

The database stores raw play events; these dataclasses are the aggregated
projections rendered on the home and statistics screens.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from kobramusic.utils.text import format_duration_long, pluralize


@dataclass(slots=True, frozen=True)
class TrackStat:
    """Aggregated play information for a single track."""

    track_id: int | None
    title: str
    artist: str
    album: str
    play_count: int
    total_seconds: float
    last_played_at: datetime | None = None

    @property
    def listening_text(self) -> str:
        return format_duration_long(self.total_seconds)

    @property
    def label(self) -> str:
        return f"{self.artist} — {self.title}"


@dataclass(slots=True, frozen=True)
class ArtistStat:
    """Aggregated play information for a single artist."""

    name: str
    play_count: int
    total_seconds: float
    track_count: int = 0

    @property
    def listening_text(self) -> str:
        return format_duration_long(self.total_seconds)


@dataclass(slots=True, frozen=True)
class AlbumStat:
    """Aggregated play information for a single album."""

    name: str
    artist: str
    play_count: int
    total_seconds: float

    @property
    def label(self) -> str:
        return f"{self.artist} — {self.name}"

    @property
    def listening_text(self) -> str:
        return format_duration_long(self.total_seconds)


@dataclass(slots=True, frozen=True)
class PeriodStat:
    """Listening totals for a bounded time window."""

    label: str
    start: date
    end: date
    play_count: int
    total_seconds: float
    unique_tracks: int = 0
    unique_artists: int = 0

    @property
    def listening_text(self) -> str:
        return format_duration_long(self.total_seconds)

    @property
    def average_per_day(self) -> float:
        days = max(1, (self.end - self.start).days + 1)
        return self.total_seconds / days

    @property
    def summary(self) -> str:
        return (
            f"{self.listening_text} · {pluralize(self.play_count, 'play')} · "
            f"{pluralize(self.unique_artists, 'artist')}"
        )


@dataclass(slots=True)
class DailyPoint:
    """One bar in the listening-activity chart."""

    day: date
    seconds: float
    plays: int

    @property
    def minutes(self) -> float:
        return self.seconds / 60.0


@dataclass(slots=True)
class ListeningStats:
    """Everything the statistics screen needs, computed in one pass."""

    total_plays: int = 0
    total_seconds: float = 0.0
    unique_tracks: int = 0
    unique_artists: int = 0
    unique_albums: int = 0
    first_play_at: datetime | None = None
    last_play_at: datetime | None = None

    top_tracks: list[TrackStat] = field(default_factory=list)
    top_artists: list[ArtistStat] = field(default_factory=list)
    top_albums: list[AlbumStat] = field(default_factory=list)

    today: PeriodStat | None = None
    week: PeriodStat | None = None
    month: PeriodStat | None = None
    year: PeriodStat | None = None

    daily_activity: list[DailyPoint] = field(default_factory=list)

    @property
    def total_listening_text(self) -> str:
        return format_duration_long(self.total_seconds)

    @property
    def average_track_seconds(self) -> float:
        return self.total_seconds / self.total_plays if self.total_plays else 0.0

    @property
    def listening_days(self) -> int:
        if not self.first_play_at or not self.last_play_at:
            return 0
        return max(1, (self.last_play_at.date() - self.first_play_at.date()).days + 1)

    @property
    def daily_average_seconds(self) -> float:
        days = self.listening_days
        return self.total_seconds / days if days else 0.0

    def peak_day(self) -> DailyPoint | None:
        return max(self.daily_activity, key=lambda p: p.seconds, default=None)

    def activity_window(self, days: int = 30) -> list[DailyPoint]:
        """Return a dense series for the last ``days`` days, filling gaps with zeros."""
        if not self.daily_activity:
            return []
        by_day = {point.day: point for point in self.daily_activity}
        end = max(by_day)
        return [
            by_day.get(end - timedelta(days=offset), DailyPoint(end - timedelta(days=offset), 0.0, 0))
            for offset in range(days - 1, -1, -1)
        ]

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_plays": self.total_plays,
            "total_seconds": self.total_seconds,
            "unique_tracks": self.unique_tracks,
            "unique_artists": self.unique_artists,
            "unique_albums": self.unique_albums,
            "first_play_at": self.first_play_at.isoformat() if self.first_play_at else None,
            "last_play_at": self.last_play_at.isoformat() if self.last_play_at else None,
        }
