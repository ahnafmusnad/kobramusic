"""Shared pytest fixtures."""

from __future__ import annotations

import pytest

from kobramusic.config.schema import Config
from kobramusic.database.connection import Database
from kobramusic.database.repositories import PlaylistRepository, TrackRepository
from kobramusic.events.bus import EventBus
from kobramusic.models.track import Track
from kobramusic.utils.paths import make_paths


@pytest.fixture()
def paths(tmp_path):
    resolved = make_paths(tmp_path)
    resolved.ensure()
    return resolved


@pytest.fixture()
def bus() -> EventBus:
    return EventBus(name="test")


@pytest.fixture()
def config() -> Config:
    return Config()


@pytest.fixture()
async def database(tmp_path):
    db = Database(tmp_path / "test.db")
    await db.migrate_async()
    yield db
    db.close()


@pytest.fixture()
async def tracks_repo(database) -> TrackRepository:
    return TrackRepository(database)


@pytest.fixture()
async def playlists_repo(database, tracks_repo) -> PlaylistRepository:
    return PlaylistRepository(database, tracks_repo)


def make_track(index: int = 1, **overrides) -> Track:
    """Build a deterministic in-memory track for tests."""
    from pathlib import Path

    defaults = dict(
        path=Path(f"/music/artist/album/{index:02d} track.mp3"),
        title=f"Track {index}",
        artist="Test Artist",
        album="Test Album",
        duration=180.0 + index,
        track_number=index,
        year=2020,
        genre="Test",
    )
    defaults.update(overrides)
    return Track(**defaults)


@pytest.fixture()
def track_factory():
    return make_track
