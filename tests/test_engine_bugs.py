"""Regression tests for playback/queue bugs found in the audit.

Each test pins down one fix so the race or double-count does not come back.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import cast

import pytest

from kobramusic.config.schema import Config
from kobramusic.events.bus import EventBus
from kobramusic.models.enums import PlaybackState, TrackSource
from kobramusic.models.track import Track
from kobramusic.player.backend import BackendEvent, BackendEventType
from kobramusic.player.engine import PlaybackEngine
from kobramusic.queue.manager import QueueManager


def _track(index: int, *, source: TrackSource = TrackSource.YOUTUBE) -> Track:
    return Track(
        title=f"Track {index}",
        artist="Test Artist",
        album="Test Album",
        duration=180.0 + index,
        source=source,
        remote_id=f"yt{index}" if source.is_remote else None,
        url=f"https://example.com/{index}",
    )


StreamResolver = Callable[[Track], Awaitable[str]]
RadioExpander = Callable[[Track, int], Awaitable[list[Track]]]


async def _default_resolver(track: Track) -> str:
    return track.url or "https://example.com/stream"


async def _make_engine(
    tracks: list[Track],
    *,
    config: Config | None = None,
    resolver: StreamResolver | None = None,
    expander: RadioExpander | None = None,
) -> tuple[PlaybackEngine, EventBus, QueueManager]:
    config = config or Config()
    bus = EventBus(name="test")
    bus.bind_loop(asyncio.get_running_loop())
    queue = QueueManager(bus, repeat=config.playback.repeat, shuffle=config.playback.shuffle)
    queue.set_tracks(tracks)
    engine = PlaybackEngine(
        event_bus=bus,
        queue=queue,
        config=config,
        stream_resolver=resolver or _default_resolver,
        radio_expander=expander,
        backend_override="null",
    )
    engine.bind_loop(asyncio.get_running_loop())
    return engine, bus, queue


# ---------------------------------------------------------------- bug 1 ----
@pytest.mark.asyncio
async def test_finished_does_not_skip_a_manually_chosen_track() -> None:
    """_on_finished must bail if a queue click already moved on during flush."""
    engine, bus, queue = await _make_engine([_track(1), _track(2), _track(3)])
    release = asyncio.Event()

    async def gated_flush(*, completed: bool, keep_current: bool = False) -> None:
        if completed:
            await release.wait()

    engine._flush_play = gated_flush  # type: ignore[method-assign]
    try:
        await engine.play_track(queue.tracks[0])
        engine._tasks.spawn(engine._on_finished(), name="finished")
        await asyncio.sleep(0.01)  # let _on_finished reach its gated flush
        # User clicks the third row while the finish-flush is still in flight.
        await engine.play_index(2)
        release.set()
        await asyncio.sleep(0.05)  # let _on_finished resume and bail out
        assert engine.current_track is queue.tracks[2]
        assert queue.index == 2
        assert engine.state is not PlaybackState.STOPPED
    finally:
        await engine.shutdown()
        await bus.close()


# ---------------------------------------------------------------- bug 2 ----
@pytest.mark.asyncio
async def test_play_index_is_serialized_against_next() -> None:
    """A queue click during a slow 'next' must win, not be skipped past."""
    tracks = [_track(1, source=TrackSource.YOUTUBE),
              _track(2, source=TrackSource.YOUTUBE),
              _track(3, source=TrackSource.YOUTUBE)]

    async def slow_resolver(track: Track) -> str:
        await asyncio.sleep(0.3 if track.title == "Track 2" else 0.01)
        return "https://example.com/stream"

    engine, bus, queue = await _make_engine(tracks, resolver=slow_resolver)
    try:
        await engine.play_track(tracks[0])
        assert engine.current_track is tracks[0]

        next_task = asyncio.create_task(engine.next())
        await asyncio.sleep(0.05)
        # While next() is stuck resolving track 2, the user picks track 3.
        await engine.play_index(2)
        await next_task

        assert engine.current_track is tracks[2], "user's choice must not be skipped"
        assert queue.index == 2
        assert engine.state is PlaybackState.PLAYING
    finally:
        await engine.shutdown()
        await bus.close()


# ---------------------------------------------------------------- bug 3 ----
@pytest.mark.asyncio
async def test_stop_after_current_does_not_trigger_radio() -> None:
    """stop-after-current must be honoured even when auto-radio would fire."""
    config = Config()
    config.playback.auto_radio = True

    async def expander(seed: Track, limit: int) -> list[Track]:
        return [_track(9 + i) for i in range(limit)]

    engine, bus, queue = await _make_engine(
        [_track(1)], config=config, expander=expander
    )
    queue.stop_after_current = True
    try:
        await engine.play_track(queue.tracks[0])
        await engine._on_finished()
        assert len(queue) == 1, "radio must not refill after a requested stop"
        assert engine.state is PlaybackState.STOPPED
    finally:
        await engine.shutdown()
        await bus.close()


# ---------------------------------------------------------------- bug 5 ----
@pytest.mark.asyncio
async def test_a_full_listen_is_recorded_once() -> None:
    engine, bus, queue = await _make_engine([_track(1)])
    recorded: list[tuple[Track, float, bool]] = []

    async def recorder(track: Track, seconds: float, completed: bool) -> None:
        recorded.append((track, seconds, completed))

    engine._record_play = recorder
    try:
        await engine.play_track(queue.tracks[0])
        engine._listened = 200.0
        await engine._maybe_scrobble()
        assert engine._scrobbled is True
        assert recorded == [], "scrobble must not write a duplicate row"
        await engine._flush_play(completed=True)
        assert len(recorded) == 1, "play must be recorded exactly once"
        assert recorded[0][2] is True
    finally:
        await engine.shutdown()
        await bus.close()


# ---------------------------------------------------------------- bug 8 ----
@pytest.mark.asyncio
async def test_stale_stopped_event_is_ignored_while_loading() -> None:
    engine, bus, queue = await _make_engine([_track(1), _track(2)])
    try:
        await engine.play_track(queue.tracks[0])
        # Simulate the moment a new file is loading but has not STARTED yet.
        engine._position_armed = False
        engine._state = PlaybackState.PLAYING
        engine._handle_backend_event(
            BackendEvent(BackendEventType.STOPPED)
        )
        assert engine.state is PlaybackState.PLAYING, \
            "stale STOPPED must not mislabel a freshly loaded track"

        engine._position_armed = True
        engine._handle_backend_event(BackendEvent(BackendEventType.STOPPED))
        assert cast(PlaybackState, engine.state) is PlaybackState.STOPPED, \
            "a real STOPPED while playing must still register"
    finally:
        await engine.shutdown()
        await bus.close()


# ---------------------------------------------------------------- bug 4 ----
def test_shuffle_order_survives_removal() -> None:
    """Removing a row must not corrupt the shuffle permutation or drop tracks."""
    import random

    from kobramusic.events.bus import EventBus

    bus = EventBus(name="test")
    queue = QueueManager(bus, shuffle=True, rng=random.Random(7))
    queue.set_tracks([_track(i) for i in range(4)])
    assert queue.shuffle

    upcoming_before = queue.upcoming(10)
    assert len(upcoming_before) == 3
    played = {t.uid for t in queue.tracks} - {t.uid for t in upcoming_before}
    assert len(played) == 1, "exactly the current track should be excluded"

    queue.remove_at(1)
    remaining = list(queue.tracks)
    assert len(remaining) == 3
    upcoming_after = queue.upcoming(10)
    assert len(upcoming_after) == 2, "both remaining tracks must still be upcoming"
    combined = {queue.current.uid if queue.current else None} | {t.uid for t in upcoming_after}
    assert combined == {t.uid for t in remaining}, "no track may be lost from rotation"


def test_shuffle_order_survives_move() -> None:
    from kobramusic.events.bus import EventBus

    bus = EventBus(name="test")
    queue = QueueManager(bus, shuffle=True)
    queue.set_tracks([_track(i) for i in range(4)])
    queue.move(2, 0)
    remaining = list(queue.tracks)
    assert len(queue.upcoming(10)) == 3
    covered = {queue.current.uid if queue.current else None} | {
        t.uid for t in queue.upcoming(10)
    }
    assert covered == {t.uid for t in remaining}
