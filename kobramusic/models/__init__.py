"""Domain models.

These dataclasses are the lingua franca between layers.  They are deliberately
persistence-agnostic: repositories translate rows into models, providers
translate API payloads into models, and the UI only ever renders models.
"""

from __future__ import annotations

from kobramusic.models.enums import (
    ArtworkProtocol,
    DownloadFormat,
    DownloadState,
    PlaybackState,
    RepeatMode,
    SearchScope,
    SortDirection,
    SortField,
    StartupScreen,
    TrackSource,
    VisualizerStyle,
)
from kobramusic.models.lyrics import Lyrics, LyricsLine
from kobramusic.models.playlist import Playlist, PlaylistKind, SmartRule, SmartRuleSet
from kobramusic.models.search import SearchResult, SearchResultKind
from kobramusic.models.stats import ArtistStat, ListeningStats, PeriodStat, TrackStat
from kobramusic.models.track import Album, Artist, Track, TrackMetadata

__all__ = [
    "Album",
    "Artist",
    "ArtistStat",
    "ArtworkProtocol",
    "DownloadFormat",
    "DownloadState",
    "ListeningStats",
    "Lyrics",
    "LyricsLine",
    "PeriodStat",
    "PlaybackState",
    "Playlist",
    "PlaylistKind",
    "RepeatMode",
    "SearchResult",
    "SearchResultKind",
    "SearchScope",
    "SmartRule",
    "SmartRuleSet",
    "SortDirection",
    "SortField",
    "StartupScreen",
    "Track",
    "TrackMetadata",
    "TrackSource",
    "TrackStat",
    "VisualizerStyle",
]
