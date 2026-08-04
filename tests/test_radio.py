"""Radio service and engine radio-continuation tests."""

from __future__ import annotations

import asyncio

import pytest

from kobramusic.config.schema import Config
from kobramusic.events.bus import EventBus
from kobramusic.models.enums import PlaybackState, SearchScope, TrackSource
from kobramusic.models.search import SearchResult, SearchResultKind
from kobramusic.models.track import Track
from kobramusic.player.engine import PlaybackEngine
from kobramusic.queue.manager import QueueManager
from kobramusic.radio.service import RadioService


class _FakeYouTube:
    """Stands in for YouTubeClient without any network access."""

    def __init__(self) -> None:
        self.related_calls: list[str] = []
        self.search_calls: list[tuple[str, int, SearchScope]] = []
        self.related_results: list[SearchResult] | None = None

    async def related(self, video_id: str, *, limit: int = 20) -> list[SearchResult]:
        self.related_calls.append(video_id)
        if self.related_results is not None:
            return self.related_results
        return [
            SearchResult(
                kind=SearchResultKind.VIDEO,
                source=TrackSource.YOUTUBE,
                title=f"Related {i}",
                identifier=f"vid{i}",
                duration=180.0,
            )
            for i in range(limit - 4)
        ]

    async def search(
        self, query: str, *, limit: int | None = None, scope: SearchScope = SearchScope.YOUTUBE
    ) -> list[SearchResult]:
        self.search_calls.append((query, limit or 0, scope))
        return [
            SearchResult(
                kind=SearchResultKind.VIDEO,
                source=TrackSource.YOUTUBE_MUSIC,
                title=f"Hit {i}",
                identifier=f"hit{i}",
                duration=200.0,
            )
            for i in range(limit or 5)
        ]


def _track(index: int, *, source: TrackSource = TrackSource.LOCAL) -> Track:
    return Track(
        title=f"Track {index}",
        artist="Test Artist",
        album="Test Album",
        duration=180.0 + index,
        source=source,
        remote_id=f"yt{index}" if source.is_remote else None,
        url=f"https://example.com/{index}",
    )


@pytest.mark.asyncio
async def test_remote_track_uses_auto_mix() -> None:
    fake = _FakeYouTube()
    config = Config()
    radio = RadioService(youtube=fake, config=config)  # type: ignore[arg-type]

    tracks = await radio.expand(_track(1, source=TrackSource.YOUTUBE), limit=5)

    assert fake.related_calls == ["yt1"]
    assert fake.search_calls == []
    assert len(tracks) == 5
    assert all(t.source.is_remote for t in tracks)
    assert all(t.remote_id for t in tracks)


@pytest.mark.asyncio
async def test_local_track_falls_back_to_search() -> None:
    fake = _FakeYouTube()
    config = Config()
    radio = RadioService(youtube=fake, config=config)  # type: ignore[arg-type]

    tracks = await radio.expand(_track(1, source=TrackSource.LOCAL), limit=4)

    assert fake.related_calls == []
    assert len(fake.search_calls) == 1
    query, _limit, scope = fake.search_calls[0]
    assert query == "Test Artist Track 1"
    assert scope is SearchScope.YOUTUBE_MUSIC
    assert len(tracks) == 4


@pytest.mark.asyncio
async def test_disabled_youtube_returns_nothing() -> None:
    fake = _FakeYouTube()
    config = Config()
    config.youtube.enabled = False
    radio = RadioService(youtube=fake, config=config)  # type: ignore[arg-type]

    assert await radio.expand(_track(1, source=TrackSource.LOCAL), limit=5) == []
    assert fake.search_calls == []


@pytest.mark.asyncio
async def test_related_filters_containers_and_duplicates() -> None:
    fake = _FakeYouTube()
    config = Config()
    radio = RadioService(youtube=fake, config=config)  # type: ignore[arg-type]

    fake.related_results = [
        SearchResult(
            kind=SearchResultKind.VIDEO,
            source=TrackSource.YOUTUBE,
            title="A",
            identifier="dup",
            duration=180.0,
        ),
        SearchResult(
            kind=SearchResultKind.VIDEO,
            source=TrackSource.YOUTUBE,
            title="A duplicate",
            identifier="dup",
            duration=180.0,
        ),
        SearchResult(
            kind=SearchResultKind.PLAYLIST,
            source=TrackSource.YOUTUBE,
            title="Mix",
            identifier="mix1",
            item_count=5,
        ),
        SearchResult(
            kind=SearchResultKind.VIDEO,
            source=TrackSource.YOUTUBE,
            title="B",
            identifier="vid-b",
            duration=200.0,
        ),
    ]

    tracks = await radio.expand(_track(1, source=TrackSource.YOUTUBE), limit=20)
    assert len(tracks) == 2
    assert {t.remote_id for t in tracks} == {"dup", "vid-b"}


@pytest.mark.asyncio
async def test_engine_continues_radio_at_end_of_queue() -> None:
    config = Config()
    config.playback.auto_radio = True
    bus = EventBus(name="test")
    bus.bind_loop(asyncio.get_running_loop())
    queue = QueueManager(bus, repeat=config.playback.repeat, shuffle=config.playback.shuffle)
    queue.set_tracks([_track(1, source=TrackSource.YOUTUBE)])

    async def expander(seed: Track, limit: int) -> list[Track]:
        return [_track(9 + i, source=TrackSource.YOUTUBE) for i in range(limit)]

    engine = PlaybackEngine(
        event_bus=bus,
        queue=queue,
        config=config,
        radio_expander=expander,
        backend_override="null",
    )
    engine.bind_loop(asyncio.get_running_loop())
    try:
        await engine.play_track(queue.tracks[0])
        # Force the track to finish naturally: the NullBackend reports FINISHED
        # when its expected duration elapses, so instead simulate by finishing.
        engine._tasks.spawn(engine._on_finished(), name="finished")
        await asyncio.sleep(0.1)
        assert len(queue) > 1, "radio should have refilled the queue"
        assert engine.current_track is not None
    finally:
        await engine.shutdown()
        await bus.close()


@pytest.mark.asyncio
async def test_engine_continues_radio_when_played_tracks_linger() -> None:
    """Played tracks queued via add_next must not block the end-of-queue refill.

    Reproduces the Home-screen flow: activating one suggestion, then another,
    leaves the first track sitting in the queue; when the last one finishes the
    queue is exhausted even though ``len(queue)`` is still > ``radio_min_queue``.
    """
    config = Config()
    config.playback.auto_radio = True
    bus = EventBus(name="test")
    bus.bind_loop(asyncio.get_running_loop())
    queue = QueueManager(bus, repeat=config.playback.repeat, shuffle=config.playback.shuffle)

    async def expander(seed: Track, limit: int) -> list[Track]:
        return [_track(9 + i, source=TrackSource.YOUTUBE) for i in range(limit)]

    engine = PlaybackEngine(
        event_bus=bus,
        queue=queue,
        config=config,
        radio_expander=expander,
        backend_override="null",
    )
    engine.bind_loop(asyncio.get_running_loop())
    try:
        queue.add_next([_track(1, source=TrackSource.YOUTUBE)])
        await engine.play_index(0)
        queue.add_next([_track(2, source=TrackSource.YOUTUBE)])
        await engine.play_index(1)
        assert len(queue) == 2 and queue.index == 1

        await engine._on_finished()

        assert len(queue) > 2, "radio must refill even though played tracks linger"
        assert engine.current_track is not None
        assert engine.state is not PlaybackState.STOPPED
    finally:
        await engine.shutdown()
        await bus.close()


@pytest.mark.asyncio
async def test_engine_prefills_radio_before_queue_runs_dry() -> None:
    """Auto-radio tops up the queue before it empties, without interrupting."""
    config = Config()
    config.playback.auto_radio = True
    bus = EventBus(name="test")
    bus.bind_loop(asyncio.get_running_loop())
    queue = QueueManager(bus, repeat=config.playback.repeat, shuffle=config.playback.shuffle)
    queue.set_tracks(
        [_track(i, source=TrackSource.YOUTUBE) for i in range(3)]
    )

    async def expander(seed: Track, limit: int) -> list[Track]:
        return [_track(9 + i, source=TrackSource.YOUTUBE) for i in range(limit)]

    engine = PlaybackEngine(
        event_bus=bus,
        queue=queue,
        config=config,
        radio_expander=expander,
        backend_override="null",
    )
    engine.bind_loop(asyncio.get_running_loop())
    try:
        await engine.play_track(queue.tracks[0])
        assert len(queue) == 3
        await engine.next()
        assert len(queue) == 23, "radio batch should be appended while one plays"
        assert engine.current_track is queue.tracks[1], \
            "prefill must not interrupt the current track"
    finally:
        await engine.shutdown()
        await bus.close()


@pytest.mark.asyncio
async def test_engine_does_not_radio_when_auto_radio_off() -> None:
    config = Config()
    config.playback.auto_radio = False
    bus = EventBus(name="test")
    bus.bind_loop(asyncio.get_running_loop())
    queue = QueueManager(bus, repeat=config.playback.repeat, shuffle=config.playback.shuffle)
    queue.set_tracks([_track(1, source=TrackSource.YOUTUBE)])

    async def expander(seed: Track, limit: int) -> list[Track]:
        return [_track(9 + i, source=TrackSource.YOUTUBE) for i in range(limit)]

    engine = PlaybackEngine(
        event_bus=bus,
        queue=queue,
        config=config,
        radio_expander=expander,
        backend_override="null",
    )
    engine.bind_loop(asyncio.get_running_loop())
    try:
        await engine.play_track(queue.tracks[0])
        engine._tasks.spawn(engine._on_finished(), name="finished")
        await asyncio.sleep(0.1)
        assert len(queue) == 1, "radio must not refill when disabled"
    finally:
        await engine.shutdown()
        await bus.close()


@pytest.mark.asyncio
async def test_engine_does_not_radio_for_playlist_queue() -> None:
    """User playlists play through one by one; a finished playlist never
    falls into auto-radio, even when the queue is a single track."""
    config = Config()
    config.playback.auto_radio = True
    bus = EventBus(name="test")
    bus.bind_loop(asyncio.get_running_loop())
    queue = QueueManager(bus, repeat=config.playback.repeat, shuffle=config.playback.shuffle)
    queue.set_tracks(
        [_track(1, source=TrackSource.YOUTUBE)], reason="activated", allow_radio=False
    )

    async def expander(seed: Track, limit: int) -> list[Track]:
        return [_track(9 + i, source=TrackSource.YOUTUBE) for i in range(limit)]

    engine = PlaybackEngine(
        event_bus=bus,
        queue=queue,
        config=config,
        radio_expander=expander,
        backend_override="null",
    )
    engine.bind_loop(asyncio.get_running_loop())
    try:
        await engine.play_track(queue.tracks[0])
        engine._tasks.spawn(engine._on_finished(), name="finished")
        await asyncio.sleep(0.1)
        assert len(queue) == 1, "radio must not refill for a playlist queue"
    finally:
        await engine.shutdown()
        await bus.close()
