"""Kobramusic — a terminal based RAM-efficient music player.

The package is organised into independent service layers:

``kobramusic.config``
    TOML-backed configuration, keymaps and theme selection.
``kobramusic.database``
    SQLite persistence (library, playlists, queue, stats, cache).
``kobramusic.player``
    Playback engine and pluggable audio backends (libmpv).
``kobramusic.library``
    Filesystem scanning and metadata extraction.
``kobramusic.youtube``
    yt-dlp powered search, resolution and downloads.
``kobramusic.ui``
    The Textual application, screens and widgets.

Every layer communicates through :mod:`kobramusic.events`, never by reaching into
another layer's internals.  This keeps the playback engine fully usable in
headless mode and makes the UI a pure consumer of state changes.
"""

from __future__ import annotations

__all__ = [
    "__version__",
    "__author__",
    "APP_NAME",
]

__version__ = "1.0.0"
__author__ = "Kobramusic Contributors"

APP_NAME = "kobramusic"
