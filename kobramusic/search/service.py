"""Unified search across the local library and remote providers.

Local results are produced first and returned immediately; the remote query
runs concurrently and is merged in when it lands.  That is what makes typing
feel instantaneous even on a slow connection.
"""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING

from kobramusic.config.schema import Config
from kobramusic.database.repositories import HistoryRepository, SearchHistoryRepository
from kobramusic.errors import KobramusicError
from kobramusic.events.bus import EventBus
from kobramusic.events.types import SearchCompleted, SearchFailed, SearchStarted
from kobramusic.library.service import LibraryService
from kobramusic.models.enums import SearchScope, TrackSource
from kobramusic.models.playlist import Playlist
from kobramusic.models.search import SearchResponse, SearchResult, SearchResultKind
from kobramusic.playlist.service import PlaylistService
from kobramusic.recommendations.engine import RecommendationEngine
from kobramusic.utils.async_utils import TaskRegistry
from kobramusic.utils.fuzzy import fuzzy_filter
from kobramusic.utils.logging import get_logger
from kobramusic.youtube.client import (
    YouTubeClient,
    extract_playlist_id,
    extract_video_id,
    is_url,
    is_youtube_url,
)

if TYPE_CHECKING:
    from kobramusic.database.connection import Database

_log = get_logger("search.service")

#: Playlist track search caps: skip huge playlists, keep a few hits per playlist.
_MAX_TRACKS_PER_PLAYLIST = 500
_TRACK_MATCHES_PER_PLAYLIST = 4


class SearchService:
    """Runs a query against every enabled source and merges the results."""

    def __init__(
        self,
        *,
        library: LibraryService,
        youtube: YouTubeClient,
        playlists: PlaylistService,
        history: SearchHistoryRepository,
        config: Config,
        event_bus: EventBus,
        play_history: HistoryRepository | None = None,
        database: Database | None = None,
    ) -> None:
        self._library = library
        self._youtube = youtube
        self._playlists = playlists
        self._history = history
        self._config = config
        self._bus = event_bus
        self._tasks = TaskRegistry("search-history")
        self._engine: RecommendationEngine | None = None
        self._play_history = play_history
        self._database = database

    def _remember(self, query: str, scope: SearchScope) -> None:
        """Persist the query (best-effort) so home can suggest from it."""
        if len(query) < 2 or is_url(query):
            return
        self._tasks.spawn(self._history.record(query, scope=scope.value), name="record")

    def _recommendation_engine(self) -> RecommendationEngine:
        if self._engine is None:
            self._engine = RecommendationEngine(
                library=self._library,
                youtube=self._youtube,
                play_history=self._play_history,
                search_history=self._history,
                config=self._config,
                database=self._database,
            )
        return self._engine

    async def suggest(self, *, limit: int = 8) -> list[SearchResult]:
        """Internet recommendations driven by the user's listening taste.

        Delegates to the recommendation engine, which blends weighted signals
        (listening history, favourites, recent plays, search history and
        trending), collapses upload variants of the same song into a single
        canonical identity, caps the number of picks per artist and keeps a
        cooldown so suggestions stay fresh across refreshes.  This is what
        powers the "Suggested for you" section on Home.
        """
        return await self._recommendation_engine().suggest(limit=limit)

    async def search(
        self,
        query: str,
        *,
        scope: SearchScope = SearchScope.ALL,
        limit: int = 60,
    ) -> SearchResponse:
        cleaned = (query or "").strip()
        response = SearchResponse(query=cleaned)
        if not cleaned:
            return response

        self._bus.publish(SearchStarted(query=cleaned, scope=scope))
        started = time.monotonic()

        if is_url(cleaned):
            response = await self._search_url(cleaned)
            response.elapsed = time.monotonic() - started
            self._bus.publish(SearchCompleted(response=response, scope=scope))
            return response

        self._remember(cleaned, scope)

        tasks: list[asyncio.Task[list[SearchResult]]] = []
        if scope in {SearchScope.ALL, SearchScope.PLAYLISTS}:
            tasks.append(asyncio.create_task(self._search_playlists(cleaned)))
        if self._config.youtube.enabled and scope.is_remote:
            tasks.append(asyncio.create_task(self._search_youtube(cleaned, scope, limit)))

        gathered = await asyncio.gather(*tasks, return_exceptions=True)
        results: list[SearchResult] = []
        for outcome in gathered:
            if isinstance(outcome, BaseException):
                message = (
                    outcome.message if isinstance(outcome, KobramusicError) else str(outcome)
                )
                response.errors.append(message)
                _log.warning("Search source failed: %s", message)
                continue
            results.extend(outcome)

        results.sort(key=lambda r: -r.score)
        response.results = results[:limit]
        response.truncated = len(results) > limit
        response.elapsed = time.monotonic() - started

        if response.errors and not response.results:
            self._bus.publish(
                SearchFailed(query=cleaned, message=response.errors[0], scope=scope)
            )
        else:
            self._bus.publish(SearchCompleted(response=response, scope=scope))
        return response

    # ------------------------------------------------------------- sources --
    async def _search_playlists(self, query: str) -> list[SearchResult]:
        playlists: list[Playlist] = await self._playlists.all()
        out: list[SearchResult] = []
        for playlist, match in fuzzy_filter(query, playlists, key=lambda p: p.name, limit=6):
            out.append(
                SearchResult(
                    kind=SearchResultKind.PLAYLIST,
                    source=TrackSource.LOCAL,
                    title=playlist.name,
                    identifier=str(playlist.id),
                    subtitle=playlist.subtitle,
                    item_count=playlist.track_count,
                    score=760.0 + match.score,
                )
            )

        seen_tracks: set[str] = set()
        for playlist in playlists:
            if playlist.is_folder:
                continue
            if playlist.track_count > _MAX_TRACKS_PER_PLAYLIST:
                continue
            try:
                tracks = await self._playlists.resolve(playlist)
            except Exception:  # pragma: no cover - defensive
                _log.debug("Could not resolve playlist %r for search", playlist.name)
                continue
            for track, match in fuzzy_filter(
                query,
                tracks,
                key=lambda t: t.display_title,
                secondary_key=lambda t: t.display_artist,
                limit=_TRACK_MATCHES_PER_PLAYLIST,
            ):
                uid = track.uid or f"{track.source.value}:{track.remote_id or track.title}"
                if uid in seen_tracks:
                    continue
                seen_tracks.add(uid)
                out.append(
                    SearchResult(
                        kind=SearchResultKind.TRACK if track.is_local else SearchResultKind.VIDEO,
                        source=track.source,
                        title=track.display_title,
                        identifier=str(track.path)
                        if track.path
                        else (track.remote_id or track.uid or track.title),
                        subtitle=f"in {playlist.name}",
                        uploader=track.display_artist,
                        duration=track.duration,
                        url=track.url,
                        score=750.0 + match.score,
                        track=track,
                        extra={"playlist_names": [playlist.name]},
                    )
                )
        return out

    async def _search_youtube(
        self, query: str, scope: SearchScope, limit: int
    ) -> list[SearchResult]:
        use_music = scope is SearchScope.YOUTUBE_MUSIC or (
            scope is SearchScope.ALL and self._config.youtube.prefer_music
        )
        remote_scope = SearchScope.YOUTUBE_MUSIC if use_music else SearchScope.YOUTUBE
        results = await self._youtube.search(query, limit=limit, scope=remote_scope)
        for rank, result in enumerate(results):
            result.score = 500.0 - rank
        return results

    async def _search_url(self, url: str) -> SearchResponse:
        """Turn a pasted URL directly into an actionable result."""
        response = SearchResponse(query=url)
        if not is_youtube_url(url):
            response.results = [
                SearchResult(
                    kind=SearchResultKind.URL,
                    source=TrackSource.STREAM,
                    title=url,
                    identifier=url,
                    subtitle="Direct stream",
                    url=url,
                    score=1000.0,
                )
            ]
            return response

        playlist_id = extract_playlist_id(url)
        video_id = extract_video_id(url)
        try:
            if playlist_id and not video_id:
                title, entries = await self._youtube.playlist(url, limit=200)
                response.results = [
                    SearchResult(
                        kind=SearchResultKind.PLAYLIST,
                        source=TrackSource.YOUTUBE,
                        title=title,
                        identifier=playlist_id,
                        subtitle=f"{len(entries)} items",
                        item_count=len(entries),
                        url=url,
                        score=1000.0,
                    ),
                    *entries,
                ]
                return response
            if video_id:
                metadata = await self._youtube.metadata(video_id)
                response.results = [
                    SearchResult(
                        kind=SearchResultKind.VIDEO,
                        source=TrackSource.YOUTUBE,
                        title=metadata.get("title") or video_id,
                        identifier=video_id,
                        uploader=metadata.get("uploader") or metadata.get("channel"),
                        duration=metadata.get("duration"),
                        view_count=metadata.get("view_count"),
                        thumbnail_url=metadata.get("thumbnail"),
                        url=metadata.get("webpage_url") or url,
                        is_live=bool(metadata.get("is_live")),
                        score=1000.0,
                    )
                ]
                return response
        except KobramusicError as exc:
            response.errors.append(exc.message)
        return response
