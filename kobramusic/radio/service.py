"""Expand a seed track into a stream of similar songs.

Local tracks have no video id to derive a radio mix from, so they are used as a
search query against YouTube Music instead.  Remote tracks first try YouTube's
built-in *auto-mix* playlist (``RD<video-id>``); when that comes up empty, they
fall back to a title/artist search, keeping the radio alive in degraded cases.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from kobramusic.models.enums import SearchScope, TrackSource
from kobramusic.models.search import SearchResult, SearchResultKind
from kobramusic.models.track import Track
from kobramusic.utils.logging import get_logger

if TYPE_CHECKING:
    from kobramusic.config.schema import Config
    from kobramusic.youtube.client import YouTubeClient

_log = get_logger("radio.service")


class RadioService:
    """Builds a list of tracks that sound like the seed track."""

    def __init__(self, *, youtube: YouTubeClient, config: Config) -> None:
        self._youtube = youtube
        self._config = config

    async def expand(self, seed: Track, limit: int = 25) -> list[Track]:
        """Return up to ``limit`` playable tracks related to ``seed``."""
        if not self._config.youtube.enabled:
            return []
        if limit <= 0:
            return []

        results = await self._related_results(seed, limit)
        tracks: list[Track] = []
        seen: set[str] = set()
        for result in results:
            if result.kind is not SearchResultKind.VIDEO:
                continue
            if result.kind.is_container or not result.identifier:
                continue
            if result.identifier in seen:
                continue
            seen.add(result.identifier)
            tracks.append(result.to_track())
            if len(tracks) >= limit:
                break
        _log.info("Radio expanded %r into %d tracks", seed.display_name, len(tracks))
        return tracks

    # ------------------------------------------------------------ internals --
    async def _related_results(self, seed: Track, limit: int) -> list[SearchResult]:
        if seed.source in {TrackSource.YOUTUBE, TrackSource.YOUTUBE_MUSIC} and seed.remote_id:
            try:
                related = await self._youtube.related(seed.remote_id, limit=limit + 4)
            except Exception as exc:  # pragma: no cover - network hiccup
                _log.debug("Auto-mix unavailable for %s: %s", seed.remote_id, exc)
                related = []
            if related:
                return related
        query = self._search_query(seed)
        if not query:
            return []
        try:
            return await self._youtube.search(
                query, limit=limit, scope=SearchScope.YOUTUBE_MUSIC
            )
        except Exception as exc:  # pragma: no cover - network hiccup
            _log.debug("Radio search failed for %r: %s", query, exc)
            return []

    @staticmethod
    def _search_query(seed: Track) -> str:
        parts = [part for part in (seed.artist, seed.title) if part and part.strip()]
        return " ".join(parts).strip()
