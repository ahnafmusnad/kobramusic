"""Lyrics providers and orchestration."""

from __future__ import annotations

from kobramusic.lyrics.providers import (
    EmbeddedLyricsProvider,
    LocalFileProvider,
    LrcLibProvider,
    LyricsProvider,
)
from kobramusic.lyrics.service import LyricsService

__all__ = [
    "EmbeddedLyricsProvider",
    "LocalFileProvider",
    "LrcLibProvider",
    "LyricsProvider",
    "LyricsService",
]
