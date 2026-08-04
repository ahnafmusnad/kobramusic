"""Track, album and artist models.

:class:`Track` is the single unit of playback.  A local file and a YouTube
video are represented by the *same* class, differing only in
:attr:`Track.source` and which of ``path`` / ``remote_id`` is populated.  That
uniformity is what allows a single queue to mix both without special cases
anywhere downstream.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Self

from kobramusic.models.enums import TrackSource
from kobramusic.utils.text import (
    format_duration,
    normalize_for_search,
    sanitize_filename,
    sort_key_ignoring_articles,
)

UNKNOWN_ARTIST = "Unknown Artist"
UNKNOWN_ALBUM = "Unknown Album"
UNKNOWN_TITLE = "Unknown Title"


@dataclass(slots=True)
class TrackMetadata:
    """Technical properties extracted from the audio stream itself."""

    bitrate: int | None = None
    sample_rate: int | None = None
    channels: int | None = None
    codec: str | None = None
    bit_depth: int | None = None
    file_size: int | None = None
    lossless: bool = False
    replaygain_track_gain: float | None = None
    replaygain_track_peak: float | None = None

    def summary(self) -> str:
        """One-line technical description shown in the details pane."""
        parts: list[str] = []
        if self.codec:
            parts.append(self.codec.upper())
        if self.bitrate:
            parts.append(f"{self.bitrate} kbps")
        if self.sample_rate:
            parts.append(f"{self.sample_rate / 1000:g} kHz")
        if self.bit_depth:
            parts.append(f"{self.bit_depth}-bit")
        if self.channels:
            parts.append({1: "Mono", 2: "Stereo"}.get(self.channels, f"{self.channels}ch"))
        return " · ".join(parts) if parts else "—"

    def to_dict(self) -> dict[str, Any]:
        return {
            "bitrate": self.bitrate,
            "sample_rate": self.sample_rate,
            "channels": self.channels,
            "codec": self.codec,
            "bit_depth": self.bit_depth,
            "file_size": self.file_size,
            "lossless": self.lossless,
            "replaygain_track_gain": self.replaygain_track_gain,
            "replaygain_track_peak": self.replaygain_track_peak,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TrackMetadata:
        return cls(
            bitrate=data.get("bitrate"),
            sample_rate=data.get("sample_rate"),
            channels=data.get("channels"),
            codec=data.get("codec"),
            bit_depth=data.get("bit_depth"),
            file_size=data.get("file_size"),
            lossless=bool(data.get("lossless", False)),
            replaygain_track_gain=data.get("replaygain_track_gain"),
            replaygain_track_peak=data.get("replaygain_track_peak"),
        )


@dataclass(slots=True)
class Track:
    """A playable item.

    Identity
    --------
    ``id`` is the SQLite rowid and is ``None`` for tracks that only exist in
    memory (fresh search results, ad-hoc CLI playback).  :attr:`uid` provides a
    stable identifier in both cases and is what the queue stores.
    """

    # --- identity -------------------------------------------------------- #
    id: int | None = None
    source: TrackSource = TrackSource.LOCAL
    path: Path | None = None
    remote_id: str | None = None
    url: str | None = None

    # --- descriptive tags ------------------------------------------------- #
    title: str = UNKNOWN_TITLE
    artist: str = UNKNOWN_ARTIST
    album: str = UNKNOWN_ALBUM
    album_artist: str | None = None
    genre: str | None = None
    year: int | None = None
    track_number: int | None = None
    track_total: int | None = None
    disc_number: int | None = None
    disc_total: int | None = None
    composer: str | None = None
    comment: str | None = None

    # --- playback --------------------------------------------------------- #
    duration: float | None = None
    metadata: TrackMetadata = field(default_factory=TrackMetadata)

    # --- remote extras ---------------------------------------------------- #
    uploader: str | None = None
    uploader_id: str | None = None
    upload_date: datetime | None = None
    view_count: int | None = None
    like_count: int | None = None
    thumbnail_url: str | None = None
    is_live: bool = False
    is_verified: bool = False
    description: str | None = None

    # --- library state ---------------------------------------------------- #
    play_count: int = 0
    skip_count: int = 0
    rating: int = 0  # 0-5
    favorite: bool = False
    added_at: datetime | None = None
    last_played_at: datetime | None = None
    modified_at: datetime | None = None
    file_mtime: float | None = None

    # --- auxiliary assets -------------------------------------------------- #
    artwork_path: Path | None = None
    has_embedded_artwork: bool = False
    lyrics_path: Path | None = None
    bookmark: float | None = None

    # ------------------------------------------------------------------ ids --
    @property
    def uid(self) -> str:
        """Stable identity string, unique across sources.

        Local tracks key on their absolute path, remote tracks on their
        provider id.  In-memory-only tracks fall back to a hash of their tags,
        which keeps the queue de-duplication working for search results.
        """
        if self.source is TrackSource.LOCAL and self.path is not None:
            return f"local:{self.path}"
        if self.remote_id:
            return f"{self.source.value}:{self.remote_id}"
        if self.url:
            return f"url:{self.url}"
        digest = hashlib.sha1(
            f"{self.title}|{self.artist}|{self.album}|{self.duration}".encode()
        ).hexdigest()[:16]
        return f"mem:{digest}"

    @property
    def playback_uri(self) -> str:
        """The URI handed to the audio backend.

        Remote tracks return their canonical page URL; the player resolves a
        fresh, signed stream URL right before loading so it never expires
        mid-queue.
        """
        if self.source is TrackSource.LOCAL:
            if self.path is None:
                raise ValueError(f"Local track {self.title!r} has no path")
            return str(self.path)
        if self.url:
            return self.url
        if self.remote_id:
            return f"https://www.youtube.com/watch?v={self.remote_id}"
        raise ValueError(f"Track {self.title!r} has no playable URI")

    # ------------------------------------------------------------ predicates --
    @property
    def is_local(self) -> bool:
        return self.source is TrackSource.LOCAL

    @property
    def is_remote(self) -> bool:
        return self.source.is_remote

    @property
    def exists(self) -> bool:
        """Whether a local track's file is still on disk."""
        if not self.is_local or self.path is None:
            return True
        try:
            return self.path.is_file()
        except OSError:
            return False

    @property
    def effective_album_artist(self) -> str:
        return self.album_artist or self.artist or UNKNOWN_ARTIST

    # ------------------------------------------------------------ rendering --
    @property
    def display_title(self) -> str:
        return self.title or (self.path.stem if self.path else UNKNOWN_TITLE)

    @property
    def display_artist(self) -> str:
        return self.artist or self.uploader or UNKNOWN_ARTIST

    @property
    def display_name(self) -> str:
        """``Artist — Title``, the canonical one-line representation."""
        return f"{self.display_artist} — {self.display_title}"

    @property
    def duration_text(self) -> str:
        if self.is_live:
            return "LIVE"
        return format_duration(self.duration)

    @property
    def path_text(self) -> str:
        """Absolute location of a local track's file."""
        if self.is_local and self.path is not None:
            return str(self.path)
        return ""

    @property
    def year_text(self) -> str:
        return str(self.year) if self.year else "—"

    @property
    def track_number_text(self) -> str:
        if self.track_number is None:
            return "—"
        if self.track_total:
            return f"{self.track_number}/{self.track_total}"
        return str(self.track_number)

    # --------------------------------------------------------------- search --
    def search_haystack(self) -> str:
        """Concatenated, normalised text used by the fuzzy matcher."""
        parts = [
            self.title,
            self.artist,
            self.album,
            self.album_artist or "",
            self.genre or "",
            self.uploader or "",
            str(self.year or ""),
        ]
        return normalize_for_search(" ".join(p for p in parts if p))

    def sort_key(self, field_name: str) -> Any:
        """Return a comparable key for the given sort field name."""
        mapping: dict[str, Any] = {
            "title": sort_key_ignoring_articles(self.title),
            "artist": sort_key_ignoring_articles(self.display_artist),
            "album": sort_key_ignoring_articles(self.album),
            "album_artist": sort_key_ignoring_articles(self.effective_album_artist),
            "year": self.year or 0,
            "genre": normalize_for_search(self.genre or ""),
            "duration": self.duration or 0.0,
            "play_count": self.play_count,
            "rating": self.rating,
            "track_number": (self.disc_number or 1, self.track_number or 0),
            "path": str(self.path or self.url or ""),
            "bitrate": self.metadata.bitrate or 0,
            "date_added": self.added_at or datetime.min.replace(tzinfo=timezone.utc),
            "last_played": self.last_played_at or datetime.min.replace(tzinfo=timezone.utc),
        }
        return mapping.get(field_name, sort_key_ignoring_articles(self.title))

    # ------------------------------------------------------------- mutation --
    def with_changes(self, **changes: Any) -> Track:
        """Return a copy with ``changes`` applied (models are treated as values)."""
        return replace(self, **changes)

    def mark_played(self, *, when: datetime | None = None) -> None:
        self.play_count += 1
        self.last_played_at = when or datetime.now(tz=timezone.utc)

    def mark_skipped(self) -> None:
        self.skip_count += 1

    def suggested_filename(self, extension: str = ".mp3") -> str:
        """Filename used when downloading this track."""
        base = f"{self.display_artist} - {self.display_title}"
        return sanitize_filename(base) + extension

    # ---------------------------------------------------------- (de)serialise --
    def to_dict(self) -> dict[str, Any]:
        """Serialise to plain JSON-compatible types (session/queue persistence)."""
        return {
            "id": self.id,
            "source": self.source.value,
            "path": str(self.path) if self.path else None,
            "remote_id": self.remote_id,
            "url": self.url,
            "title": self.title,
            "artist": self.artist,
            "album": self.album,
            "album_artist": self.album_artist,
            "genre": self.genre,
            "year": self.year,
            "track_number": self.track_number,
            "track_total": self.track_total,
            "disc_number": self.disc_number,
            "disc_total": self.disc_total,
            "composer": self.composer,
            "comment": self.comment,
            "duration": self.duration,
            "metadata": self.metadata.to_dict(),
            "uploader": self.uploader,
            "uploader_id": self.uploader_id,
            "upload_date": self.upload_date.isoformat() if self.upload_date else None,
            "view_count": self.view_count,
            "like_count": self.like_count,
            "thumbnail_url": self.thumbnail_url,
            "is_live": self.is_live,
            "is_verified": self.is_verified,
            "play_count": self.play_count,
            "skip_count": self.skip_count,
            "rating": self.rating,
            "favorite": self.favorite,
            "added_at": self.added_at.isoformat() if self.added_at else None,
            "last_played_at": self.last_played_at.isoformat() if self.last_played_at else None,
            "artwork_path": str(self.artwork_path) if self.artwork_path else None,
            "has_embedded_artwork": self.has_embedded_artwork,
            "lyrics_path": str(self.lyrics_path) if self.lyrics_path else None,
            "bookmark": self.bookmark,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        def _dt(key: str) -> datetime | None:
            raw = data.get(key)
            if not raw:
                return None
            try:
                return datetime.fromisoformat(raw)
            except (TypeError, ValueError):
                return None

        def _path(key: str) -> Path | None:
            raw = data.get(key)
            return Path(raw) if raw else None

        return cls(
            id=data.get("id"),
            source=TrackSource(data.get("source", TrackSource.LOCAL.value)),
            path=_path("path"),
            remote_id=data.get("remote_id"),
            url=data.get("url"),
            title=data.get("title") or UNKNOWN_TITLE,
            artist=data.get("artist") or UNKNOWN_ARTIST,
            album=data.get("album") or UNKNOWN_ALBUM,
            album_artist=data.get("album_artist"),
            genre=data.get("genre"),
            year=data.get("year"),
            track_number=data.get("track_number"),
            track_total=data.get("track_total"),
            disc_number=data.get("disc_number"),
            disc_total=data.get("disc_total"),
            composer=data.get("composer"),
            comment=data.get("comment"),
            duration=data.get("duration"),
            metadata=TrackMetadata.from_dict(data.get("metadata") or {}),
            uploader=data.get("uploader"),
            uploader_id=data.get("uploader_id"),
            upload_date=_dt("upload_date"),
            view_count=data.get("view_count"),
            like_count=data.get("like_count"),
            thumbnail_url=data.get("thumbnail_url"),
            is_live=bool(data.get("is_live", False)),
            is_verified=bool(data.get("is_verified", False)),
            play_count=int(data.get("play_count", 0) or 0),
            skip_count=int(data.get("skip_count", 0) or 0),
            rating=int(data.get("rating", 0) or 0),
            favorite=bool(data.get("favorite", False)),
            added_at=_dt("added_at"),
            last_played_at=_dt("last_played_at"),
            artwork_path=_path("artwork_path"),
            has_embedded_artwork=bool(data.get("has_embedded_artwork", False)),
            lyrics_path=_path("lyrics_path"),
            bookmark=data.get("bookmark"),
        )

    def __str__(self) -> str:  # pragma: no cover - display helper
        return self.display_name

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Track):
            return NotImplemented
        return self.uid == other.uid

    def __hash__(self) -> int:
        return hash(self.uid)


@dataclass(slots=True, frozen=True)
class Album:
    """An aggregated album view built from library rows."""

    name: str
    artist: str
    year: int | None = None
    genre: str | None = None
    track_count: int = 0
    total_duration: float = 0.0
    artwork_path: Path | None = None
    favorite: bool = False
    last_played_at: datetime | None = None

    @property
    def key(self) -> tuple[str, str]:
        return (normalize_for_search(self.artist), normalize_for_search(self.name))

    @property
    def display_name(self) -> str:
        return f"{self.name} ({self.year})" if self.year else self.name

    @property
    def duration_text(self) -> str:
        return format_duration(self.total_duration)

    @property
    def subtitle(self) -> str:
        pieces = [self.artist]
        if self.year:
            pieces.append(str(self.year))
        pieces.append(f"{self.track_count} tracks")
        return " · ".join(pieces)


@dataclass(slots=True, frozen=True)
class Artist:
    """An aggregated artist view built from library rows."""

    name: str
    album_count: int = 0
    track_count: int = 0
    total_duration: float = 0.0
    play_count: int = 0
    favorite: bool = False
    artwork_path: Path | None = None

    @property
    def key(self) -> str:
        return normalize_for_search(self.name)

    @property
    def subtitle(self) -> str:
        return f"{self.album_count} albums · {self.track_count} tracks"

    @property
    def duration_text(self) -> str:
        return format_duration(self.total_duration)
