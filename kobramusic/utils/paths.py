"""Filesystem locations used by the application.

All paths honour the XDG base-directory specification on Linux/BSD and fall
back to platform conventions elsewhere via :mod:`platformdirs`.  Environment
overrides (``KOBRAMUSIC_CONFIG_DIR``, ``KOBRAMUSIC_DATA_DIR``, ``KOBRAMUSIC_CACHE_DIR``)
take precedence, which makes the whole application trivially testable and
sandboxable.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from platformdirs import user_cache_dir, user_config_dir, user_data_dir, user_state_dir

from kobramusic.constants import (
    APP_NAME,
    BROWSER_SEED_FILENAME,
    CONFIG_FILENAME,
    CRASH_LOG_FILENAME,
    DATABASE_FILENAME,
    KEYMAP_FILENAME,
    LOG_FILENAME,
    SESSION_FILENAME,
)


def _env_path(variable: str) -> Path | None:
    """Return an expanded path from ``variable`` when it is set and non-empty."""
    raw = os.environ.get(variable, "").strip()
    if not raw:
        return None
    return Path(raw).expanduser().resolve()


@dataclass(frozen=True, slots=True)
class AppPaths:
    """Resolved directory layout for a single Kobramusic installation."""

    config_dir: Path
    data_dir: Path
    cache_dir: Path
    state_dir: Path

    # ---------------------------------------------------------------- files --
    @property
    def config_file(self) -> Path:
        return self.config_dir / CONFIG_FILENAME

    @property
    def keymap_file(self) -> Path:
        return self.config_dir / KEYMAP_FILENAME

    @property
    def browser_seed_file(self) -> Path:
        """One-shot file install.sh writes so the first run pre-fills the
        cookie browser choice, deleted after it is consumed."""
        return self.config_dir / BROWSER_SEED_FILENAME

    @property
    def database_file(self) -> Path:
        return self.data_dir / DATABASE_FILENAME

    @property
    def log_file(self) -> Path:
        return self.state_dir / LOG_FILENAME

    @property
    def crash_log_file(self) -> Path:
        return self.state_dir / CRASH_LOG_FILENAME

    @property
    def session_file(self) -> Path:
        return self.state_dir / SESSION_FILENAME

    # ------------------------------------------------------------ directories --
    @property
    def themes_dir(self) -> Path:
        return self.config_dir / "themes"

    @property
    def plugins_dir(self) -> Path:
        return self.config_dir / "plugins"

    @property
    def artwork_cache_dir(self) -> Path:
        return self.cache_dir / "artwork"

    @property
    def thumbnail_cache_dir(self) -> Path:
        return self.cache_dir / "thumbnails"

    @property
    def lyrics_cache_dir(self) -> Path:
        return self.cache_dir / "lyrics"

    @property
    def stream_cache_dir(self) -> Path:
        return self.cache_dir / "streams"

    @property
    def downloads_dir(self) -> Path:
        """Default download target; the user may override it in the config."""
        env = _env_path("KOBRAMUSIC_DOWNLOAD_DIR")
        if env is not None:
            return env
        xdg_music = _env_path("XDG_MUSIC_DIR")
        base = xdg_music or (Path.home() / "Music")
        return base / "Kobramusic"

    def all_directories(self) -> tuple[Path, ...]:
        return (
            self.config_dir,
            self.data_dir,
            self.cache_dir,
            self.state_dir,
            self.themes_dir,
            self.plugins_dir,
            self.artwork_cache_dir,
            self.thumbnail_cache_dir,
            self.lyrics_cache_dir,
            self.stream_cache_dir,
        )

    def ensure(self) -> None:
        """Create every directory we rely on.

        Safe to call repeatedly; failures on individual directories are raised
        immediately because running without them leads to confusing errors far
        away from the real cause.
        """
        for directory in self.all_directories():
            directory.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def default_paths() -> AppPaths:
    """Return the process-wide default :class:`AppPaths` instance."""
    config_dir = _env_path("KOBRAMUSIC_CONFIG_DIR") or Path(
        user_config_dir(APP_NAME, appauthor=False, roaming=True)
    )
    data_dir = _env_path("KOBRAMUSIC_DATA_DIR") or Path(
        user_data_dir(APP_NAME, appauthor=False, roaming=False)
    )
    cache_dir = _env_path("KOBRAMUSIC_CACHE_DIR") or Path(
        user_cache_dir(APP_NAME, appauthor=False)
    )
    state_dir = _env_path("KOBRAMUSIC_STATE_DIR") or Path(
        user_state_dir(APP_NAME, appauthor=False)
    )
    return AppPaths(
        config_dir=config_dir,
        data_dir=data_dir,
        cache_dir=cache_dir,
        state_dir=state_dir,
    )


def make_paths(root: Path) -> AppPaths:
    """Build an :class:`AppPaths` rooted at ``root`` (used by tests and ``--portable``)."""
    root = Path(root).expanduser().resolve()
    return AppPaths(
        config_dir=root / "config",
        data_dir=root / "data",
        cache_dir=root / "cache",
        state_dir=root / "state",
    )


def expand(path: str | os.PathLike[str]) -> Path:
    """Expand ``~`` and environment variables, then resolve the result."""
    return Path(os.path.expandvars(str(path))).expanduser().resolve()


def is_within(path: Path, parent: Path) -> bool:
    """Return ``True`` when ``path`` lives inside ``parent`` (symlink-safe-ish)."""
    try:
        path.resolve().relative_to(parent.resolve())
    except (ValueError, OSError):
        return False
    return True


def unique_path(candidate: Path) -> Path:
    """Return ``candidate`` or the first free ``name (n).ext`` variant."""
    if not candidate.exists():
        return candidate
    stem, suffix, parent = candidate.stem, candidate.suffix, candidate.parent
    for index in range(1, 10_000):
        alternative = parent / f"{stem} ({index}){suffix}"
        if not alternative.exists():
            return alternative
    raise OSError(f"Unable to find a free filename near {candidate}")


def human_path(path: Path) -> str:
    """Render ``path`` with ``$HOME`` collapsed to ``~`` for display."""
    try:
        return "~/" + str(path.relative_to(Path.home()))
    except ValueError:
        return str(path)
