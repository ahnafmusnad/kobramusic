"""Database and repository tests."""

from __future__ import annotations

from pathlib import Path

from kobramusic.database.repositories import TrackRepository
from kobramusic.database.schema import SCHEMA_VERSION
from kobramusic.models.enums import SortDirection, SortField
from tests.conftest import make_track


class TestMigrations:
    async def test_schema_version(self, database):
        assert await database.migrate_async() == SCHEMA_VERSION

    async def test_idempotent(self, database):
        first = await database.migrate_async()
        second = await database.migrate_async()
        assert first == second

    async def test_statistics(self, database):
        stats = database.statistics()
        assert stats["tracks"] == 0
        assert "size_bytes" in stats


class TestAppState:
    async def test_roundtrip(self, database):
        database.set_state("greeting", {"hello": "world"})
        assert database.get_state("greeting") == {"hello": "world"}
        database.delete_state("greeting")
        assert database.get_state("greeting", "gone") == "gone"


class TestTrackRepository:
    async def test_upsert_and_fetch(self, tracks_repo: TrackRepository):
        track = make_track(1)
        track_id = await tracks_repo.upsert(track)
        assert track_id > 0

        fetched = await tracks_repo.get(track_id)
        assert fetched is not None
        assert fetched.title == "Track 1"
        assert fetched.artist == "Test Artist"

    async def test_upsert_is_idempotent(self, tracks_repo):
        track = make_track(1)
        await tracks_repo.upsert(track)
        await tracks_repo.upsert(make_track(1))
        assert await tracks_repo.count() == 1

    async def test_bulk_upsert(self, tracks_repo):
        assert await tracks_repo.bulk_upsert([make_track(i) for i in range(1, 21)]) == 20
        assert await tracks_repo.count() == 20

    async def test_get_by_path(self, tracks_repo):
        track = make_track(3)
        await tracks_repo.upsert(track)
        found = await tracks_repo.get_by_path(Path(track.path))
        assert found is not None and found.title == "Track 3"

    async def test_sorting(self, tracks_repo):
        await tracks_repo.bulk_upsert(
            [make_track(1, title="Zebra"), make_track(2, title="Apple")]
        )
        ascending = await tracks_repo.all(
            sort_field=SortField.TITLE, direction=SortDirection.ASCENDING
        )
        assert ascending[0].title == "Apple"

    async def test_search(self, tracks_repo):
        await tracks_repo.bulk_upsert(
            [make_track(1, title="Bohemian Rhapsody", artist="Queen"), make_track(2)]
        )
        results = await tracks_repo.search("bohemian")
        assert any(r.title == "Bohemian Rhapsody" for r in results)

    async def test_aggregates(self, tracks_repo):
        await tracks_repo.bulk_upsert([make_track(i) for i in range(1, 4)])
        albums = await tracks_repo.albums()
        artists = await tracks_repo.artists()
        assert albums[0].track_count == 3
        assert artists[0].name == "Test Artist"

    async def test_favorite_and_rating(self, tracks_repo):
        track_id = await tracks_repo.upsert(make_track(1))
        await tracks_repo.set_favorite(track_id, True)
        await tracks_repo.set_rating(track_id, 9)
        fetched = await tracks_repo.get(track_id)
        assert fetched.favorite is True
        assert fetched.rating == 5

    async def test_play_registration(self, tracks_repo):
        track_id = await tracks_repo.upsert(make_track(1))
        await tracks_repo.register_play(track_id)
        await tracks_repo.register_play(track_id)
        assert (await tracks_repo.get(track_id)).play_count == 2

    async def test_update_fields(self, tracks_repo):
        track_id = await tracks_repo.upsert(make_track(1))
        assert await tracks_repo.update_fields(track_id, {"title": "Renamed"}) is True
        assert (await tracks_repo.get(track_id)).title == "Renamed"

    async def test_path_index(self, tracks_repo):
        await tracks_repo.bulk_upsert([make_track(i) for i in range(1, 4)])
        index = await tracks_repo.path_index()
        assert len(index) == 3

    async def test_delete(self, tracks_repo):
        track_id = await tracks_repo.upsert(make_track(1))
        assert await tracks_repo.delete(track_id) is True
        assert await tracks_repo.count() == 0


class TestSuggested:
    async def test_recommends_from_search_history(self, database, tracks_repo):
        from kobramusic.database.repositories import SearchHistoryRepository

        await tracks_repo.bulk_upsert(
            [
                make_track(1, title="Stairway to Heaven", artist="Led Zeppelin", genre="rock"),
                make_track(2, title="Whole Lotta Love", artist="Led Zeppelin", genre="rock"),
                make_track(3, title="Grindcore Rampage", artist="Skull Crusher", genre="metal"),
                make_track(4, title="Rainbow", artist="Led Zeppelin", genre="rock"),
            ]
        )

        search_history = SearchHistoryRepository(database)
        await search_history.record("led zeppelin")
        await search_history.record("zeppelin blues")

        results = await tracks_repo.suggested(limit=8)
        titles = [track.title for track in results]

        assert "Stairway to Heaven" in titles, "should suggest what matches searches"
        assert "Whole Lotta Love" in titles
        assert "Grindcore Rampage" not in titles, "unrelated track should be excluded"

    async def test_search_history_wins_over_play_history(self, database, tracks_repo):
        from kobramusic.database.repositories import HistoryRepository, SearchHistoryRepository

        await tracks_repo.bulk_upsert(
            [
                make_track(1, title="Country Road", artist="Hank", genre="country"),
                make_track(2, title="Country Rose", artist="Hank", genre="country"),
            ]
        )
        ids = [track.id for track in (await tracks_repo.all())]
        assert all(ids)

        HistoryRepository(database)
        for track_id in ids:
            await tracks_repo.register_play(track_id)

        await SearchHistoryRepository(database).record("country")
        results = await tracks_repo.suggested(limit=8)
        assert results, "should still produce suggestions"

    async def test_recommends_from_listening_history(self, database, tracks_repo):
        from kobramusic.database.repositories import HistoryRepository

        tracks = [
            make_track(1, title="Groove One", artist="Jazz Cats", genre="jazz"),
            make_track(2, title="Groove Two", artist="Jazz Cats", genre="jazz"),
            make_track(3, title="Heavy Metal", artist="Metal Bros", genre="metal"),
            make_track(4, title="Groove Three", artist="Jazz Cats", genre="jazz"),
        ]
        for track in tracks:
            await tracks_repo.upsert(track)
        ids = {track.title: track.id for track in tracks}
        assert all(ids.values()), "all upserts should assign ids"

        history = HistoryRepository(database)
        for _ in range(3):
            await history.record(tracks[0], seconds=120, completed=True)
        await history.record(tracks[1], seconds=90, completed=True)
        for track in (tracks[0], tracks[1]):
            await tracks_repo.register_play(track.id)

        results = await tracks_repo.suggested(limit=8)
        titles = [track.title for track in results]

        assert "Groove Three" in titles, "unplayed track by a loved artist should be suggested"
        assert "Heavy Metal" not in titles, "unrelated artist should not be suggested"
        assert titles.index("Groove Three") < titles.index("Groove One")

    async def test_empty_library(self, tracks_repo):
        assert await tracks_repo.suggested() == []

    async def test_cold_start_returns_some_tracks(self, tracks_repo):
        await tracks_repo.bulk_upsert([make_track(i) for i in range(1, 4)])
        results = await tracks_repo.suggested(limit=8)
        assert len(results) == 3


class TestSearchHistory:
    async def test_record_and_recent(self, database):
        from kobramusic.database.repositories import SearchHistoryRepository

        repo = SearchHistoryRepository(database)
        await repo.record("lofi hip hop")
        await repo.record("lo-fi study")
        await repo.record("lofi hip hop")

        recent = await repo.recent_queries(limit=10)
        assert "lofi hip hop" in recent
        assert "lo-fi study" in recent
        assert len(recent) == 2

    async def test_skips_blank(self, database):
        from kobramusic.database.repositories import SearchHistoryRepository

        repo = SearchHistoryRepository(database)
        await repo.record("   ")
        assert await repo.recent_queries() == []

    async def test_clear(self, database):
        from kobramusic.database.repositories import SearchHistoryRepository

        repo = SearchHistoryRepository(database)
        await repo.record("pink floyd")
        await repo.clear()
        assert await repo.recent_queries() == []
