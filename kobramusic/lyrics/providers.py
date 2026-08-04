"""Lyrics providers.

Providers are tried in the order configured by the user.  Each returns either
a :class:`~kobramusic.models.lyrics.Lyrics` document or ``None``; raising is
reserved for genuine errors (network down), not for "no match".
"""

from __future__ import annotations

import contextlib
from abc import ABC, abstractmethod
from pathlib import Path

import httpx

from kobramusic.constants import USER_AGENT
from kobramusic.errors import NetworkError
from kobramusic.models.lyrics import Lyrics
from kobramusic.models.track import Track
from kobramusic.utils.async_utils import run_blocking
from kobramusic.utils.logging import get_logger

_log = get_logger("lyrics.providers")


class LyricsProvider(ABC):
    """Interface implemented by every lyrics source."""

    name: str = "provider"
    #: Providers that need the network are skipped in offline mode.
    requires_network: bool = False

    @abstractmethod
    async def fetch(self, track: Track) -> Lyrics | None: ...


class LocalFileProvider(LyricsProvider):
    """Reads a sidecar ``.lrc`` or ``.txt`` next to the audio file."""

    name = "local"

    async def fetch(self, track: Track) -> Lyrics | None:
        candidates: list[Path] = []
        if track.lyrics_path is not None:
            candidates.append(track.lyrics_path)
        if track.path is not None:
            candidates.extend(
                [track.path.with_suffix(".lrc"), track.path.with_suffix(".txt")]
            )
        for candidate in candidates:
            if not candidate.is_file():
                continue
            content = await run_blocking(
                lambda p=candidate: p.read_text(encoding="utf-8", errors="replace")
            )
            lyrics = Lyrics.parse(content, source=self.name)
            if not lyrics.is_empty:
                _log.debug("Loaded lyrics from %s", candidate)
                return lyrics
        return None


class EmbeddedLyricsProvider(LyricsProvider):
    """Reads USLT / ``©lyr`` / ``LYRICS`` tags embedded in the audio file."""

    name = "embedded"

    async def fetch(self, track: Track) -> Lyrics | None:
        if track.path is None or not track.path.is_file():
            return None
        text = await run_blocking(self._read, track.path, pool="metadata")
        if not text:
            return None
        return Lyrics.parse(text, source=self.name)

    @staticmethod
    def _read(path: Path) -> str | None:
        from mutagen import File as MutagenFile
        from mutagen.id3 import ID3

        with contextlib.suppress(Exception):
            audio = MutagenFile(str(path))
            if audio is None:
                return None
            tags = getattr(audio, "tags", None)
            if isinstance(tags, ID3) or hasattr(tags, "getall"):
                frames = tags.getall("USLT") if tags else []
                if frames:
                    return str(frames[0].text)
            if tags is not None:
                for key in ("lyrics", "LYRICS", "\xa9lyr", "unsyncedlyrics"):
                    with contextlib.suppress(Exception):
                        value = tags.get(key)
                        if value:
                            return str(value[0] if isinstance(value, list) else value)
        return None


class LrcLibProvider(LyricsProvider):
    """Fetches synced lyrics from the community LRCLIB database."""

    name = "lrclib"
    requires_network = True
    BASE_URL = "https://lrclib.net/api"

    def __init__(self, *, timeout: float = 10.0, verify_ssl: bool = True) -> None:
        self._timeout = timeout
        self._verify = verify_ssl

    async def fetch(self, track: Track) -> Lyrics | None:
        params = {
            "artist_name": track.display_artist,
            "track_name": track.display_title,
            "album_name": track.album if track.album != "Unknown Album" else "",
        }
        if track.duration:
            params["duration"] = str(int(track.duration))

        try:
            async with httpx.AsyncClient(
                timeout=self._timeout,
                verify=self._verify,
                headers={"User-Agent": f"Kobramusic ({USER_AGENT})"},
            ) as client:
                response = await client.get(f"{self.BASE_URL}/get", params=params)
                if response.status_code == 404:
                    payload = await self._search(client, track)
                elif response.status_code >= 400:
                    return None
                else:
                    payload = response.json()
        except httpx.HTTPError as exc:
            raise NetworkError(
                "Could not reach the lyrics service",
                hint="Check your internet connection.",
                cause=exc,
            ) from exc

        if not payload:
            return None
        synced = payload.get("syncedLyrics")
        plain = payload.get("plainLyrics")
        text = synced or plain
        if not text:
            return None
        lyrics = Lyrics.parse(text, source=self.name)
        lyrics.title = payload.get("trackName") or track.display_title
        lyrics.artist = payload.get("artistName") or track.display_artist
        lyrics.album = payload.get("albumName")
        return lyrics

    async def _search(self, client: httpx.AsyncClient, track: Track) -> dict | None:
        response = await client.get(
            f"{self.BASE_URL}/search",
            params={"q": f"{track.display_artist} {track.display_title}"},
        )
        if response.status_code >= 400:
            return None
        candidates = response.json()
        if not isinstance(candidates, list) or not candidates:
            return None
        # Prefer the candidate whose duration is closest to ours.
        if track.duration:
            candidates.sort(
                key=lambda item: abs((item.get("duration") or 0) - (track.duration or 0))
            )
        return candidates[0]


def build_providers(
    names: list[str], *, timeout: float = 10.0, verify_ssl: bool = True
) -> list[LyricsProvider]:
    """Instantiate providers named in the configuration, preserving order."""
    registry: dict[str, LyricsProvider] = {
        LocalFileProvider.name: LocalFileProvider(),
        EmbeddedLyricsProvider.name: EmbeddedLyricsProvider(),
        LrcLibProvider.name: LrcLibProvider(timeout=timeout, verify_ssl=verify_ssl),
    }
    providers = [registry[name] for name in names if name in registry]
    if not providers:
        providers = [LocalFileProvider(), EmbeddedLyricsProvider()]
    return providers
