"""Project-wide constants.

Only immutable, environment-independent values belong here.  Anything that a
user can change lives in :mod:`kobramusic.config`; anything derived from the host
system lives in :mod:`kobramusic.utils.paths`.
"""

from __future__ import annotations

from typing import Final

APP_NAME: Final[str] = "kobramusic"
APP_DISPLAY_NAME: Final[str] = "Kobramusic"
APP_TAGLINE: Final[str] = "A terminal based RAM-efficient music player"
CONFIG_FILENAME: Final[str] = "config.toml"
KEYMAP_FILENAME: Final[str] = "keymap.toml"
DATABASE_FILENAME: Final[str] = "kobramusic.db"
LOG_FILENAME: Final[str] = "kobramusic.log"
CRASH_LOG_FILENAME: Final[str] = "crash.log"
SESSION_FILENAME: Final[str] = "session.json"

#: One-shot seed file written by install.sh so the first run can pre-apply the
#: browser the user picked during installation (deleted after use).
BROWSER_SEED_FILENAME: Final[str] = ".browser-seed"

#: Audio containers we are able to read metadata for and hand to libmpv.
AUDIO_EXTENSIONS: Final[frozenset[str]] = frozenset(
    {
        ".mp3",
        ".flac",
        ".ogg",
        ".oga",
        ".opus",
        ".m4a",
        ".m4b",
        ".mp4",
        ".aac",
        ".wav",
        ".wv",
        ".ape",
        ".alac",
        ".aiff",
        ".aif",
        ".wma",
        ".mpc",
        ".dsf",
    }
)

#: Extensions that mutagen can reliably tag *and* that we offer as download
#: targets.  Keep in sync with :class:`kobramusic.models.enums.DownloadFormat`.
TAGGABLE_EXTENSIONS: Final[frozenset[str]] = frozenset(
    {".mp3", ".flac", ".ogg", ".opus", ".m4a", ".wav"}
)

IMAGE_EXTENSIONS: Final[frozenset[str]] = frozenset(
    {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
)

LYRICS_EXTENSIONS: Final[frozenset[str]] = frozenset({".lrc", ".txt"})

PLAYLIST_EXTENSIONS: Final[frozenset[str]] = frozenset({".m3u", ".m3u8", ".pls"})

#: Filenames (lower-cased, without extension) searched for folder artwork.
COVER_BASENAMES: Final[tuple[str, ...]] = (
    "cover",
    "folder",
    "front",
    "album",
    "albumart",
    "artwork",
    "thumb",
)

#: Directory names skipped while scanning a music library.
SCAN_IGNORED_DIRS: Final[frozenset[str]] = frozenset(
    {
        ".git",
        ".svn",
        ".hg",
        ".cache",
        "__pycache__",
        "node_modules",
        ".Trash",
        "$RECYCLE.BIN",
        "System Volume Information",
        ".stfolder",
        ".stversions",
    }
)

#: YouTube stream URLs are signed and expire.  We refresh a little early.
STREAM_URL_TTL_SECONDS: Final[int] = 5 * 3600
STREAM_URL_REFRESH_MARGIN: Final[int] = 15 * 60

METADATA_CACHE_TTL_SECONDS: Final[int] = 7 * 24 * 3600
SEARCH_CACHE_TTL_SECONDS: Final[int] = 30 * 60
LYRICS_CACHE_TTL_SECONDS: Final[int] = 90 * 24 * 3600
TRENDING_CACHE_TTL_SECONDS: Final[int] = 3 * 3600

#: A track counts as "played" once this fraction has elapsed.
SCROBBLE_THRESHOLD: Final[float] = 0.5
#: ...or once this many seconds have elapsed, whichever comes first.
SCROBBLE_MIN_SECONDS: Final[int] = 30

#: Pressing *previous* within this many seconds restarts the current track.
PREVIOUS_RESTART_THRESHOLD: Final[float] = 3.0

DEFAULT_NETWORK_TIMEOUT: Final[float] = 20.0
DEFAULT_RETRY_ATTEMPTS: Final[int] = 3
DEFAULT_RETRY_BASE_DELAY: Final[float] = 0.75

#: Debounce window for the unified search box, in seconds.
SEARCH_DEBOUNCE_SECONDS: Final[float] = 0.28

#: How often the UI refreshes progress-driven widgets.
UI_TICK_INTERVAL: Final[float] = 0.25

#: Maximum number of undo steps retained by the queue manager.
QUEUE_UNDO_DEPTH: Final[int] = 50

#: Number of tracks inserted per SQLite transaction while scanning.
SCAN_BATCH_SIZE: Final[int] = 250

MAX_SEARCH_RESULTS: Final[int] = 60
MAX_HISTORY_ENTRIES: Final[int] = 10_000

USER_AGENT: Final[str] = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

#: Unicode glyphs used across the UI.  Downgraded automatically when the
#: configuration disables Unicode icons.
ICONS: Final[dict[str, str]] = {
    "play": "▶",
    "pause": "⏸",
    "stop": "⏹",
    "next": "⏭",
    "previous": "⏮",
    "shuffle": "🔀",
    "repeat_all": "🔁",
    "repeat_one": "🔂",
    "repeat_off": "➡",
    "radio": "📻",
    "volume": "🔊",
    "mute": "🔇",
    "heart": "♥",
    "heart_empty": "♡",
    "star": "★",
    "star_empty": "☆",
    "music": "♪",
    "album": "💿",
    "artist": "🎤",
    "playlist": "≡",
    "search": "🔍",
    "download": "⬇",
    "youtube": "▶",
    "live": "●",
    "verified": "✔",
    "folder": "🗀",
    "clock": "🕐",
    "spinner": "◐",
    "error": "✖",
    "warning": "⚠",
    "info": "ℹ",
    "success": "✔",
}

ASCII_ICONS: Final[dict[str, str]] = {
    "play": ">",
    "pause": "||",
    "stop": "[]",
    "next": ">>",
    "previous": "<<",
    "shuffle": "><",
    "repeat_all": "@",
    "repeat_one": "@1",
    "repeat_off": "->",
    "radio": "rad",
    "volume": "vol",
    "mute": "mut",
    "heart": "*",
    "heart_empty": "-",
    "star": "*",
    "star_empty": "-",
    "music": "~",
    "album": "#",
    "artist": "&",
    "playlist": "=",
    "search": "?",
    "download": "v",
    "youtube": "yt",
    "live": "o",
    "verified": "+",
    "folder": "/",
    "clock": "t",
    "spinner": "-",
    "error": "x",
    "warning": "!",
    "info": "i",
    "success": "+",
}
