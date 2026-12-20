"""Regression tests for "songs don't load / sometimes don't play" issues."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from kobramusic.config.keymap import Action, KeyMap
from kobramusic.config.schema import Config, NetworkConfig, YouTubeConfig
from kobramusic.errors import ExtractionError
from kobramusic.events.bus import EventBus
from kobramusic.models.enums import PlaybackState, TrackSource
from kobramusic.models.track import Track
from kobramusic.player.backend import BackendEvent, BackendEventType
from kobramusic.player.engine import PlaybackEngine
from kobramusic.queue.manager import QueueManager
from kobramusic.youtube import client as client_mod
from kobramusic.youtube.client import CookieLoadError, YouTubeClient, is_cookie_error
from kobramusic.youtube.resolver import StreamResolver


def _track(index: int) -> Track:
    return Track(
        title=f"Track {index}",
        artist="Artist",
        duration=180.0,
        source=TrackSource.YOUTUBE,
        remote_id=f"vid{index:08d}",
        url=f"https://www.youtube.com/watch?v=vid{index:08d}",
    )


async def _engine(
    tracks: list[Track], **kwargs: Any
) -> tuple[PlaybackEngine, EventBus, QueueManager]:
    config = Config()
    bus = EventBus(name="test")
    bus.bind_loop(asyncio.get_running_loop())
    queue = QueueManager(bus)
    queue.set_tracks(tracks)

    async def resolver(track: Track) -> str:
        return f"https://stream.example/{track.remote_id}"

    kwargs.setdefault("stream_resolver", resolver)
    engine = PlaybackEngine(
        event_bus=bus, queue=queue, config=config, backend_override="null", **kwargs
    )
    engine.bind_loop(asyncio.get_running_loop())
    return engine, bus, queue


# ------------------------------------------------------------------ engine --
@pytest.mark.asyncio
async def test_stale_finished_does_not_skip_new_track() -> None:
    """EOF of the previous file arriving while the next loads must be ignored."""
    tracks = [_track(1), _track(2), _track(3)]
    engine, bus, queue = await _engine(tracks)
    try:
        await engine.play_track(tracks[0])
        await engine.play_index(1)
        engine._position_armed = False  # track 2 loading, not STARTED yet
        engine._handle_backend_event(BackendEvent(BackendEventType.FINISHED))
        await asyncio.sleep(0.05)
        assert engine.current_track is tracks[1]
        assert queue.index == 1
    finally:
        await engine.shutdown()
        await bus.close()


@pytest.mark.asyncio
async def test_backend_error_retries_with_fresh_stream_once() -> None:
    tracks = [_track(1), _track(2)]
    invalidated: list[str] = []

    async def invalidate(track: Track) -> None:
        invalidated.append(track.uid)

    engine, bus, _queue = await _engine(tracks, stream_invalidator=invalidate)
    try:
        await engine.play_track(tracks[0])
        engine._handle_backend_event(
            BackendEvent(BackendEventType.ERROR, message="403", data={"fatal": True})
        )
        await asyncio.sleep(0.05)
        assert invalidated == [tracks[0].uid]
        assert engine.current_track is tracks[0], "first failure retries the same track"

        engine._handle_backend_event(
            BackendEvent(BackendEventType.ERROR, message="403", data={"fatal": True})
        )
        await asyncio.sleep(0.05)
        assert engine.current_track is tracks[1], "second failure skips to the next track"
        assert len(invalidated) == 1
    finally:
        await engine.shutdown()
        await bus.close()


@pytest.mark.asyncio
async def test_stop_cancels_pending_playback() -> None:
    track = _track(1)
    resolving = asyncio.Event()
    release = asyncio.Event()

    async def resolve(_track: Track) -> str:
        resolving.set()
        await release.wait()
        return "https://stream.example/song"

    engine, bus, _queue = await _engine([track], stream_resolver=resolve)
    pending = asyncio.create_task(engine.play_track(track))
    try:
        await resolving.wait()
        await engine.stop()
        release.set()
        assert not await pending
        assert engine.state is PlaybackState.STOPPED
        assert engine.current_track is None
    finally:
        release.set()
        await pending
        await engine.shutdown()
        await bus.close()


@pytest.mark.asyncio
async def test_play_restarts_a_stopped_current_track() -> None:
    tracks = [_track(1)]
    engine, bus, _queue = await _engine(tracks)
    try:
        await engine.play_track(tracks[0])
        engine._position_armed = True
        engine._handle_backend_event(BackendEvent(BackendEventType.STOPPED))
        assert engine.state is PlaybackState.STOPPED
        await engine.play()
        assert engine.state is PlaybackState.PLAYING
        assert engine.current_track is tracks[0]
    finally:
        await engine.shutdown()
        await bus.close()


# ----------------------------------------------------------------- youtube --
class _NoCache:
    async def get(self, *args: Any, **kwargs: Any) -> None:
        return None

    async def set(self, *args: Any, **kwargs: Any) -> None:
        return None


def test_cookie_errors_are_recognised() -> None:
    assert is_cookie_error(
        "\x1b[0;31mERROR:\x1b[0m secretstorage not available as the `secretstorage` "
        "module is not installed."
    )
    assert not is_cookie_error(
        "Sign in to confirm you're not a bot. Use --cookies-from-browser or --cookies"
    )


@pytest.mark.asyncio
async def test_broken_browser_cookies_fall_back_to_anonymous(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = YouTubeConfig()
    config.use_cookies_from_browser = "chrome"
    client = YouTubeClient(config, NetworkConfig(), cache=_NoCache())  # type: ignore[arg-type]
    seen: list[bool] = []

    async def fake_run_blocking(func: Any, *args: Any, **kwargs: Any) -> Any:
        return func(*args)

    def fake_extract(target: str, options: dict[str, Any]) -> dict[str, Any]:
        with_cookies = bool(options.get("cookiesfrombrowser"))
        seen.append(with_cookies)
        if with_cookies:
            raise CookieLoadError("secretstorage not available")
        return {"entries": [{"id": "abcdefghijk", "title": "Song", "_type": "url"}]}

    monkeypatch.setattr(client_mod, "run_blocking", fake_run_blocking)
    monkeypatch.setattr(client, "_extract_sync", fake_extract)

    results = await client.search("song")
    assert [r.identifier for r in results] == ["abcdefghijk"]
    assert seen == [True, False]
    assert not client.cookies_active

    await client.search("another song")
    assert seen[-1] is False, "cookies stay disabled for the rest of the session"


@pytest.mark.asyncio
async def test_audio_stream_retries_without_cookies_when_formats_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = YouTubeConfig()
    config.use_cookies_from_browser = "firefox"
    client = YouTubeClient(config, NetworkConfig(), cache=_NoCache())  # type: ignore[arg-type]

    async def fake_run_blocking(func: Any, *args: Any, **kwargs: Any) -> Any:
        return func(*args)

    def fake_extract(target: str, options: dict[str, Any]) -> dict[str, Any]:
        if options.get("cookiesfrombrowser"):
            raise ExtractionError("[youtube] x: Requested format is not available")
        return {"url": "https://rr1.googlevideo.com/videoplayback?expire=1", "duration": 5}

    monkeypatch.setattr(client_mod, "run_blocking", fake_run_blocking)
    monkeypatch.setattr(client, "_extract_sync", fake_extract)

    url, duration, _ = await client.audio_stream("abcdefghijk")
    assert url.startswith("https://rr1.googlevideo.com/")
    assert duration == 5


@pytest.mark.asyncio
async def test_direct_stream_urls_are_not_treated_as_video_ids() -> None:
    class _Client:
        async def audio_stream(self, video_id: str) -> Any:  # pragma: no cover
            raise AssertionError("direct streams must not hit yt-dlp")

    resolver = StreamResolver(_Client(), _NoCache())  # type: ignore[arg-type]
    url = "https://radio.example/live.mp3"
    track = Track(title=url, source=TrackSource.STREAM, remote_id=url, url=url)
    assert await resolver.resolve(track) == url


# ------------------------------------------------------------------ keymap --
def test_enter_is_not_bound_to_play_and_activate() -> None:
    assert "enter" not in KeyMap().keys_for(Action.PLAY)
    assert not KeyMap().conflicts

    legacy = KeyMap.from_dict({"play": ["enter"], "activate": ["enter"]})
    assert legacy.keys_for(Action.PLAY) == ()
    assert legacy.action_for("enter") is Action.ACTIVATE
    assert not legacy.conflicts
