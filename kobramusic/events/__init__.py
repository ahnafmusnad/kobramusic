"""Typed asynchronous event bus.

Services publish immutable event objects; the UI and other services subscribe.
Neither side holds a reference to the other, which is what makes the playback
engine fully functional in headless mode and the UI trivially testable.
"""

from __future__ import annotations

from kobramusic.events.bus import EventBus, Subscription
from kobramusic.events.types import (
    ArtworkLoaded,
    ConfigChanged,
    DownloadCompleted,
    DownloadFailed,
    DownloadProgress,
    DownloadStarted,
    DownloadStateChanged,
    Event,
    FavoriteToggled,
    LibraryScanFinished,
    LibraryScanProgress,
    LibraryScanStarted,
    LibraryUpdated,
    LyricsLoaded,
    NotificationRequested,
    PlaybackErrorOccurred,
    PlaybackFinished,
    PlaybackPositionChanged,
    PlaybackStateChanged,
    PlaylistsChanged,
    QueueChanged,
    QueueIndexChanged,
    SearchCompleted,
    SearchFailed,
    SearchStarted,
    ShutdownRequested,
    StatsUpdated,
    ThemeChanged,
    TrackChanged,
    TrackMetadataUpdated,
    VolumeChanged,
)

__all__ = [
    "ArtworkLoaded",
    "ConfigChanged",
    "DownloadCompleted",
    "DownloadFailed",
    "DownloadProgress",
    "DownloadStarted",
    "DownloadStateChanged",
    "Event",
    "EventBus",
    "FavoriteToggled",
    "LibraryScanFinished",
    "LibraryScanProgress",
    "LibraryScanStarted",
    "LibraryUpdated",
    "LyricsLoaded",
    "NotificationRequested",
    "PlaybackErrorOccurred",
    "PlaybackFinished",
    "PlaybackPositionChanged",
    "PlaybackStateChanged",
    "PlaylistsChanged",
    "QueueChanged",
    "QueueIndexChanged",
    "SearchCompleted",
    "SearchFailed",
    "SearchStarted",
    "ShutdownRequested",
    "StatsUpdated",
    "Subscription",
    "ThemeChanged",
    "TrackChanged",
    "TrackMetadataUpdated",
    "VolumeChanged",
]
