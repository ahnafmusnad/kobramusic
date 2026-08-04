"""Configuration subsystem.

Configuration is a *plain dataclass tree* (:mod:`kobramusic.config.schema`) that
is loaded from and written back to TOML by :class:`ConfigManager`.  Keeping the
schema separate from the loader means the rest of the application never touches
TOML, and tests can construct a config object directly.
"""

from __future__ import annotations

from kobramusic.config.keymap import Action, KeyMap, default_keymap
from kobramusic.config.manager import ConfigManager
from kobramusic.config.schema import (
    AudioConfig,
    CacheConfig,
    Config,
    DownloadConfig,
    GeneralConfig,
    LibraryConfig,
    LyricsConfig,
    NetworkConfig,
    PlaybackConfig,
    UIConfig,
    VisualizerConfig,
    YouTubeConfig,
)

__all__ = [
    "Action",
    "AudioConfig",
    "CacheConfig",
    "Config",
    "ConfigManager",
    "DownloadConfig",
    "GeneralConfig",
    "KeyMap",
    "LibraryConfig",
    "LyricsConfig",
    "NetworkConfig",
    "PlaybackConfig",
    "UIConfig",
    "VisualizerConfig",
    "YouTubeConfig",
    "default_keymap",
]
