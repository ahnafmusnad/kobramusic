"""Search result models.

A :class:`SearchResult` is a *lightweight, uniform* description of something the
user can act on — a local track, a YouTube video, an album, an artist, a
playlist or a podcast episode.  Converting a result into a playable
:class:`~kobramusic.models.track.Track` is deliberately a separate, possibly
async step, because remote results often need a second network round-trip.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum, unique
from pathlib import Path
from typing import Any

from kobramusic.models.enums import TrackSource
from kobramusic.models.track import Track
from kobramusic.utils.text import format_count, format_duration, format_relative_time


@unique
class SearchResultKind(StrEnum):
    TRACK = "track"
    VIDEO = "video"
    ALBUM = "album"
    ARTIST = "artist"
    PLAYLIST = "playlist"
    PODCAST = "podcast"
    EPISODE = "episode"
    CHANNEL = "channel"
    URL = "url"

    @property
    def icon(self) -> str:
        return {
            "track": "♪",
            "video": "▶",
            "album": "💿",
            "artist": "🎤",
            "playlist": "≡",
            "podcast": "🎙",
            "episode": "🎙",
            "channel": "📺",
            "url": "🔗",
        }[self.value]

    @property
    def is_container(self) -> bool:
        """Containers expand into multiple tracks instead of playing directly."""
        return self in {
            SearchResultKind.ALBUM,
            SearchResultKind.ARTIST,
            SearchResultKind.PLAYLIST,
            SearchResultKind.CHANNEL,
            SearchResultKind.PODCAST,
        }


@dataclass(slots=True)
class SearchResult:
    """A single row in the unified search view."""

    kind: SearchResultKind
    source: TrackSource
    title: str
    identifier: str
    subtitle: str = ""
    uploader: str | None = None
    duration: float | None = None
    upload_date: datetime | None = None
    view_count: int | None = None
    thumbnail_url: str | None = None
    url: str | None = None
    is_live: bool = False
    is_verified: bool = False
    item_count: int | None = None
    score: float = 0.0
    highlight_positions: tuple[int, ...] = field(default_factory=tuple)
    track: Track | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    # ------------------------------------------------------------ rendering --
    @property
    def duration_text(self) -> str:
        if self.is_live:
            return "LIVE"
        if self.kind.is_container and self.item_count is not None:
            return f"{self.item_count} items"
        return format_duration(self.duration)

    @property
    def views_text(self) -> str:
        return f"{format_count(self.view_count)} views" if self.view_count else ""

    @property
    def date_text(self) -> str:
        return format_relative_time(self.upload_date) if self.upload_date else ""

    @property
    def badges(self) -> tuple[str, ...]:
        badges: list[str] = []
        if self.is_live:
            badges.append("LIVE")
        if self.is_verified:
            badges.append("✔")
        if self.source is TrackSource.LOCAL:
            badges.append("LOCAL")
        return tuple(badges)

    @property
    def detail_line(self) -> str:
        pieces = [p for p in (self.uploader or self.subtitle, self.views_text, self.date_text) if p]
        return " · ".join(pieces)

    # ------------------------------------------------------------ conversion --
    def to_track(self) -> Track:
        """Convert to a playable track.

        Local results carry their fully-populated :class:`Track`; remote results
        are converted into a stub that the player resolves on demand.
        """
        if self.track is not None:
            return self.track
        if self.kind.is_container:
            raise ValueError(f"{self.kind.value} results must be expanded, not played directly")
        return Track(
            source=self.source,
            remote_id=self.identifier if self.source.is_remote else None,
            path=Path(self.identifier) if self.source is TrackSource.LOCAL else None,
            url=self.url,
            title=self.title,
            artist=self.uploader or "Unknown Artist",
            album=self.extra.get("album") or "YouTube",
            duration=self.duration,
            uploader=self.uploader,
            upload_date=self.upload_date,
            view_count=self.view_count,
            thumbnail_url=self.thumbnail_url,
            is_live=self.is_live,
            is_verified=self.is_verified,
        )

    @classmethod
    def from_track(cls, track: Track, *, score: float = 0.0) -> SearchResult:
        return cls(
            kind=SearchResultKind.TRACK if track.is_local else SearchResultKind.VIDEO,
            source=track.source,
            title=track.display_title,
            identifier=str(track.path) if track.path else (track.remote_id or track.uid),
            subtitle=track.album,
            uploader=track.display_artist,
            duration=track.duration,
            upload_date=track.upload_date,
            view_count=track.view_count,
            thumbnail_url=track.thumbnail_url,
            url=track.url,
            is_live=track.is_live,
            is_verified=track.is_verified,
            score=score,
            track=track,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind.value,
            "source": self.source.value,
            "title": self.title,
            "identifier": self.identifier,
            "subtitle": self.subtitle,
            "uploader": self.uploader,
            "duration": self.duration,
            "upload_date": self.upload_date.isoformat() if self.upload_date else None,
            "view_count": self.view_count,
            "thumbnail_url": self.thumbnail_url,
            "url": self.url,
            "is_live": self.is_live,
            "is_verified": self.is_verified,
            "item_count": self.item_count,
            "extra": self.extra,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SearchResult:
        raw_date = data.get("upload_date")
        upload_date: datetime | None = None
        if raw_date:
            try:
                upload_date = datetime.fromisoformat(raw_date)
            except (TypeError, ValueError):
                upload_date = None
        return cls(
            kind=SearchResultKind(data.get("kind", SearchResultKind.VIDEO.value)),
            source=TrackSource(data.get("source", TrackSource.YOUTUBE.value)),
            title=data.get("title", ""),
            identifier=data.get("identifier", ""),
            subtitle=data.get("subtitle", ""),
            uploader=data.get("uploader"),
            duration=data.get("duration"),
            upload_date=upload_date,
            view_count=data.get("view_count"),
            thumbnail_url=data.get("thumbnail_url"),
            url=data.get("url"),
            is_live=bool(data.get("is_live", False)),
            is_verified=bool(data.get("is_verified", False)),
            item_count=data.get("item_count"),
            extra=data.get("extra") or {},
        )


@dataclass(slots=True)
class SearchResponse:
    """A grouped set of results returned by the search service."""

    query: str
    results: list[SearchResult] = field(default_factory=list)
    truncated: bool = False
    elapsed: float = 0.0
    errors: list[str] = field(default_factory=list)
    from_cache: bool = False

    @property
    def is_empty(self) -> bool:
        return not self.results

    def by_kind(self) -> dict[SearchResultKind, list[SearchResult]]:
        grouped: dict[SearchResultKind, list[SearchResult]] = {}
        for result in self.results:
            grouped.setdefault(result.kind, []).append(result)
        return grouped

    def merge(self, other: SearchResponse) -> SearchResponse:
        """Combine two responses, keeping the highest score per identifier."""
        merged: dict[str, SearchResult] = {}
        for result in [*self.results, *other.results]:
            key = f"{result.source.value}:{result.identifier}"
            existing = merged.get(key)
            if existing is None or result.score > existing.score:
                merged[key] = result
        ordered = sorted(merged.values(), key=lambda r: -r.score)
        return SearchResponse(
            query=self.query or other.query,
            results=ordered,
            truncated=self.truncated or other.truncated,
            elapsed=max(self.elapsed, other.elapsed),
            errors=[*self.errors, *other.errors],
            from_cache=self.from_cache and other.from_cache,
        )
