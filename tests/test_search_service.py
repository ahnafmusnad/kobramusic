"""Tests for SearchService.suggest(): taste-based internet recommendations."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from pathlib import Path

import pytest

from kobramusic.config.schema import Config
from kobramusic.database.connection import Database
from kobramusic.database.repositories import HistoryRepository, SearchHistoryRepository
from kobramusic.events.bus import EventBus
from kobramusic.models.enums import SearchScope, TrackSource
from kobramusic.models.playlist import Playlist
from kobramusic.models.search import SearchResult, SearchResultKind
from kobramusic.models.track import Track
from kobramusic.search.service import SearchService


class _StubYouTube:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.scopes: list[SearchScope] = []

    async def search(
        self,
        query: str,
        *,
        limit: int | None = None,
        scope: SearchScope = SearchScope.YOUTUBE,
    ) -> list[SearchResult]:
        self.calls.append(query)
        self.scopes.append(scope)
        count = min(limit or 3, 3)
        return [
            SearchResult(
                kind=SearchResultKind.TRACK,
                source=TrackSource.YOUTUBE,
                title=f"{query} hit {i}",
                identifier=f"{query}-{i}",
                uploader=f"Artist {query}",
                duration=180.0,
                url=f"https://example.com/watch?v={query}-{i}",
            )
            for i in range(count)
        ]


class _StubLibrary:
    def __init__(self, tracks: list[Track] | None = None) -> None:
        self.tracks = tracks or []

    async def favorites(self) -> list[Track]:
        return self.tracks

    async def most_played(self, limit: int = 20) -> list[Track]:
        return self.tracks[:limit]

    async def recently_played(self, limit: int = 20) -> list[Track]:
        return self.tracks[:limit]


class _StubPlaylists:
    pass


class _NamedPlaylists:
    """Playlist service stub backed by a list of :class:`Playlist` objects."""

    def __init__(self, playlists: list[Playlist]) -> None:
        self._playlists = playlists

    async def all(self) -> list[Playlist]:
        return self._playlists

    async def resolve(self, playlist: Playlist) -> list[Track]:
        return list(playlist.tracks)


@pytest.fixture()
async def database(tmp_path: Path) -> AsyncGenerator[Database, None]:
    db = Database(tmp_path / "suggest.db")
    await db.migrate_async()
    yield db
    db.close()


def _track(*, artist: str, genre: str, favorite: bool = False, rating: int = 0) -> Track:
    return Track(
        source=TrackSource.LOCAL,
        title="Sample",
        artist=artist,
        album="Album",
        genre=genre,
        favorite=favorite,
        rating=rating,
    )


def _service(
    database: Database,
    youtube: _StubYouTube,
    library: _StubLibrary | None = None,
    config: Config | None = None,
    play_history: HistoryRepository | None = None,
) -> SearchService:
    return SearchService(
        library=library or _StubLibrary(),  # type: ignore[arg-type]
        youtube=youtube,  # type: ignore[arg-type]
        playlists=_StubPlaylists(),  # type: ignore[arg-type]
        history=SearchHistoryRepository(database),
        config=config or Config(),
        event_bus=EventBus(name="suggest"),
        play_history=play_history,
    )


def _remote_track(*, title: str, artist: str, video_id: str) -> Track:
    return Track(
        source=TrackSource.YOUTUBE,
        remote_id=video_id,
        title=title,
        artist=artist,
        album="YouTube",
        duration=200.0,
    )


@pytest.mark.asyncio
async def test_suggest_searches_youtube_for_taste_seeds(database: Database) -> None:
    library = _StubLibrary(
        tracks=[
            _track(artist="St4rz", genre="Phonk"),
            _track(artist="Other Artist", genre="Phonk", favorite=True),
        ]
    )
    youtube = _StubYouTube()
    service = _service(database, youtube, library=library)

    results = await service.suggest(limit=6)

    assert youtube.calls, "should have searched YouTube"
    assert "Phonk" in youtube.calls, "top genre should be a seed"
    assert "St4rz" in youtube.calls, "top artist should be a seed"
    assert results, "should return suggestions"
    assert all(r.source is TrackSource.YOUTUBE for r in results)
    assert len(results) <= 6


@pytest.mark.asyncio
async def test_suggest_interleaves_multiple_seeds(database: Database) -> None:
    """Results must come from several seeds, not just the first one."""
    library = _StubLibrary(
        tracks=[
            _track(artist="Artist One", genre="Genre Alpha"),
            _track(artist="Artist Two", genre="Genre Beta"),
        ]
    )
    youtube = _StubYouTube()
    service = _service(database, youtube, library=library)

    results = await service.suggest(limit=6)

    assert len(youtube.calls) >= 3, f"expected multiple seeds, got {youtube.calls}"
    assert len({r.identifier.split("-")[0] for r in results}) >= 3, (
        "suggestions should span more than one seed"
    )


@pytest.mark.asyncio
async def test_suggest_deduplicates_by_identifier(database: Database) -> None:
    library = _StubLibrary(tracks=[_track(artist="Artist", genre="Phonk")])
    youtube = _StubYouTube()
    service = _service(database, youtube, library=library)

    first = await service.suggest(limit=6)

    identifiers = [r.identifier for r in first]
    assert len(identifiers) == len(set(identifiers)), "no duplicate identifiers in one batch"


@pytest.mark.asyncio
async def test_suggest_collapses_title_variants(database: Database) -> None:
    """Different uploads of one song must collapse to a single suggestion."""

    class _VariantYouTube(_StubYouTube):
        async def search(
            self,
            query: str,
            *,
            limit: int | None = None,
            scope: SearchScope = SearchScope.YOUTUBE,
        ) -> list[SearchResult]:
            self.calls.append(query)
            return [
                SearchResult(
                    kind=SearchResultKind.TRACK,
                    source=TrackSource.YOUTUBE,
                    title="Tum Se Hi",
                    identifier="abc-1",
                    url="https://example.com/watch?v=abc-1",
                ),
                SearchResult(
                    kind=SearchResultKind.TRACK,
                    source=TrackSource.YOUTUBE,
                    title="Tum Se Hi (Slowed + Reverb) [Official Video]",
                    identifier="abc-2",
                    url="https://example.com/watch?v=abc-2",
                ),
                SearchResult(
                    kind=SearchResultKind.TRACK,
                    source=TrackSource.YOUTUBE,
                    title="Tum Se Hi (Lyrics)",
                    identifier="abc-3",
                    url="https://example.com/watch?v=abc-3",
                ),
                SearchResult(
                    kind=SearchResultKind.TRACK,
                    source=TrackSource.YOUTUBE,
                    title="Different Song",
                    identifier="abc-4",
                    url="https://example.com/watch?v=abc-4",
                ),
            ]

    library = _StubLibrary(tracks=[_track(artist="Artist", genre="Tum Se Hi")])
    youtube = _VariantYouTube()
    service = _service(database, youtube, library=library)

    results = await service.suggest(limit=8)

    titles = [r.title for r in results]
    assert "Tum Se Hi" in titles
    assert not any("Slowed" in t or "Lyrics" in t for t in titles), titles
    assert "Different Song" in titles
    assert len(results) == 2, titles


@pytest.mark.asyncio
async def test_suggest_returns_empty_without_signals(database: Database) -> None:
    youtube = _StubYouTube()
    service = _service(database, youtube)
    assert await service.suggest(limit=4) == []
    assert not youtube.calls


@pytest.mark.asyncio
async def test_suggest_uses_search_history_as_fallback(database: Database) -> None:
    history = SearchHistoryRepository(database)
    await history.record("something to listen to")

    youtube = _StubYouTube()
    service = _service(database, youtube)

    results = await service.suggest(limit=4)

    assert "something to listen to" in youtube.calls
    assert results


@pytest.mark.asyncio
async def test_suggest_respects_youtube_disabled(database: Database) -> None:
    library = _StubLibrary(tracks=[_track(artist="Artist", genre="Phonk")])
    config = Config()
    config.youtube.enabled = False
    youtube = _StubYouTube()
    service = _service(database, youtube, library=library, config=config)

    assert await service.suggest(limit=4) == []
    assert not youtube.calls


@pytest.mark.asyncio
async def test_suggest_survives_query_failure(database: Database) -> None:
    library = _StubLibrary(
        tracks=[
            _track(artist="Good Artist", genre="Broken Genre"),
            _track(artist="Also Good", genre="Broken Genre"),
        ]
    )

    class _FlakyYouTube(_StubYouTube):
        async def search(
            self,
            query: str,
            *,
            limit: int | None = None,
            scope: SearchScope = SearchScope.YOUTUBE,
        ) -> list[SearchResult]:
            self.calls.append(query)
            if "broken" in query.casefold():
                raise RuntimeError("network down")
            return await super().search(query, limit=limit, scope=scope)

    youtube = _FlakyYouTube()
    service = _service(database, youtube, library=library)
    results = await service.suggest(limit=20)

    assert results, "should still return results from the working seeds"
    assert "Good Artist" in youtube.calls


@pytest.mark.asyncio
async def test_search_does_not_include_local_library_tracks(database: Database) -> None:
    """Unified search must not surface local audio files (local is its own view)."""

    class _OnlyYouTube(_StubYouTube):
        async def search(
            self,
            query: str,
            *,
            limit: int | None = None,
            scope: SearchScope = SearchScope.YOUTUBE,
        ) -> list[SearchResult]:
            self.calls.append(query)
            return [
                SearchResult(
                    kind=SearchResultKind.TRACK,
                    source=TrackSource.YOUTUBE,
                    title=f"Remote {query}",
                    identifier=f"yt-{query}",
                )
            ]

    youtube = _OnlyYouTube()
    library = _StubLibrary(tracks=[_track(artist="Local Artist", genre="Local Genre")])
    service = _service(database, youtube, library=library)

    response = await service.search("anything", scope=SearchScope.ALL, limit=10)

    assert response.results, "should return remote results"
    assert all(r.source is not TrackSource.LOCAL for r in response.results)
    assert all("Remote" in r.title for r in response.results)


@pytest.mark.asyncio
async def test_search_finds_tracks_saved_in_playlists(database: Database) -> None:
    """Searching must surface songs saved inside playlists, with playlist context."""

    saved = _remote_track(title="Midnight Drive", artist="Neon Lanes", video_id="md-1")
    playlist = Playlist(name="Road Trip", tracks=[saved])
    playlist.refresh_totals()

    youtube = _StubYouTube()
    service = SearchService(
        library=_StubLibrary(),  # type: ignore[arg-type]
        youtube=youtube,  # type: ignore[arg-type]
        playlists=_NamedPlaylists([playlist]),  # type: ignore[arg-type]
        history=SearchHistoryRepository(database),
        config=Config(),
        event_bus=EventBus(name="suggest"),
    )

    response = await service.search("Midnight Drive", scope=SearchScope.ALL, limit=10)

    hits = [r for r in response.results if r.title == "Midnight Drive"]
    assert hits, "the song saved in the playlist should appear"
    hit = hits[0]
    assert hit.kind is SearchResultKind.VIDEO
    assert hit.subtitle == "in Road Trip"
    assert hit.track is not None and hit.track.remote_id == "md-1"

    # Playlist names still match as containers.
    playlist_hits = await service.search("Road Trip", scope=SearchScope.ALL, limit=10)
    assert any(r.kind is SearchResultKind.PLAYLIST and r.title == "Road Trip"
               for r in playlist_hits.results)


@pytest.mark.asyncio
async def test_search_all_prefers_music_scope(database: Database) -> None:
    """ALL scope must search YT Music when prefer_music is enabled."""
    youtube = _StubYouTube()
    service = _service(database, youtube)

    await service.search("hello", scope=SearchScope.ALL, limit=10)

    assert youtube.scopes, "should have called the YouTube client"
    assert youtube.scopes[0] is SearchScope.YOUTUBE_MUSIC, youtube.scopes


@pytest.mark.asyncio
async def test_search_all_respects_prefer_music_off(database: Database) -> None:
    """ALL scope must search plain YouTube when prefer_music is disabled."""
    config = Config()
    config.youtube.prefer_music = False
    youtube = _StubYouTube()
    service = _service(database, youtube, config=config)

    await service.search("hello", scope=SearchScope.ALL, limit=10)

    assert youtube.scopes, "should have called the YouTube client"
    assert youtube.scopes[0] is SearchScope.YOUTUBE, youtube.scopes


@pytest.mark.asyncio
async def test_suggest_uses_play_history_for_youtube_only_users(database: Database) -> None:
    """Users without a local library still get seeds from their play history."""
    history = HistoryRepository(database)
    for index in range(4):
        await history.record(
            _remote_track(title=f"Song {index}", artist="St4rz", video_id=f"vid-{index}"),
            seconds=190.0,
            completed=True,
        )

    youtube = _StubYouTube()
    service = _service(database, youtube, play_history=history)

    results = await service.suggest(limit=6)

    assert "St4rz" in youtube.calls, "artist from play history should be a seed"
    assert results
    assert all(r.source is TrackSource.YOUTUBE for r in results)


@pytest.mark.asyncio
async def test_suggest_does_not_resurface_just_played_song(database: Database) -> None:
    """A song the user just played must not be suggested again right away."""

    class _ReturnHeard(_StubYouTube):
        async def search(
            self,
            query: str,
            *,
            limit: int | None = None,
            scope: SearchScope = SearchScope.YOUTUBE,
        ) -> list[SearchResult]:
            self.calls.append(query)
            return [
                SearchResult(
                    kind=SearchResultKind.TRACK,
                    source=TrackSource.YOUTUBE,
                    title="Heard It",
                    identifier="h-1",
                    uploader="Heard Artist",
                    url="https://example.com/watch?v=h-1",
                ),
                SearchResult(
                    kind=SearchResultKind.TRACK,
                    source=TrackSource.YOUTUBE,
                    title="Fresh Track",
                    identifier="f-1",
                    uploader="Other Artist",
                    url="https://example.com/watch?v=f-1",
                ),
            ]

    history = HistoryRepository(database)
    await history.record(
        _remote_track(title="Heard It", artist="Heard Artist", video_id="recent"),
        seconds=190.0,
        completed=True,
    )

    youtube = _ReturnHeard()
    service = _service(database, youtube, play_history=history)

    results = await service.suggest(limit=6)

    titles = [r.title for r in results]
    assert "Fresh Track" in titles
    assert "Heard It" not in titles


@pytest.mark.asyncio
async def test_suggest_caps_artist_per_batch(database: Database) -> None:
    """No single artist may fill the whole section."""

    class _SameArtist(_StubYouTube):
        async def search(
            self,
            query: str,
            *,
            limit: int | None = None,
            scope: SearchScope = SearchScope.YOUTUBE,
        ) -> list[SearchResult]:
            self.calls.append(query)
            return [
                SearchResult(
                    kind=SearchResultKind.TRACK,
                    source=TrackSource.YOUTUBE,
                    title=f"{query} {letter}",
                    identifier=f"{query}-{letter}",
                    uploader="One Artist",
                    url=f"https://example.com/watch?v={query}-{letter}",
                )
                for letter in ("A", "B", "C")
            ]

    library = _StubLibrary(tracks=[_track(artist="Seed", genre="Genre")])
    youtube = _SameArtist()
    service = _service(database, youtube, library=library)

    results = await service.suggest(limit=6)

    uploaders = [r.uploader for r in results if r.uploader]
    assert uploaders.count("One Artist") <= 2, uploaders


@pytest.mark.asyncio
async def test_suggest_rotates_with_cooldown(database: Database) -> None:
    """A second refresh must not repeat the previous batch's songs."""

    class _RotatingYouTube(_StubYouTube):
        def __init__(self) -> None:
            super().__init__()
            self.round = 0

        async def search(
            self,
            query: str,
            *,
            limit: int | None = None,
            scope: SearchScope = SearchScope.YOUTUBE,
        ) -> list[SearchResult]:
            self.calls.append(query)
            marker = f"r{self.round}"
            return [
                SearchResult(
                    kind=SearchResultKind.TRACK,
                    source=TrackSource.YOUTUBE,
                    title=f"{query} {marker} {letter}",
                    identifier=f"{query}-{marker}-{letter}",
                    uploader=f"Artist {letter}",
                    url=f"https://example.com/watch?v={query}-{marker}-{letter}",
                )
                for letter in ("A", "B")
            ]

    library = _StubLibrary(tracks=[_track(artist="Artist", genre="Genre")])
    youtube = _RotatingYouTube()
    service = _service(database, youtube, library=library)

    first = await service.suggest(limit=4)
    youtube.round = 1
    second = await service.suggest(limit=4)

    first_titles = {r.title for r in first}
    second_titles = {r.title for r in second}
    assert first_titles, "first batch should not be empty"
    assert first_titles.isdisjoint(second_titles), "cooldown should rotate songs"


@pytest.mark.asyncio
async def test_suggest_includes_trending_discovery(database: Database) -> None:
    """Trending videos make up part of the mix."""

    class _TrendingYouTube(_StubYouTube):
        async def trending(self, *, limit: int = 25) -> list[SearchResult]:
            self.trending_calls = getattr(self, "trending_calls", 0) + 1
            return [
                SearchResult(
                    kind=SearchResultKind.TRACK,
                    source=TrackSource.YOUTUBE,
                    title=f"Trending {index}",
                    identifier=f"tr-{index}",
                    uploader="Trending Artist",
                    url=f"https://example.com/watch?v=tr-{index}",
                )
                for index in range(3)
            ]

    library = _StubLibrary(tracks=[_track(artist="Artist", genre="Genre")])
    youtube = _TrendingYouTube()
    service = _service(database, youtube, library=library)

    results = await service.suggest(limit=6)

    assert getattr(youtube, "trending_calls", 0) >= 1
    assert any("Trending" in r.title for r in results), "trending discovery should appear"
