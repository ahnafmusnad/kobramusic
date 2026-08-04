"""Playlist model, M3U handling and service tests."""

from __future__ import annotations

from kobramusic.events.bus import EventBus
from kobramusic.models.enums import SortDirection, SortField
from kobramusic.models.playlist import (
    Playlist,
    RuleField,
    RuleOperator,
    SmartRule,
    SmartRuleSet,
)
from kobramusic.playlist.m3u import parse_m3u, parse_pls, playlist_to_m3u
from kobramusic.playlist.service import PlaylistService
from tests.conftest import make_track

M3U = """#EXTM3U
#PLAYLIST:Road trip
#EXTINF:214,Queen - Bohemian Rhapsody
https://www.youtube.com/watch?v=fJ9rUzIMcZQ
#EXTINF:-1,Live stream
https://example.com/stream.mp3
"""

PLS = """[playlist]
File1=https://example.com/a.mp3
Title1=Artist A - Song A
Length1=180
File2=https://example.com/b.mp3
Title2=Song B
NumberOfEntries=2
"""


class TestM3U:
    def test_parses_name_and_entries(self):
        name, tracks = parse_m3u(M3U)
        assert name == "Road trip"
        assert len(tracks) == 2
        assert tracks[0].artist == "Queen"
        assert tracks[0].title == "Bohemian Rhapsody"
        assert tracks[0].duration == 214.0

    def test_unknown_duration(self):
        _name, tracks = parse_m3u(M3U)
        assert tracks[1].duration is None

    def test_pls(self):
        _name, tracks = parse_pls(PLS)
        assert len(tracks) == 2
        assert tracks[0].artist == "Artist A"
        assert tracks[1].title == "Song B"

    def test_serialise(self):
        playlist = Playlist(name="Mix", tracks=[make_track(1), make_track(2)])
        document = playlist_to_m3u(playlist)
        assert document.startswith("#EXTM3U")
        assert "#PLAYLIST:Mix" in document
        assert document.count("#EXTINF") == 2


class TestPlaylistModel:
    def test_totals(self):
        playlist = Playlist(name="p", tracks=[make_track(1), make_track(2)])
        assert playlist.track_count == 2
        assert playlist.total_duration > 0

    def test_no_duplicates(self):
        playlist = Playlist(name="p")
        track = make_track(1)
        assert playlist.add(track) is True
        assert playlist.add(track, allow_duplicates=False) is False

    def test_move_and_remove(self):
        playlist = Playlist(name="p", tracks=[make_track(i) for i in range(1, 4)])
        assert playlist.move(0, 2) is True
        assert playlist.tracks[2].title == "Track 1"
        assert playlist.remove_at(0).title == "Track 2"

    def test_roundtrip(self):
        playlist = Playlist(name="p", tracks=[make_track(1)])
        restored = Playlist.from_dict(playlist.to_dict())
        assert restored.name == "p"
        assert len(restored.tracks) == 1


class TestSmartRules:
    def test_numeric_rule(self):
        rule = SmartRule(RuleField.YEAR, RuleOperator.GREATER_THAN, 2019)
        assert rule.matches(make_track(1, year=2020)) is True
        assert rule.matches(make_track(1, year=2000)) is False

    def test_text_rule(self):
        rule = SmartRule(RuleField.ARTIST, RuleOperator.CONTAINS, "test")
        assert rule.matches(make_track(1)) is True

    def test_boolean_rule(self):
        rule = SmartRule(RuleField.FAVORITE, RuleOperator.IS_TRUE)
        assert rule.matches(make_track(1, favorite=True)) is True

    def test_ruleset_apply(self):
        rules = SmartRuleSet(
            rules=[SmartRule(RuleField.YEAR, RuleOperator.EQUALS, 2020)],
            sort_field=SortField.TITLE,
            sort_direction=SortDirection.ASCENDING,
            limit=2,
        )
        tracks = [make_track(i) for i in range(1, 6)]
        assert len(rules.apply(tracks)) == 2


class TestPlaylistService:
    async def test_create_and_fetch(self, playlists_repo, tracks_repo):
        service = PlaylistService(playlists_repo, tracks_repo, EventBus(name="t"))
        playlist = await service.create_named("Favourites", [make_track(1), make_track(2)])
        assert playlist.id is not None

        fetched = await service.get(playlist.id)
        assert fetched.name == "Favourites"
        assert len(await service.resolve(fetched)) == 2

    async def test_unique_names(self, playlists_repo, tracks_repo):
        service = PlaylistService(playlists_repo, tracks_repo, EventBus(name="t"))
        await service.create_named("Mix", [])
        second = await service.create_named("Mix", [])
        assert second.name == "Mix (2)"

    async def test_add_and_remove(self, playlists_repo, tracks_repo):
        service = PlaylistService(playlists_repo, tracks_repo, EventBus(name="t"))
        playlist = await service.create_named("Mix", [make_track(1)])
        await service.add_tracks(playlist.id, [make_track(2)])
        assert len(await service.resolve(await service.get(playlist.id))) == 2
        assert await service.remove_track(playlist.id, 0) is True

    async def test_delete(self, playlists_repo, tracks_repo):
        service = PlaylistService(playlists_repo, tracks_repo, EventBus(name="t"))
        playlist = await service.create_named("Temp", [])
        assert await service.delete(playlist.id) is True
