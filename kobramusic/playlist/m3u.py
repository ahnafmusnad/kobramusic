"""M3U / M3U8 / PLS parsing and serialisation."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Final

from kobramusic.models.enums import TrackSource
from kobramusic.models.playlist import Playlist
from kobramusic.models.track import Track
from kobramusic.utils.logging import get_logger

_log = get_logger("playlist.m3u")

_EXTINF_RE: Final = re.compile(r"#EXTINF:\s*(-?\d+)\s*(?:,\s*(.*))?$", re.IGNORECASE)
_PLS_FILE_RE: Final = re.compile(r"^File(\d+)\s*=\s*(.+)$", re.IGNORECASE)
_PLS_TITLE_RE: Final = re.compile(r"^Title(\d+)\s*=\s*(.+)$", re.IGNORECASE)
_PLS_LENGTH_RE: Final = re.compile(r"^Length(\d+)\s*=\s*(-?\d+)$", re.IGNORECASE)


def parse_m3u(content: str, *, base_dir: Path | None = None) -> tuple[str | None, list[Track]]:
    """Parse an M3U document into ``(playlist_name, tracks)``."""
    name: str | None = None
    tracks: list[Track] = []
    pending_title: str | None = None
    pending_duration: float | None = None

    for raw in content.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            upper = line.upper()
            if upper.startswith("#PLAYLIST:"):
                name = line.split(":", 1)[1].strip() or None
            elif upper.startswith("#EXTINF"):
                match = _EXTINF_RE.match(line)
                if match:
                    seconds = int(match.group(1))
                    pending_duration = float(seconds) if seconds > 0 else None
                    pending_title = (match.group(2) or "").strip() or None
            continue

        track = _entry_to_track(line, pending_title, pending_duration, base_dir)
        if track is not None:
            tracks.append(track)
        pending_title, pending_duration = None, None

    return name, tracks


def parse_pls(content: str, *, base_dir: Path | None = None) -> tuple[str | None, list[Track]]:
    """Parse a PLS document."""
    files: dict[int, str] = {}
    titles: dict[int, str] = {}
    lengths: dict[int, float] = {}

    for raw in content.splitlines():
        line = raw.strip()
        for pattern, sink in (
            (_PLS_FILE_RE, files),
            (_PLS_TITLE_RE, titles),
        ):
            match = pattern.match(line)
            if match:
                sink[int(match.group(1))] = match.group(2).strip()  # type: ignore[index]
        length_match = _PLS_LENGTH_RE.match(line)
        if length_match:
            seconds = int(length_match.group(2))
            if seconds > 0:
                lengths[int(length_match.group(1))] = float(seconds)

    tracks: list[Track] = []
    for index in sorted(files):
        track = _entry_to_track(
            files[index], titles.get(index), lengths.get(index), base_dir
        )
        if track is not None:
            tracks.append(track)
    return None, tracks


def read_playlist_file(path: Path) -> tuple[str | None, list[Track]]:
    """Read an M3U/M3U8/PLS file from disk."""
    try:
        content = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        _log.warning("Could not read playlist %s: %s", path, exc)
        return None, []
    if path.suffix.lower() == ".pls":
        name, tracks = parse_pls(content, base_dir=path.parent)
    else:
        name, tracks = parse_m3u(content, base_dir=path.parent)
    return name or path.stem, tracks


def playlist_to_m3u(playlist: Playlist, *, relative_to: Path | None = None) -> str:
    """Serialise a playlist to an extended M3U document."""
    return playlist.to_m3u(extended=True, relative_to=relative_to)


def write_playlist_file(playlist: Playlist, path: Path, *, relative: bool = False) -> Path:
    """Write ``playlist`` to ``path`` and return the path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    document = playlist_to_m3u(playlist, relative_to=path.parent if relative else None)
    path.write_text(document, encoding="utf-8")
    return path


def _entry_to_track(
    entry: str,
    title: str | None,
    duration: float | None,
    base_dir: Path | None,
) -> Track | None:
    if entry.lower().startswith(("http://", "https://")):
        from kobramusic.youtube.client import extract_video_id, is_youtube_url

        artist, name = _split_title(title, fallback=entry)
        return Track(
            source=TrackSource.YOUTUBE if is_youtube_url(entry) else TrackSource.STREAM,
            remote_id=extract_video_id(entry),
            url=entry,
            title=name,
            artist=artist,
            album="Imported",
            duration=duration,
        )

    path = Path(entry)
    if not path.is_absolute() and base_dir is not None:
        path = (base_dir / path).resolve()
    if not path.exists():
        _log.debug("Playlist entry missing on disk: %s", path)
        return None

    artist, name = _split_title(title, fallback=path.stem)
    return Track(
        source=TrackSource.LOCAL,
        path=path,
        title=name,
        artist=artist,
        album="Unknown Album",
        duration=duration,
    )


def _split_title(title: str | None, *, fallback: str) -> tuple[str, str]:
    """Split ``Artist - Title`` into its parts."""
    if not title:
        return "Unknown Artist", fallback
    for separator in (" — ", " - ", " – "):
        if separator in title:
            artist, _, name = title.partition(separator)
            return artist.strip() or "Unknown Artist", name.strip() or fallback
    return "Unknown Artist", title.strip()
