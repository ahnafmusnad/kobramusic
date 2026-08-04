"""Lyrics lookup, caching and persistence."""

from __future__ import annotations

from pathlib import Path

from kobramusic.cache.manager import NS_LYRICS, CacheManager
from kobramusic.config.schema import Config
from kobramusic.errors import KobramusicError
from kobramusic.events.bus import EventBus
from kobramusic.events.types import LyricsLoaded, LyricsUnavailable
from kobramusic.lyrics.providers import LyricsProvider, build_providers
from kobramusic.models.lyrics import Lyrics
from kobramusic.models.track import Track
from kobramusic.utils.async_utils import TaskRegistry, run_blocking
from kobramusic.utils.logging import get_logger
from kobramusic.utils.text import slugify

_log = get_logger("lyrics.service")


class LyricsService:
    """Resolves lyrics for a track and publishes the outcome."""

    def __init__(
        self,
        *,
        config: Config,
        cache: CacheManager,
        event_bus: EventBus,
        lyrics_dir: Path,
        providers: list[LyricsProvider] | None = None,
    ) -> None:
        self._config = config
        self._cache = cache
        self._bus = event_bus
        self._dir = lyrics_dir
        self._dir.mkdir(parents=True, exist_ok=True)
        self._providers = providers or build_providers(
            config.lyrics.providers,
            timeout=config.network.timeout,
            verify_ssl=config.network.verify_ssl,
        )
        self._tasks = TaskRegistry("lyrics")
        self._current: Lyrics | None = None
        self._current_uid: str | None = None

    @property
    def current(self) -> Lyrics | None:
        return self._current

    def load_for(self, track: Track) -> None:
        """Kick off an asynchronous lookup (safe to call on every track change)."""
        if not self._config.lyrics.enabled:
            return
        if track.uid == self._current_uid and self._current is not None:
            self._bus.publish(
                LyricsLoaded(
                    track_uid=track.uid,
                    lyrics=self._current,
                    provider=self._current.source,
                )
            )
            return
        self._current = None
        self._current_uid = track.uid
        self._tasks.spawn(self._resolve(track), name="lyrics")

    async def fetch(self, track: Track) -> Lyrics | None:
        """Resolve lyrics, consulting the cache first."""
        key = slugify(f"{track.display_artist}-{track.display_title}")
        cached = await self._cache.get(NS_LYRICS, key)
        if cached:
            return Lyrics.from_dict(cached)

        for provider in self._providers:
            if provider.requires_network and not self._config.lyrics.auto_fetch:
                continue
            try:
                lyrics = await provider.fetch(track)
            except KobramusicError as exc:
                _log.debug("Lyrics provider %s failed: %s", provider.name, exc.message)
                continue
            except Exception:  # pragma: no cover
                _log.exception("Lyrics provider %s crashed", provider.name)
                continue
            if lyrics is None or lyrics.is_empty:
                continue
            if self._config.lyrics.prefer_synced and not lyrics.is_synced:
                # Keep looking for a synced version, but remember this one.
                fallback = lyrics
                for other in self._providers[self._providers.index(provider) + 1 :]:
                    try:
                        better = await other.fetch(track)
                    except Exception:
                        continue
                    if better is not None and better.is_synced:
                        lyrics = better
                        break
                else:
                    lyrics = fallback
            lyrics.offset += self._config.lyrics.offset
            await self._cache.set(NS_LYRICS, key, lyrics.to_dict())
            if self._config.lyrics.save_fetched and provider.requires_network:
                await self._save_sidecar(track, lyrics)
            return lyrics
        return None

    async def _resolve(self, track: Track) -> None:
        lyrics = await self.fetch(track)
        if track.uid != self._current_uid:
            return  # the user moved on
        if lyrics is None:
            self._bus.publish(LyricsUnavailable(track_uid=track.uid))
            return
        self._current = lyrics
        self._bus.publish(
            LyricsLoaded(track_uid=track.uid, lyrics=lyrics, provider=lyrics.source)
        )

    async def _save_sidecar(self, track: Track, lyrics: Lyrics) -> None:
        target = (
            track.path.with_suffix(".lrc")
            if track.is_local and track.path is not None
            else self._dir / f"{slugify(track.display_name)}.lrc"
        )
        try:
            await run_blocking(target.write_text, lyrics.to_lrc(), encoding="utf-8")
            track.lyrics_path = target
        except OSError as exc:
            _log.debug("Could not save lyrics to %s: %s", target, exc)

    async def save_edited(self, track: Track, content: str) -> Lyrics:
        """Persist manually edited lyrics and make them current."""
        lyrics = Lyrics.parse(content, source="manual")
        self._current = lyrics
        self._current_uid = track.uid
        await self._save_sidecar(track, lyrics)
        await self._cache.set(
            NS_LYRICS,
            slugify(f"{track.display_artist}-{track.display_title}"),
            lyrics.to_dict(),
        )
        self._bus.publish(
            LyricsLoaded(track_uid=track.uid, lyrics=lyrics, provider="manual")
        )
        return lyrics

    def adjust_offset(self, delta: float) -> float:
        if self._current is not None:
            self._current.shift(delta)
            return self._current.offset
        return 0.0

    async def shutdown(self) -> None:
        await self._tasks.shutdown()
