"""Event definitions.

Events are frozen dataclasses carrying everything a subscriber needs, so no
handler ever has to call back into the publisher to "get the current value".
That property is what keeps the UI free of polling.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kobramusic.models.enums import (
    DownloadState,
    NotificationLevel,
    PlaybackState,
    RepeatMode,
    SearchScope,
)
from kobramusic.models.lyrics import Lyrics
from kobramusic.models.search import SearchResponse
from kobramusic.models.stats import ListeningStats
from kobramusic.models.track import Track


@dataclass(frozen=True, slots=True)
class Event:
    """Base class for all events.

    ``timestamp`` uses ``time.monotonic()`` because events are only ever
    compared against each other for ordering and elapsed time.
    """

    timestamp: float = field(default_factory=time.monotonic, kw_only=True, compare=False)

    @property
    def name(self) -> str:
        return type(self).__name__


# --------------------------------------------------------------------------- #
# Playback
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class PlaybackStateChanged(Event):
    state: PlaybackState
    previous: PlaybackState = PlaybackState.IDLE


@dataclass(frozen=True, slots=True)
class TrackChanged(Event):
    """A new track became the current one (or ``None`` when playback stopped)."""

    track: Track | None
    index: int = -1
    previous: Track | None = None


@dataclass(frozen=True, slots=True)
class PlaybackPositionChanged(Event):
    position: float
    duration: float | None = None

    @property
    def progress(self) -> float:
        if not self.duration:
            return 0.0
        return max(0.0, min(1.0, self.position / self.duration))


@dataclass(frozen=True, slots=True)
class PlaybackFinished(Event):
    """The current track reached its natural end."""

    track: Track | None
    played_seconds: float = 0.0
    completed: bool = True


@dataclass(frozen=True, slots=True)
class PlaybackErrorOccurred(Event):
    message: str
    track: Track | None = None
    hint: str | None = None
    recoverable: bool = True


@dataclass(frozen=True, slots=True)
class VolumeChanged(Event):
    volume: int
    muted: bool = False


@dataclass(frozen=True, slots=True)
class SpeedChanged(Event):
    speed: float


@dataclass(frozen=True, slots=True)
class RepeatModeChanged(Event):
    mode: RepeatMode


@dataclass(frozen=True, slots=True)
class ShuffleChanged(Event):
    enabled: bool


@dataclass(frozen=True, slots=True)
class SeekPerformed(Event):
    position: float
    delta: float = 0.0


@dataclass(frozen=True, slots=True)
class BufferingProgress(Event):
    percent: float
    cache_seconds: float = 0.0


@dataclass(frozen=True, slots=True)
class AudioLevelsSampled(Event):
    """Spectrum/waveform data pushed to the visualiser."""

    spectrum: tuple[float, ...] = ()
    peak: float = 0.0
    rms: float = 0.0


# --------------------------------------------------------------------------- #
# Queue
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class QueueChanged(Event):
    tracks: tuple[Track, ...]
    current_index: int = -1
    reason: str = "modified"

    @property
    def length(self) -> int:
        return len(self.tracks)


@dataclass(frozen=True, slots=True)
class QueueIndexChanged(Event):
    index: int
    previous: int = -1


@dataclass(frozen=True, slots=True)
class QueueCleared(Event):
    removed: int = 0


# --------------------------------------------------------------------------- #
# Library
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class LibraryScanStarted(Event):
    roots: tuple[Path, ...]
    full_rescan: bool = False


@dataclass(frozen=True, slots=True)
class LibraryScanProgress(Event):
    processed: int
    total: int | None = None
    current_path: Path | None = None
    added: int = 0
    updated: int = 0
    removed: int = 0

    @property
    def fraction(self) -> float | None:
        if not self.total:
            return None
        return max(0.0, min(1.0, self.processed / self.total))


@dataclass(frozen=True, slots=True)
class LibraryScanFinished(Event):
    added: int = 0
    updated: int = 0
    removed: int = 0
    failed: int = 0
    elapsed: float = 0.0
    cancelled: bool = False


@dataclass(frozen=True, slots=True)
class LibraryUpdated(Event):
    """Library contents changed for any reason (scan, download, edit, delete)."""

    reason: str = "changed"
    affected_ids: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class TrackMetadataUpdated(Event):
    track: Track
    fields: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class FavoriteToggled(Event):
    track: Track
    favorite: bool


@dataclass(frozen=True, slots=True)
class RatingChanged(Event):
    track: Track
    rating: int


# --------------------------------------------------------------------------- #
# Playlists
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class PlaylistsChanged(Event):
    reason: str = "changed"
    playlist_id: int | None = None
    playlist_name: str | None = None


# --------------------------------------------------------------------------- #
# Search
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class SearchStarted(Event):
    query: str
    scope: SearchScope = SearchScope.ALL


@dataclass(frozen=True, slots=True)
class SearchCompleted(Event):
    response: SearchResponse
    scope: SearchScope = SearchScope.ALL


@dataclass(frozen=True, slots=True)
class SearchFailed(Event):
    query: str
    message: str
    scope: SearchScope = SearchScope.ALL
    hint: str | None = None


# --------------------------------------------------------------------------- #
# Downloads
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class DownloadStarted(Event):
    download_id: str
    title: str
    url: str


@dataclass(frozen=True, slots=True)
class DownloadProgress(Event):
    download_id: str
    downloaded_bytes: int = 0
    total_bytes: int | None = None
    speed: float | None = None
    eta: float | None = None
    fragment_index: int | None = None
    fragment_count: int | None = None

    @property
    def fraction(self) -> float | None:
        if not self.total_bytes:
            return None
        return max(0.0, min(1.0, self.downloaded_bytes / self.total_bytes))


@dataclass(frozen=True, slots=True)
class DownloadStateChanged(Event):
    download_id: str
    state: DownloadState
    message: str | None = None


@dataclass(frozen=True, slots=True)
class DownloadCompleted(Event):
    download_id: str
    path: Path
    track: Track | None = None
    elapsed: float = 0.0


@dataclass(frozen=True, slots=True)
class DownloadFailed(Event):
    download_id: str
    message: str
    hint: str | None = None


# --------------------------------------------------------------------------- #
# Lyrics & artwork
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class LyricsLoaded(Event):
    track_uid: str
    lyrics: Lyrics
    provider: str = "local"


@dataclass(frozen=True, slots=True)
class LyricsUnavailable(Event):
    track_uid: str
    message: str = "No lyrics found"


@dataclass(frozen=True, slots=True)
class ArtworkLoaded(Event):
    track_uid: str
    path: Path | None = None
    data: bytes | None = None


# --------------------------------------------------------------------------- #
# Application-level
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class NotificationRequested(Event):
    message: str
    level: NotificationLevel = NotificationLevel.INFO
    title: str | None = None
    timeout: float | None = None

    @property
    def effective_timeout(self) -> float:
        return self.timeout if self.timeout is not None else self.level.timeout


@dataclass(frozen=True, slots=True)
class ConfigChanged(Event):
    section: str
    key: str | None = None
    value: Any = None


@dataclass(frozen=True, slots=True)
class ThemeChanged(Event):
    theme_name: str


@dataclass(frozen=True, slots=True)
class StatsUpdated(Event):
    stats: ListeningStats


@dataclass(frozen=True, slots=True)
class ShutdownRequested(Event):
    reason: str = "user"
    save_session: bool = True


@dataclass(frozen=True, slots=True)
class PluginLoaded(Event):
    name: str
    version: str = "0.0.0"


@dataclass(frozen=True, slots=True)
class ScreenRequested(Event):
    """Ask the UI to navigate somewhere (used by the CLI and plugins)."""

    screen: str
    payload: dict[str, Any] = field(default_factory=dict)
