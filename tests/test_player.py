"""Playback engine tests, driven through the silent NullBackend."""

from __future__ import annotations

import asyncio
import time
from ctypes import c_int
from types import SimpleNamespace

import pytest

from kobramusic.config.schema import Config
from kobramusic.events.bus import EventBus
from kobramusic.events.types import PlaybackStateChanged
from kobramusic.models.enums import PlaybackState, TrackSource
from kobramusic.models.track import Track
from kobramusic.player.backend import _end_reason
from kobramusic.player.engine import PlaybackEngine
from kobramusic.queue.manager import QueueManager


def _track(index: int) -> Track:
    return Track(
        title=f"Track {index}",
        artist="Test Artist",
        album="Test Album",
        duration=180.0 + index,
        source=TrackSource.YOUTUBE,
        url=f"https://example.com/{index}",
        thumbnail_url=f"https://example.com/{index}.jpg",
    )


# --------------------------------------------------------------------------- #
# Backend end-file reason decoding
# --------------------------------------------------------------------------- #
def _end_file_event(reason_value: int) -> object:
    """Mimic python-mpv's ``end-file`` event (``reason`` is a ctypes c_int)."""
    return SimpleNamespace(data=SimpleNamespace(reason=c_int(reason_value)))


def test_end_reason_natural_eof() -> None:
    assert _end_reason(_end_file_event(0)) == "eof"


def test_end_reason_error() -> None:
    assert _end_reason(_end_file_event(4)) == "error"


def test_end_reason_unknown_value() -> None:
    assert _end_reason(_end_file_event(99)) == "99"


def test_end_reason_string_reason() -> None:
    event = SimpleNamespace(data=SimpleNamespace(reason="eof"))
    assert _end_reason(event) == "eof"


def test_end_reason_bytes_reason() -> None:
    event = SimpleNamespace(data=SimpleNamespace(reason=b"eof"))
    assert _end_reason(event) == "eof"


@pytest.mark.asyncio
async def test_old_track_stops_while_next_resolves() -> None:
    """The previous track must stop as soon as a new one is requested,
    even while the new track's URI is still being resolved."""
    config = Config()
    bus = EventBus(name="test")
    queue = QueueManager(bus, repeat=config.playback.repeat, shuffle=config.playback.shuffle)
    queue.set_tracks([_track(1), _track(2)])
    bus.bind_loop(asyncio.get_running_loop())

    events: list[str] = []
    loop = asyncio.get_running_loop()

    async def slow_resolver(track: Track) -> str:
        events.append(f"resolve-{track.title}")
        if track.title == "Track 2":
            await asyncio.sleep(0.4)
        return f"https://stream.example.com/{track.title[-1]}"

    engine = PlaybackEngine(
        event_bus=bus,
        queue=queue,
        config=config,
        stream_resolver=slow_resolver,
        backend_override="null",
    )
    engine.bind_loop(loop)

    def backend_playing() -> bool:
        return engine._backend.is_playing

    def engine_state() -> PlaybackState:
        return engine.state

    try:
        assert await engine.play_track(queue.tracks[0]) is True
        assert backend_playing(), "track 1 should be playing"

        started = time.monotonic()
        switch_task = asyncio.create_task(engine.play_track(queue.tracks[1]))
        await asyncio.sleep(0.1)

        assert not backend_playing(), (
            "old track must stop immediately when switching, while the new one resolves"
        )
        assert engine_state() is PlaybackState.LOADING
        assert engine.current_track is not None
        assert engine.current_track.title == "Track 2"

        await switch_task
        assert backend_playing(), "track 2 should be playing after resolution"
        assert engine_state() is PlaybackState.PLAYING
        assert time.monotonic() - started >= 0.3, "resolver delay actually happened"
        assert "resolve-Track 2" in events
    finally:
        await engine.shutdown()
        await bus.close()


@pytest.mark.asyncio
async def test_switch_publishes_loading_state() -> None:
    """Switching tracks surfaces LOADING so the UI can show a loading hint."""
    config = Config()
    bus = EventBus(name="test")
    queue = QueueManager(bus, repeat=config.playback.repeat, shuffle=config.playback.shuffle)
    queue.set_tracks([_track(1), _track(2)])
    bus.bind_loop(asyncio.get_running_loop())

    states: list[PlaybackState] = []
    bus.subscribe(PlaybackStateChanged, lambda e: states.append(e.state))

    engine = PlaybackEngine(
        event_bus=bus,
        queue=queue,
        config=config,
        backend_override="null",
    )
    engine.bind_loop(asyncio.get_running_loop())
    try:
        await engine.play_track(queue.tracks[0])
        await engine.play_track(queue.tracks[1])
        assert PlaybackState.LOADING in states
        assert states[-1] is PlaybackState.PLAYING
    finally:
        await engine.shutdown()
        await bus.close()
