"""The playback engine — the heart of the application.

The engine wires the queue to a backend and is the *only* component allowed to
call backend methods.  Everything else asks the engine, and learns about the
result by subscribing to events.  This is what lets the same engine drive the
TUI, the headless mode and the test-suite unchanged.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from kobramusic.config.schema import Config
from kobramusic.constants import PREVIOUS_RESTART_THRESHOLD, SCROBBLE_MIN_SECONDS
from kobramusic.errors import KobramusicError, PlayerError
from kobramusic.events.bus import EventBus
from kobramusic.events.types import (
    BufferingProgress,
    NotificationRequested,
    PlaybackErrorOccurred,
    PlaybackFinished,
    PlaybackPositionChanged,
    PlaybackStateChanged,
    RepeatModeChanged,
    SeekPerformed,
    ShuffleChanged,
    SpeedChanged,
    TrackChanged,
    VolumeChanged,
)
from kobramusic.models.enums import NotificationLevel, PlaybackState, RepeatMode
from kobramusic.models.track import Track
from kobramusic.player.backend import (
    AudioBackend,
    BackendEvent,
    BackendEventType,
    NullBackend,
    create_backend,
)
from kobramusic.queue.manager import QueueManager
from kobramusic.utils.async_utils import TaskRegistry
from kobramusic.utils.logging import get_logger

_log = get_logger("player.engine")

#: Resolves a remote track into a directly playable stream URL.
StreamResolver = Callable[[Track], Awaitable[str]]

#: Called when a play should be recorded (track, seconds listened, completed).
PlayRecorder = Callable[[Track, float, bool], Awaitable[None]]

#: Expands a seed track into a fresh list of related tracks (radio mode).
RadioExpander = Callable[[Track, int], Awaitable[list[Track]]]

#: Forgets any cached stream URL for a track so the next resolve is fresh.
StreamInvalidator = Callable[[Track], Awaitable[None]]


@dataclass(slots=True)
class PlayerState:
    """A snapshot of everything the UI needs to render the transport."""

    state: PlaybackState = PlaybackState.IDLE
    track: Track | None = None
    position: float = 0.0
    duration: float | None = None
    volume: int = 70
    muted: bool = False
    speed: float = 1.0
    repeat: RepeatMode = RepeatMode.OFF
    shuffle: bool = False
    queue_length: int = 0
    queue_index: int = -1
    stop_after_current: bool = False
    error: str | None = None
    extras: dict[str, Any] = field(default_factory=dict)

    @property
    def progress(self) -> float:
        if not self.duration:
            return 0.0
        return max(0.0, min(1.0, self.position / self.duration))

    @property
    def remaining(self) -> float:
        return max(0.0, (self.duration or 0.0) - self.position)


class PlaybackEngine:
    """Coordinates queue, backend, resolution and statistics."""

    def __init__(
        self,
        *,
        event_bus: EventBus,
        queue: QueueManager,
        config: Config,
        stream_resolver: StreamResolver | None = None,
        play_recorder: PlayRecorder | None = None,
        radio_expander: RadioExpander | None = None,
        stream_invalidator: StreamInvalidator | None = None,
        backend_override: str | None = None,
    ) -> None:
        self._bus = event_bus
        self._queue = queue
        self._config = config
        self._resolve_stream = stream_resolver
        self._record_play = play_recorder
        self._radio_expander = radio_expander
        self._invalidate_stream = stream_invalidator
        # uid of the remote track already retried with a fresh stream URL
        # after the backend failed to open it (so we retry at most once).
        self._stream_retry_uid: str | None = None
        self._tasks = TaskRegistry("player")

        self._state = PlaybackState.IDLE
        self._current: Track | None = None
        self._position = 0.0
        self._duration: float | None = None
        self._listened = 0.0
        self._last_tick = 0.0
        self._scrobbled = False
        self._loading_token = 0
        self._preloaded_uid: str | None = None
        self._position_armed = False
        self._loop: asyncio.AbstractEventLoop | None = None
        self._advance_lock = asyncio.Lock()
        self._degraded = False

        queue.set_repeat(config.playback.repeat)
        queue.set_shuffle(config.playback.shuffle)

        self._backend: AudioBackend = create_backend(
            self._on_backend_event,
            audio=config.audio,
            playback=config.playback,
            force=backend_override,
        )
        self._degraded = isinstance(self._backend, NullBackend) and config.audio.backend != "null"

    # ------------------------------------------------------------ lifecycle --
    def bind_loop(self, loop: asyncio.AbstractEventLoop | None = None) -> None:
        self._loop = loop or asyncio.get_running_loop()

    @property
    def backend_name(self) -> str:
        return self._backend.name

    @property
    def degraded(self) -> bool:
        """True when we fell back to a silent backend."""
        return self._degraded

    async def shutdown(self) -> None:
        await self._flush_play(completed=False)
        await self._tasks.shutdown()
        self._backend.close()
        self._set_state(PlaybackState.IDLE)
        _log.info("Playback engine shut down")

    # --------------------------------------------------------------- state --
    @property
    def state(self) -> PlaybackState:
        return self._state

    @property
    def current_track(self) -> Track | None:
        return self._current

    @property
    def position(self) -> float:
        return self._position

    @property
    def duration(self) -> float | None:
        return self._duration or (self._current.duration if self._current else None)

    def snapshot(self) -> PlayerState:
        return PlayerState(
            state=self._state,
            track=self._current,
            position=self._position,
            duration=self.duration,
            volume=self._config.playback.volume,
            muted=self._config.playback.muted,
            speed=self._config.playback.speed,
            repeat=self._queue.repeat,
            shuffle=self._queue.shuffle,
            queue_length=len(self._queue),
            queue_index=self._queue.index,
            stop_after_current=self._queue.stop_after_current,
            extras={"backend": self._backend.name, "degraded": self._degraded},
        )

    def _set_state(self, state: PlaybackState) -> None:
        if state == self._state:
            return
        previous, self._state = self._state, state
        self._bus.publish(PlaybackStateChanged(state=state, previous=previous))

    # ------------------------------------------------------------- loading --
    async def play_track(self, track: Track, *, start_at: float | None = None) -> bool:
        """Load and start ``track``.

        Returns ``False`` when the track could not be played; the caller
        (usually :meth:`next`) can then skip on rather than stalling.
        """
        self._loading_token += 1
        token = self._loading_token
        await self._flush_play(completed=False)
        if token != self._loading_token:
            return False

        self._current = track
        self._position = 0.0
        self._position_armed = False
        self._duration = track.duration
        self._listened = 0.0
        self._scrobbled = False
        self._last_tick = time.monotonic()

        self._set_state(PlaybackState.LOADING)
        self._bus.publish(
            TrackChanged(track=track, index=self._queue.index, previous=None)
        )

        # Kill whatever is playing right now so the previous track never bleeds
        # into the next one while we resolve and load the new media.
        self._backend.stop()

        try:
            uri = await self._resolve_uri(track)
        except KobramusicError as exc:
            if token != self._loading_token:
                return False  # superseded; the newer request owns the state
            return self._fail(track, exc.message, exc.hint)
        except Exception as exc:  # pragma: no cover - defensive
            if token != self._loading_token:
                return False
            return self._fail(track, f"Could not resolve media: {exc}", None)

        if token != self._loading_token:
            return False  # superseded by a newer request

        resume_at = start_at
        if resume_at is None and self._config.playback.remember_bookmarks:
            resume_at = track.bookmark or 0.0

        if track.uid != self._stream_retry_uid:
            self._stream_retry_uid = None
        try:
            if isinstance(self._backend, NullBackend):
                self._backend.set_expected_duration(track.duration)
            self._backend.load(uri, start_at=resume_at or 0.0, title=track.display_name)
        except PlayerError as exc:
            return self._fail(track, exc.message, exc.hint)

        self._set_state(PlaybackState.PLAYING)
        self._start_ticker()
        self._schedule_preload()
        return True

    async def _resolve_uri(self, track: Track) -> str:
        if track.is_local:
            if not track.exists:
                raise PlayerError(
                    f"File not found: {track.path}",
                    hint="Rescan your library to remove missing files.",
                )
            return track.playback_uri
        if self._resolve_stream is None:
            return track.playback_uri
        return await self._resolve_stream(track)

    def _fail(self, track: Track, message: str, hint: str | None) -> bool:
        _log.warning("Playback failed for %s: %s", track.display_name, message)
        self._set_state(PlaybackState.ERROR)
        self._bus.publish(
            PlaybackErrorOccurred(message=message, track=track, hint=hint, recoverable=True)
        )
        return False

    # ------------------------------------------------------------ transport --
    async def play(self) -> None:
        """Resume, or start the queue if nothing is loaded."""
        if self._state is PlaybackState.PAUSED:
            self._backend.play()
            self._set_state(PlaybackState.PLAYING)
            self._last_tick = time.monotonic()
            self._start_ticker()
            return
        if self._state is PlaybackState.ERROR:
            # The last track failed to load; move on rather than dying.
            await self.next(manual=True)
            return
        current = self._current
        if current is not None:
            if self._state in {PlaybackState.STOPPED, PlaybackState.IDLE}:
                # The backend stopped on its own (device hiccup, stream
                # dropped...).  Restart the track instead of ignoring the key.
                await self.play_track(current)
            return
        async with self._advance_lock:
            # Another coroutine may have started playback while we waited for
            # the lock; re-check so we never double-start.
            if self._current is not None:
                return
            track = self._queue.current or (
                self._queue.set_index(0) if not self._queue.is_empty else None
            )
            if track is not None:
                await self.play_track(track)

    def pause(self) -> None:
        if self._state is not PlaybackState.PLAYING:
            return
        self._backend.pause()
        self._set_state(PlaybackState.PAUSED)

    async def toggle_pause(self) -> None:
        if self._state is PlaybackState.PLAYING:
            self.pause()
        else:
            await self.play()

    async def stop(self) -> None:
        self._loading_token += 1
        token = self._loading_token
        await self._flush_play(completed=False)
        if token != self._loading_token:
            return
        self._backend.stop()
        self._tasks.cancel("ticker")
        self._current = None
        self._position = 0.0
        self._position_armed = False
        self._duration = None
        self._set_state(PlaybackState.STOPPED)
        self._bus.publish(TrackChanged(track=None, index=-1))

    async def next(self, *, manual: bool = True) -> bool:
        """Advance the queue; returns ``False`` when playback ended."""
        async with self._advance_lock:
            attempts = 0
            while attempts < 5:
                attempts += 1
                stop_requested = self._queue.stop_after_current and not manual
                track = self._queue.advance(manual=manual)
                if track is None:
                    if not manual and stop_requested:
                        await self.stop()
                        return False
                    if not manual and await self._maybe_continue_radio():
                        return True
                    await self.stop()
                    return False
                if await self.play_track(track):
                    if await self._maybe_prefill_radio():
                        self._schedule_preload()
                    return True
                if self._current is not track:
                    # A newer request (e.g. the user clicked a track) took
                    # over while we were loading; do not skip past it.
                    return True
            self._bus.publish(
                NotificationRequested(
                    message="Skipped several unplayable tracks in a row",
                    level=NotificationLevel.WARNING,
                )
            )
            await self.stop()
            return False

    async def previous(self) -> bool:
        """Restart the current track, or go back if we just started."""
        if self._position > PREVIOUS_RESTART_THRESHOLD and self._current is not None:
            self.seek(0.0)
            return True
        async with self._advance_lock:
            track = self._queue.previous()
            if track is None:
                return False
            return await self.play_track(track)

    async def play_index(self, position: int) -> bool:
        async with self._advance_lock:
            track = self._queue.set_index(position)
            if track is None:
                return False
            return await self.play_track(track)

    # --------------------------------------------------------------- radio --
    async def start_radio(self, seed: Track | None = None) -> bool:
        """Replace the queue with a radio mix built around ``seed``.

        ``seed`` defaults to the current track.  Returns ``False`` when radio
        is unavailable or nothing related could be found.
        """
        seed = seed or self._current
        if seed is None or self._radio_expander is None:
            return False
        limit = self._config.playback.radio_batch_size
        try:
            tracks = await self._radio_expander(seed, limit)
        except Exception as exc:  # pragma: no cover - defensive
            _log.warning("Radio expansion failed: %s", exc)
            return False
        if not tracks:
            self._bus.publish(
                NotificationRequested(
                    message="No similar tracks found to start a radio.",
                    level=NotificationLevel.WARNING,
                )
            )
            return False
        self._queue.set_tracks(tracks, start_index=0, reason="radio")
        self._bus.publish(
            NotificationRequested(
                message=f"Radio for '{seed.display_title}': {len(tracks)} tracks",
                level=NotificationLevel.SUCCESS,
                title="Radio",
            )
        )
        return await self.play_track(tracks[0])

    def _radio_eligible(self) -> bool:
        """Whether auto-radio is allowed to touch the queue right now."""
        return (
            self._queue.allow_radio
            and self._config.playback.auto_radio
            and self._radio_expander is not None
        )

    def _remaining_after_current(self) -> int:
        """Unplayed tracks after the current one.

        Tracks that have *already* been played but still sit in the queue (for
        example ones appended earlier via ``add_next``) must not count: the
        queue can be exhausted while ``len(queue)`` is still large.
        """
        return max(0, len(self._queue) - self._queue.index - 1)

    async def _expand_radio(self, seed: Track) -> list[Track]:
        expander = self._radio_expander
        if expander is None:
            return []
        limit = self._config.playback.radio_batch_size
        try:
            return await expander(seed, limit)
        except Exception as exc:  # pragma: no cover - defensive
            _log.warning("Radio expansion failed: %s", exc)
            return []

    async def _maybe_prefill_radio(self) -> bool:
        """Top up the queue before it runs dry so there is no dead air.

        Fires as soon as few unplayed tracks remain; the fresh batch is
        appended so the currently playing track is never interrupted.
        """
        if not self._radio_eligible():
            return False
        seed = self._current
        if seed is None:
            return False
        if self._remaining_after_current() > self._config.playback.radio_min_queue:
            return False
        tracks = await self._expand_radio(seed)
        if not tracks:
            return False
        self._queue.add_many(tracks, reason="radio")
        self._bus.publish(
            NotificationRequested(
                message=f"Radio: {len(tracks)} more similar tracks lined up",
                level=NotificationLevel.INFO,
                title="Radio",
            )
        )
        return True

    async def _maybe_continue_radio(self) -> bool:
        """When the queue ends and auto-radio is on, keep the music going."""
        if not self._radio_eligible():
            return False
        seed = self._current
        if seed is None:
            return False
        # Only refill once the queue is genuinely exhausted.  Played tracks
        # that linger from earlier add_next() calls must not block the refill.
        if self._remaining_after_current() > self._config.playback.radio_min_queue:
            return False
        tracks = await self._expand_radio(seed)
        if not tracks:
            return False
        self._queue.set_tracks(tracks, start_index=0, reason="radio")
        self._bus.publish(
            NotificationRequested(
                message=f"Radio: continuing with {len(tracks)} similar tracks",
                level=NotificationLevel.INFO,
                title="Radio",
            )
        )
        return await self.play_track(tracks[0])

    # ---------------------------------------------------------------- seek --
    def seek(self, position: float, *, relative: bool = False) -> None:
        if self._current is None:
            return
        duration = self.duration
        target = self._position + position if relative else position
        target = (
            max(0.0, min(target, max(duration - 0.5, 0.0)))
            if duration
            else max(0.0, target)
        )
        self._backend.seek(target, relative=False)
        delta = target - self._position
        self._position = target
        self._bus.publish(SeekPerformed(position=target, delta=delta))
        self._bus.publish(PlaybackPositionChanged(position=target, duration=duration))

    def seek_forward(self, *, large: bool = False) -> None:
        step = (
            self._config.playback.seek_interval_large
            if large
            else self._config.playback.seek_interval
        )
        self.seek(step, relative=True)

    def seek_backward(self, *, large: bool = False) -> None:
        step = (
            self._config.playback.seek_interval_large
            if large
            else self._config.playback.seek_interval
        )
        self.seek(-step, relative=True)

    def seek_fraction(self, fraction: float) -> None:
        duration = self.duration
        if duration:
            self.seek(duration * max(0.0, min(1.0, fraction)))

    # -------------------------------------------------------------- volume --
    def set_volume(self, volume: int) -> None:
        clamped = max(0, min(100, volume))
        self._config.playback.volume = clamped
        self._backend.set_volume(clamped)
        if clamped > 0 and self._config.playback.muted:
            self._config.playback.muted = False
            self._backend.set_mute(False)
        self._bus.publish(VolumeChanged(volume=clamped, muted=self._config.playback.muted))

    def adjust_volume(self, delta: int) -> None:
        self.set_volume(self._config.playback.volume + delta)

    def toggle_mute(self) -> bool:
        muted = not self._config.playback.muted
        self._config.playback.muted = muted
        self._backend.set_mute(muted)
        self._bus.publish(VolumeChanged(volume=self._config.playback.volume, muted=muted))
        return muted

    # --------------------------------------------------------------- speed --
    def set_speed(self, speed: float) -> None:
        clamped = max(0.25, min(4.0, round(speed, 2)))
        self._config.playback.speed = clamped
        self._backend.set_speed(clamped)
        self._bus.publish(SpeedChanged(speed=clamped))

    def adjust_speed(self, delta: float) -> None:
        self.set_speed(self._config.playback.speed + delta)

    def reset_speed(self) -> None:
        self.set_speed(1.0)

    # --------------------------------------------------------------- modes --
    def cycle_repeat(self) -> RepeatMode:
        mode = self._queue.cycle_repeat()
        self._config.playback.repeat = mode
        self._bus.publish(RepeatModeChanged(mode=mode))
        return mode

    def toggle_shuffle(self) -> bool:
        enabled = self._queue.toggle_shuffle()
        self._config.playback.shuffle = enabled
        self._bus.publish(ShuffleChanged(enabled=enabled))
        return enabled

    def toggle_stop_after_current(self) -> bool:
        self._queue.stop_after_current = not self._queue.stop_after_current
        return self._queue.stop_after_current

    def set_equalizer(self, bands: list[float], *, enabled: bool) -> None:
        self._config.audio.equalizer_bands = bands
        self._config.audio.equalizer_enabled = enabled
        self._backend.set_equalizer(bands, enabled=enabled)

    def audio_levels(self) -> tuple[float, float]:
        return self._backend.audio_levels()

    # ----------------------------------------------------------- bookmarks --
    def bookmark_position(self) -> float | None:
        """Return the position worth remembering for the current track."""
        if self._current is None or not self.duration:
            return None
        # Do not bookmark near the very start or end.
        if self._position < 30 or self._position > self.duration - 30:
            return None
        return self._position

    # -------------------------------------------------------------- ticker --
    def _start_ticker(self) -> None:
        if self._tasks.is_running("ticker"):
            return
        self._tasks.spawn(self._tick_loop(), name="ticker")

    async def _tick_loop(self) -> None:
        """Accumulate listening time and drive the scrobble threshold.

        Position itself is reported by the backend; this loop exists so that
        listening time is measured even for backends that report position
        sparsely, and so scrobbles happen exactly once per play.
        """
        interval = max(0.1, self._config.ui.tick_interval)
        try:
            while self._state in {PlaybackState.PLAYING, PlaybackState.BUFFERING}:
                await asyncio.sleep(interval)
                now = time.monotonic()
                elapsed = now - self._last_tick
                self._last_tick = now
                if self._state is PlaybackState.PLAYING:
                    self._listened += elapsed * self._config.playback.speed
                await self._maybe_scrobble()
        except asyncio.CancelledError:
            raise

    async def _maybe_scrobble(self) -> None:
        if self._scrobbled or self._current is None:
            return
        duration = self.duration
        threshold_seconds = min(
            SCROBBLE_MIN_SECONDS,
            (duration or SCROBBLE_MIN_SECONDS) * self._config.playback.scrobble_threshold,
        )
        if duration:
            threshold_seconds = min(
                threshold_seconds, duration * self._config.playback.scrobble_threshold
            )
        if self._listened >= threshold_seconds:
            self._scrobbled = True
            # The listen is recorded exactly once: at completion (finish/next/
            # stop).  We only latch here so a long play is not counted twice —
            # calling ``_flush_play`` now would create a duplicate history row
            # and double ``play_count``.

    async def _flush_play(self, *, completed: bool, keep_current: bool = False) -> None:
        """Persist the listening event for the current track, once."""
        track = self._current
        if track is None or self._record_play is None or self._listened <= 1.0:
            if not keep_current:
                self._listened = 0.0
            return
        seconds = self._listened
        if not keep_current:
            self._listened = 0.0
        try:
            await self._record_play(track, seconds, completed)
        except Exception:  # pragma: no cover - statistics must never break audio
            _log.exception("Failed to record play for %s", track.display_name)

    # ------------------------------------------------------------- preload --
    def _schedule_preload(self) -> None:
        if not self._config.playback.preload_next or not self._config.playback.gapless:
            return
        upcoming = self._queue.peek_next()
        if upcoming is None or upcoming.uid == self._preloaded_uid:
            return
        self._preloaded_uid = upcoming.uid
        self._tasks.spawn(self._preload(upcoming), name="preload")

    async def _preload(self, track: Track) -> None:
        """Warm the resolver cache so the next track starts instantly."""
        try:
            if track.is_remote and self._resolve_stream is not None:
                await self._resolve_stream(track)
        except Exception as exc:
            _log.debug("Preload of %s failed: %s", track.display_name, exc)

    # ------------------------------------------------------ backend events --
    def _on_backend_event(self, event: BackendEvent) -> None:
        """Bridge backend callbacks (often off-thread) onto the event loop."""
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        with contextlib.suppress(RuntimeError):  # pragma: no cover - shutdown race
            loop.call_soon_threadsafe(self._handle_backend_event, event)

    def _handle_backend_event(self, event: BackendEvent) -> None:
        match event.type:
            case BackendEventType.POSITION:
                if not self._position_armed or self._current is None:
                    # Stale position from the previous file; wait until the new
                    # file has actually started before trusting any positions.
                    return
                self._position = event.position
                if event.duration:
                    self._duration = event.duration
                self._bus.publish(
                    PlaybackPositionChanged(position=self._position, duration=self.duration)
                )
            case BackendEventType.DURATION:
                self._duration = event.duration
            case BackendEventType.STARTED:
                self._position_armed = True
                self._set_state(PlaybackState.PLAYING)
            case BackendEventType.PAUSED:
                if self._state is PlaybackState.PLAYING:
                    self._set_state(PlaybackState.PAUSED)
            case BackendEventType.RESUMED:
                if self._state is PlaybackState.PAUSED:
                    self._set_state(PlaybackState.PLAYING)
                    self._last_tick = time.monotonic()
                    self._start_ticker()
            case BackendEventType.BUFFERING:
                self._bus.publish(BufferingProgress(percent=0.0))
            case BackendEventType.FINISHED:
                if not self._position_armed or self._current is None:
                    # End-of-file from the *previous* media while the next one
                    # loads; acting on it would skip the freshly chosen track.
                    return
                self._position_armed = False
                self._tasks.spawn(
                    self._on_finished(self._current, self._loading_token), name="finished"
                )
            case BackendEventType.STOPPED:
                if not self._position_armed:
                    # A stale stop from the previous file while the next one is
                    # loading; the new track's STARTED event will re-arm us.
                    return
                if self._state not in {PlaybackState.LOADING, PlaybackState.IDLE}:
                    self._set_state(PlaybackState.STOPPED)
            case BackendEventType.ERROR:
                fatal = bool(event.data.get("fatal", True))
                if not fatal:
                    self._bus.publish(
                        PlaybackErrorOccurred(
                            message=event.message or "Playback error",
                            track=self._current,
                            hint=event.data.get("hint"),
                            recoverable=True,
                        )
                    )
                    return
                self._tasks.spawn(
                    self._on_backend_error(
                        self._current,
                        self._loading_token,
                        event.message or "Playback error",
                        event.data.get("hint"),
                    ),
                    name="error-skip",
                )

    async def _on_backend_error(
        self, track: Track | None, token: int, message: str, hint: str | None
    ) -> None:
        """Recover from media the backend could not open or decode."""
        if track is None or token != self._loading_token or track is not self._current:
            return  # stale error from media we already moved away from
        if (
            track.is_remote
            and self._invalidate_stream is not None
            and self._stream_retry_uid != track.uid
        ):
            # Signed stream URLs expire and are bound to the IP that resolved
            # them; a stale cached URL is the most common reason a song "does
            # not play".  Resolve a fresh URL once before giving up on it.
            self._stream_retry_uid = track.uid
            _log.info("Retrying %s with a fresh stream URL", track.display_name)
            try:
                await self._invalidate_stream(track)
            except Exception as exc:  # pragma: no cover - defensive
                _log.debug("Stream invalidation failed: %s", exc)
            if token != self._loading_token or track is not self._current:
                return
            position = self._position if self._position > 1.0 else None
            if await self.play_track(track, start_at=position):
                return
            if track is not self._current:
                return  # superseded while re-resolving
        else:
            _log.warning(
                "Playback failed for %s: %s",
                track.display_name,
                message,
            )
            if hint is None and track.is_remote:
                hint = (
                    "YouTube refused the stream. If this keeps happening, update "
                    "yt-dlp (re-run install.sh)."
                )
            self._bus.publish(
                PlaybackErrorOccurred(message=message, track=track, hint=hint, recoverable=True)
            )
        await self.next(manual=False)

    async def _on_finished(self, track: Track | None = None, token: int | None = None) -> None:
        if track is None:
            track = self._current
        if token is not None and token != self._loading_token:
            return  # a newer track was started before we got here
        played = self._listened
        await self._flush_play(completed=True)
        if self._current is not track or (token is not None and token != self._loading_token):
            # The user already moved on (manual next / queue click) while we
            # were flushing; advancing again would skip their chosen track.
            return
        if track is not None:
            self._bus.publish(
                PlaybackFinished(track=track, played_seconds=played, completed=True)
            )
        await self.next(manual=False)
