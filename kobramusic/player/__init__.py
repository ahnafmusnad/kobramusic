"""Playback engine and audio backends.

The engine is UI-agnostic and fully usable headless: it owns the queue, the
backend, position tracking and scrobbling, and reports everything through the
event bus.
"""

from __future__ import annotations

from kobramusic.player.backend import AudioBackend, BackendEvent, NullBackend, create_backend
from kobramusic.player.engine import PlaybackEngine, PlayerState

__all__ = [
    "AudioBackend",
    "BackendEvent",
    "NullBackend",
    "PlaybackEngine",
    "PlayerState",
    "create_backend",
]
