"""Enumerations shared across the application.

Every enum is a ``str`` subclass so values serialise straight into TOML, JSON
and SQLite without custom adapters, and so ``config.playback.repeat = "all"``
round-trips exactly.
"""

from __future__ import annotations

from enum import StrEnum, auto, unique


@unique
class TrackSource(StrEnum):
    """Where the audio for a track comes from."""

    LOCAL = "local"
    YOUTUBE = "youtube"
    YOUTUBE_MUSIC = "youtube_music"
    STREAM = "stream"
    UNKNOWN = "unknown"

    @property
    def is_remote(self) -> bool:
        return self in {TrackSource.YOUTUBE, TrackSource.YOUTUBE_MUSIC, TrackSource.STREAM}

    @property
    def label(self) -> str:
        return {
            TrackSource.LOCAL: "Local",
            TrackSource.YOUTUBE: "YouTube",
            TrackSource.YOUTUBE_MUSIC: "YT Music",
            TrackSource.STREAM: "Stream",
            TrackSource.UNKNOWN: "Unknown",
        }[self]


@unique
class PlaybackState(StrEnum):
    """High-level state of the playback engine."""

    IDLE = "idle"
    LOADING = "loading"
    PLAYING = "playing"
    PAUSED = "paused"
    STOPPED = "stopped"
    BUFFERING = "buffering"
    ERROR = "error"

    @property
    def is_active(self) -> bool:
        """True when a track is loaded, regardless of pause state."""
        return self in {
            PlaybackState.PLAYING,
            PlaybackState.PAUSED,
            PlaybackState.BUFFERING,
            PlaybackState.LOADING,
        }

    @property
    def is_audible(self) -> bool:
        return self is PlaybackState.PLAYING


@unique
class RepeatMode(StrEnum):
    OFF = "off"
    ONE = "one"
    ALL = "all"

    def next(self) -> RepeatMode:
        order = (RepeatMode.OFF, RepeatMode.ALL, RepeatMode.ONE)
        return order[(order.index(self) + 1) % len(order)]

    @property
    def label(self) -> str:
        return {
            RepeatMode.OFF: "Repeat off",
            RepeatMode.ONE: "Repeat one",
            RepeatMode.ALL: "Repeat all",
        }[self]


@unique
class SortField(StrEnum):
    TITLE = "title"
    ARTIST = "artist"
    ALBUM = "album"
    ALBUM_ARTIST = "album_artist"
    YEAR = "year"
    GENRE = "genre"
    DURATION = "duration"
    PLAY_COUNT = "play_count"
    LAST_PLAYED = "last_played"
    DATE_ADDED = "date_added"
    RATING = "rating"
    TRACK_NUMBER = "track_number"
    PATH = "path"
    BITRATE = "bitrate"

    @property
    def label(self) -> str:
        return self.value.replace("_", " ").title()

    @property
    def column(self) -> str:
        """Corresponding SQLite column name."""
        return {
            SortField.ALBUM_ARTIST: "album_artist",
            SortField.DATE_ADDED: "added_at",
            SortField.LAST_PLAYED: "last_played_at",
            SortField.TRACK_NUMBER: "track_number",
        }.get(self, self.value)


@unique
class SortDirection(StrEnum):
    ASCENDING = "asc"
    DESCENDING = "desc"

    def toggled(self) -> SortDirection:
        return (
            SortDirection.DESCENDING
            if self is SortDirection.ASCENDING
            else SortDirection.ASCENDING
        )

    @property
    def sql(self) -> str:
        return "ASC" if self is SortDirection.ASCENDING else "DESC"

    @property
    def arrow(self) -> str:
        return "▲" if self is SortDirection.ASCENDING else "▼"


@unique
class SearchScope(StrEnum):
    ALL = "all"
    LIBRARY = "library"
    YOUTUBE = "youtube"
    YOUTUBE_MUSIC = "youtube_music"
    PLAYLISTS = "playlists"
    ALBUMS = "albums"
    ARTISTS = "artists"
    PODCASTS = "podcasts"

    @property
    def label(self) -> str:
        return {
            SearchScope.ALL: "Everything",
            SearchScope.LIBRARY: "Library",
            SearchScope.YOUTUBE: "YouTube",
            SearchScope.YOUTUBE_MUSIC: "YouTube Music",
            SearchScope.PLAYLISTS: "Playlists",
            SearchScope.ALBUMS: "Albums",
            SearchScope.ARTISTS: "Artists",
            SearchScope.PODCASTS: "Podcasts",
        }[self]

    @property
    def is_remote(self) -> bool:
        return self in {
            SearchScope.ALL,
            SearchScope.YOUTUBE,
            SearchScope.YOUTUBE_MUSIC,
            SearchScope.PODCASTS,
        }


@unique
class DownloadFormat(StrEnum):
    MP3 = "mp3"
    FLAC = "flac"
    M4A = "m4a"
    OPUS = "opus"
    WAV = "wav"
    BEST = "best"

    @property
    def extension(self) -> str:
        return ".m4a" if self is DownloadFormat.BEST else f".{self.value}"

    @property
    def requires_ffmpeg(self) -> bool:
        return self in {
            DownloadFormat.MP3,
            DownloadFormat.FLAC,
            DownloadFormat.WAV,
            DownloadFormat.OPUS,
        }

    @property
    def is_lossless(self) -> bool:
        return self in {DownloadFormat.FLAC, DownloadFormat.WAV}


@unique
class DownloadState(StrEnum):
    QUEUED = "queued"
    RESOLVING = "resolving"
    DOWNLOADING = "downloading"
    CONVERTING = "converting"
    TAGGING = "tagging"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    PAUSED = "paused"

    @property
    def is_terminal(self) -> bool:
        return self in {
            DownloadState.COMPLETED,
            DownloadState.FAILED,
            DownloadState.CANCELLED,
        }

    @property
    def is_active(self) -> bool:
        return self in {
            DownloadState.RESOLVING,
            DownloadState.DOWNLOADING,
            DownloadState.CONVERTING,
            DownloadState.TAGGING,
        }

    @property
    def label(self) -> str:
        return self.value.capitalize()


@unique
class ArtworkProtocol(StrEnum):
    """Terminal graphics protocol used to draw album art."""

    AUTO = "auto"
    KITTY = "kitty"
    ITERM2 = "iterm2"
    SIXEL = "sixel"
    BLOCKS = "blocks"
    ASCII = "ascii"
    NONE = "none"


@unique
class VisualizerStyle(StrEnum):
    OFF = "off"
    SPECTRUM = "spectrum"
    BARS = "bars"
    WAVEFORM = "waveform"
    OSCILLOSCOPE = "oscilloscope"
    PARTICLES = "particles"

    @property
    def label(self) -> str:
        return self.value.capitalize()


@unique
class StartupScreen(StrEnum):
    HOME = "home"
    LIBRARY = "library"
    PLAYLISTS = "playlists"
    QUEUE = "queue"
    SEARCH = "search"
    LAST = "last"


@unique
class AudioQuality(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    BEST = "best"

    @property
    def target_abr(self) -> int:
        """Approximate target bitrate in kbit/s used for format selection."""
        return {
            AudioQuality.LOW: 64,
            AudioQuality.MEDIUM: 128,
            AudioQuality.HIGH: 192,
            AudioQuality.BEST: 320,
        }[self]


@unique
class NotificationLevel(StrEnum):
    INFO = "info"
    SUCCESS = "success"
    WARNING = "warning"
    ERROR = "error"

    @property
    def timeout(self) -> float:
        return {
            NotificationLevel.INFO: 4.0,
            NotificationLevel.SUCCESS: 3.0,
            NotificationLevel.WARNING: 6.0,
            NotificationLevel.ERROR: 9.0,
        }[self]


@unique
class PanelId(StrEnum):
    """Focusable regions, used by Tab / Shift+Tab cycling."""

    SIDEBAR = "sidebar"
    CONTENT = "content"
    QUEUE = "queue"
    LYRICS = "lyrics"
    SEARCH = "search"


@unique
class LoopBoundary(StrEnum):
    """What happens when playback reaches the end of the queue."""

    STOP = auto()
    RESTART = auto()
    CONTINUE_RADIO = auto()
