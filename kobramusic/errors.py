"""Exception hierarchy.

Every error raised deliberately by Kobramusic derives from :class:`KobramusicError`
and carries a human-readable ``message`` plus an optional ``hint`` describing
how the user can fix the situation.  The UI renders ``hint`` in a dimmer style
underneath the message, which turns failures into actionable feedback instead
of opaque tracebacks.
"""

from __future__ import annotations

from typing import Any


class KobramusicError(Exception):
    """Base class for all Kobramusic errors."""

    #: Default message used when none is supplied at raise-site.
    default_message: str = "An unexpected error occurred"

    def __init__(
        self,
        message: str | None = None,
        *,
        hint: str | None = None,
        cause: BaseException | None = None,
        context: dict[str, Any] | None = None,
    ) -> None:
        self.message = message or self.default_message
        self.hint = hint
        self.context: dict[str, Any] = context or {}
        super().__init__(self.message)
        if cause is not None:
            self.__cause__ = cause

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.message

    def detailed(self) -> str:
        """Return the message plus hint, suitable for a notification body."""
        return f"{self.message}\n{self.hint}" if self.hint else self.message


# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
class ConfigError(KobramusicError):
    default_message = "Configuration error"


class ConfigParseError(ConfigError):
    default_message = "The configuration file could not be parsed"


class ConfigValidationError(ConfigError):
    default_message = "The configuration file contains invalid values"


# --------------------------------------------------------------------------- #
# Persistence
# --------------------------------------------------------------------------- #
class DatabaseError(KobramusicError):
    default_message = "Database error"


class MigrationError(DatabaseError):
    default_message = "Database migration failed"


class RecordNotFoundError(DatabaseError):
    default_message = "The requested record does not exist"


# --------------------------------------------------------------------------- #
# Playback
# --------------------------------------------------------------------------- #
class PlayerError(KobramusicError):
    default_message = "Playback error"


class BackendUnavailableError(PlayerError):
    default_message = "No usable audio backend was found"

    def __init__(self, message: str | None = None, **kwargs: Any) -> None:
        kwargs.setdefault(
            "hint",
            "Install libmpv (Debian/Ubuntu: 'apt install libmpv2', "
            "macOS: 'brew install mpv', Arch: 'pacman -S mpv').",
        )
        super().__init__(message, **kwargs)


class UnsupportedMediaError(PlayerError):
    default_message = "This media cannot be played"


class SeekError(PlayerError):
    default_message = "Seeking failed"


# --------------------------------------------------------------------------- #
# Library / metadata
# --------------------------------------------------------------------------- #
class LibraryError(KobramusicError):
    default_message = "Library error"


class ScanError(LibraryError):
    default_message = "Library scan failed"


class MetadataError(LibraryError):
    default_message = "Metadata could not be read"


class MetadataWriteError(MetadataError):
    default_message = "Metadata could not be written"


# --------------------------------------------------------------------------- #
# Network / providers
# --------------------------------------------------------------------------- #
class NetworkError(KobramusicError):
    default_message = "Network error"


class TimeoutErrorT(NetworkError):
    default_message = "The operation timed out"


class RateLimitedError(NetworkError):
    default_message = "The provider is rate limiting us"

    def __init__(self, message: str | None = None, *, retry_after: float = 30.0, **kw: Any):
        self.retry_after = retry_after
        kw.setdefault("hint", f"Try again in about {int(retry_after)} seconds.")
        super().__init__(message, **kw)


class ProviderError(KobramusicError):
    default_message = "The content provider returned an error"


class ExtractionError(ProviderError):
    default_message = "Media information could not be extracted"


class MediaUnavailableError(ProviderError):
    default_message = "This media is unavailable"


class GeoRestrictedError(MediaUnavailableError):
    default_message = "This media is not available in your region"


class StreamExpiredError(ProviderError):
    default_message = "The stream URL expired"


# --------------------------------------------------------------------------- #
# Downloads
# --------------------------------------------------------------------------- #
class DownloadError(KobramusicError):
    default_message = "Download failed"


class DownloadCancelled(DownloadError):
    default_message = "Download cancelled"


class PostProcessingError(DownloadError):
    default_message = "Post-processing failed"

    def __init__(self, message: str | None = None, **kwargs: Any) -> None:
        kwargs.setdefault("hint", "FFmpeg is required for audio conversion; please install it.")
        super().__init__(message, **kwargs)


# --------------------------------------------------------------------------- #
# Playlists / queue
# --------------------------------------------------------------------------- #
class PlaylistError(KobramusicError):
    default_message = "Playlist error"


class PlaylistNotFoundError(PlaylistError):
    default_message = "Playlist not found"


class DuplicatePlaylistError(PlaylistError):
    default_message = "A playlist with that name already exists"


class QueueError(KobramusicError):
    default_message = "Queue error"


class EmptyQueueError(QueueError):
    default_message = "The queue is empty"


# --------------------------------------------------------------------------- #
# Plugins
# --------------------------------------------------------------------------- #
class PluginError(KobramusicError):
    default_message = "Plugin error"


class PluginLoadError(PluginError):
    default_message = "Plugin could not be loaded"


class PluginAPIVersionError(PluginLoadError):
    default_message = "Plugin targets an incompatible API version"


# --------------------------------------------------------------------------- #
# Lyrics / artwork
# --------------------------------------------------------------------------- #
class LyricsError(KobramusicError):
    default_message = "Lyrics error"


class LyricsNotFoundError(LyricsError):
    default_message = "No lyrics were found for this track"


class ArtworkError(KobramusicError):
    default_message = "Artwork could not be rendered"


class OperationCancelled(KobramusicError):
    """Raised when a user-cancellable operation is aborted."""

    default_message = "Operation cancelled"
