"""Audio backend abstraction.

The engine only ever talks to :class:`AudioBackend`.  Two implementations ship
with Kobramusic:

``MpvBackend``
    libmpv via ``python-mpv``.  Real gapless playback, streaming, seeking,
    speed control and a ten-band equaliser through ``af``.
``NullBackend``
    A wall-clock simulation used by the test-suite and as a graceful fallback
    when libmpv is missing, so the rest of the app stays explorable.
"""

from __future__ import annotations

import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum, auto
from typing import Any

from kobramusic.config.schema import AudioConfig, PlaybackConfig
from kobramusic.errors import BackendUnavailableError, PlayerError
from kobramusic.utils.logging import get_logger

_log = get_logger("player.backend")


class BackendEventType(StrEnum):
    STARTED = auto()
    FINISHED = auto()
    PAUSED = auto()
    RESUMED = auto()
    STOPPED = auto()
    POSITION = auto()
    DURATION = auto()
    BUFFERING = auto()
    ERROR = auto()
    METADATA = auto()
    IDLE = auto()


@dataclass(slots=True, frozen=True)
class BackendEvent:
    """A notification emitted from the backend, possibly off-thread."""

    type: BackendEventType
    position: float = 0.0
    duration: float | None = None
    message: str = ""
    data: dict[str, Any] = field(default_factory=dict)


BackendCallback = Callable[[BackendEvent], None]


class AudioBackend(ABC):
    """Interface every backend must satisfy."""

    name: str = "abstract"

    def __init__(self, callback: BackendCallback) -> None:
        self._callback = callback
        self._closed = False

    # ------------------------------------------------------------- transport --
    @abstractmethod
    def load(self, uri: str, *, start_at: float = 0.0, title: str | None = None) -> None:
        """Begin loading ``uri`` and start playback."""

    @abstractmethod
    def play(self) -> None: ...

    @abstractmethod
    def pause(self) -> None: ...

    @abstractmethod
    def stop(self) -> None: ...

    @abstractmethod
    def seek(self, position: float, *, relative: bool = False) -> None: ...

    # ------------------------------------------------------------ properties --
    @property
    @abstractmethod
    def position(self) -> float: ...

    @property
    @abstractmethod
    def duration(self) -> float | None: ...

    @property
    @abstractmethod
    def is_playing(self) -> bool: ...

    @property
    @abstractmethod
    def is_paused(self) -> bool: ...

    @abstractmethod
    def set_volume(self, volume: int) -> None: ...

    @abstractmethod
    def set_mute(self, muted: bool) -> None: ...

    @abstractmethod
    def set_speed(self, speed: float) -> None: ...

    # ------------------------------------------------------------- optional --
    def preload(self, uri: str) -> None:
        """Hint the next URI for gapless playback.  No-op by default."""

    def set_equalizer(self, bands: list[float], *, enabled: bool) -> None:
        """Apply a ten-band equaliser.  No-op by default."""

    def audio_levels(self) -> tuple[float, float]:
        """Return ``(peak, rms)`` in the range 0..1 when the backend can."""
        return (0.0, 0.0)

    def available_devices(self) -> list[tuple[str, str]]:
        return [("auto", "System default")]

    # ------------------------------------------------------------ lifecycle --
    @abstractmethod
    def close(self) -> None: ...

    def emit(self, event: BackendEvent) -> None:
        if self._closed:
            return
        try:
            self._callback(event)
        except Exception:  # pragma: no cover - a bad subscriber must not kill audio
            _log.exception("Backend callback raised")


# --------------------------------------------------------------------------- #
# libmpv
# --------------------------------------------------------------------------- #
class MpvBackend(AudioBackend):
    """libmpv-backed implementation."""

    name = "mpv"

    def __init__(
        self,
        callback: BackendCallback,
        *,
        audio: AudioConfig,
        playback: PlaybackConfig,
    ) -> None:
        super().__init__(callback)
        self._audio = audio
        self._playback = playback
        self._duration: float | None = None
        self._position: float = 0.0
        self._loading = False
        self._pending_seek: float | None = None
        self._levels: dict[str, Any] = {}
        self._lock = threading.RLock()

        try:
            import mpv  # noqa: PLC0415 - deliberately lazy
        except (ImportError, OSError) as exc:
            raise BackendUnavailableError(
                "libmpv could not be loaded", cause=exc
            ) from exc

        options: dict[str, Any] = {
            "video": False,
            "audio_display": False,
            "terminal": False,
            "input_default_bindings": False,
            "input_vo_keyboard": False,
            "osc": False,
            "ytdl": False,  # we resolve URLs ourselves with yt-dlp
            "keep_open": "no",
            "gapless_audio": "weak" if playback.gapless else "no",
            "cache": "yes",
            "demuxer_max_bytes": "48MiB",
            "audio_client_name": "kobramusic",
            "volume_max": 130,
            "prefetch_playlist": "yes",
        }
        if audio.output_device and audio.output_device != "auto":
            options["audio_device"] = audio.output_device
        if audio.replaygain != "no":
            options["replaygain"] = audio.replaygain
        if audio.audio_buffer_seconds:
            options["cache_secs"] = audio.audio_buffer_seconds
        options.update(audio.extra_mpv_options)

        try:
            self._mpv = mpv.MPV(**options)
        except Exception as exc:  # pragma: no cover - depends on host mpv build
            raise BackendUnavailableError(
                f"libmpv rejected the startup options: {exc}", cause=exc
            ) from exc

        self._install_observers()
        try:
            self._apply_audio_filter()
        except Exception as exc:  # pragma: no cover - depends on the host mpv build
            # A missing lavfi filter only costs us the visualiser/equaliser;
            # it must never prevent audio from playing.
            _log.warning("Audio filter chain rejected by mpv: %s", exc)
        self.set_volume(playback.volume)
        self.set_mute(playback.muted)
        self.set_speed(playback.speed)
        _log.info("mpv backend ready (%s)", getattr(self._mpv, "mpv_version", "unknown"))

    # ------------------------------------------------------------ observers --
    def _install_observers(self) -> None:
        mpv_player = self._mpv

        @mpv_player.property_observer("time-pos")
        def _on_time(_name: str, value: Any) -> None:
            if self._loading:
                # mpv still reports the previous file's position while the next
                # file loads; dropping those keeps the timeline honest.
                return
            if isinstance(value, (int, float)):
                self._position = float(value)
                self.emit(
                    BackendEvent(
                        BackendEventType.POSITION,
                        position=self._position,
                        duration=self._duration,
                    )
                )

        @mpv_player.property_observer("duration")
        def _on_duration(_name: str, value: Any) -> None:
            if self._loading:
                return
            if isinstance(value, (int, float)) and value > 0:
                self._duration = float(value)
                self.emit(BackendEvent(BackendEventType.DURATION, duration=self._duration))
                pending = self._pending_seek
                if pending is not None:
                    self._pending_seek = None
                    self.seek(pending)

        @mpv_player.property_observer("pause")
        def _on_pause(_name: str, value: Any) -> None:
            if value is None:
                return
            event = BackendEventType.PAUSED if value else BackendEventType.RESUMED
            self.emit(BackendEvent(event, position=self._position, duration=self._duration))

        @mpv_player.property_observer("paused-for-cache")
        def _on_cache(_name: str, value: Any) -> None:
            if value:
                self.emit(BackendEvent(BackendEventType.BUFFERING, position=self._position))

        @mpv_player.property_observer("core-idle")
        def _on_idle(_name: str, value: Any) -> None:
            if value and self._loading:
                return

        @mpv_player.event_callback("end-file")
        def _on_end(event: Any) -> None:
            reason = _end_reason(event)
            if reason in {"eof", "EOF"}:
                self.emit(
                    BackendEvent(
                        BackendEventType.FINISHED,
                        position=self._position,
                        duration=self._duration,
                    )
                )
            elif reason == "error":
                self.emit(
                    BackendEvent(
                        BackendEventType.ERROR,
                        message="Playback failed — the media could not be opened or decoded",
                    )
                )
            else:
                self.emit(BackendEvent(BackendEventType.STOPPED, position=self._position))

        @mpv_player.event_callback("file-loaded")
        def _on_loaded(_event: Any) -> None:
            self._loading = False
            # The duration observer may have fired (and been ignored) while the
            # file was still loading, so pick the value up here as well.
            try:
                duration = mpv_player.duration
            except Exception:  # pragma: no cover
                duration = None
            if isinstance(duration, (int, float)) and duration > 0:
                self._duration = float(duration)
            pending = self._pending_seek
            if pending is not None:
                self._pending_seek = None
                self.seek(pending)
            self.emit(
                BackendEvent(
                    BackendEventType.STARTED,
                    position=self._position,
                    duration=self._duration,
                )
            )

        # astats exposes loudness metadata; we read it for the visualiser.
        @mpv_player.property_observer("af-metadata/level")
        def _on_level(_name: str, value: Any) -> None:
            if isinstance(value, dict):
                self._levels = value

    # ------------------------------------------------------------- transport --
    def load(self, uri: str, *, start_at: float = 0.0, title: str | None = None) -> None:
        with self._lock:
            self._loading = True
            self._position = 0.0
            self._duration = None
            self._pending_seek = start_at if start_at > 0.5 else None
            try:
                if title:
                    self._mpv.force_media_title = title
                self._mpv.pause = False
                self._mpv.play(uri)
            except Exception as exc:
                self._loading = False
                raise PlayerError(f"mpv refused to load the media: {exc}", cause=exc) from exc

    def play(self) -> None:
        try:
            self._mpv.pause = False
        except Exception as exc:  # pragma: no cover
            _log.debug("play() failed: %s", exc)

    def pause(self) -> None:
        try:
            self._mpv.pause = True
        except Exception as exc:  # pragma: no cover
            _log.debug("pause() failed: %s", exc)

    def stop(self) -> None:
        try:
            self._mpv.command("stop")
        except Exception as exc:  # pragma: no cover
            _log.debug("stop() failed: %s", exc)
        self._position = 0.0
        self._duration = None
        self.emit(BackendEvent(BackendEventType.STOPPED))

    def seek(self, position: float, *, relative: bool = False) -> None:
        try:
            if relative:
                self._mpv.command("seek", position, "relative")
            else:
                self._mpv.command("seek", max(0.0, position), "absolute")
        except Exception as exc:
            # Seeking a stream that has not buffered yet is common and benign.
            _log.debug("Seek to %.2f failed: %s", position, exc)

    # ------------------------------------------------------------ properties --
    @property
    def position(self) -> float:
        return self._position

    @property
    def duration(self) -> float | None:
        return self._duration

    @property
    def is_playing(self) -> bool:
        try:
            return not bool(self._mpv.pause) and not bool(self._mpv.core_idle)
        except Exception:  # pragma: no cover
            return False

    @property
    def is_paused(self) -> bool:
        try:
            return bool(self._mpv.pause)
        except Exception:  # pragma: no cover
            return False

    def set_volume(self, volume: int) -> None:
        try:
            self._mpv.volume = max(0, min(130, int(volume)))
        except Exception as exc:  # pragma: no cover
            _log.debug("Volume change failed: %s", exc)

    def set_mute(self, muted: bool) -> None:
        try:
            self._mpv.mute = bool(muted)
        except Exception as exc:  # pragma: no cover
            _log.debug("Mute change failed: %s", exc)

    def set_speed(self, speed: float) -> None:
        try:
            self._mpv.speed = max(0.25, min(4.0, float(speed)))
        except Exception as exc:  # pragma: no cover
            _log.debug("Speed change failed: %s", exc)

    def audio_levels(self) -> tuple[float, float]:
        """Return ``(peak, rms)`` in the range 0..1 from the astats filter."""
        levels = self._levels
        if not levels:
            return (0.0, 0.0)
        peak_db = _find_level(levels, "Peak_level")
        rms_db = _find_level(levels, "RMS_level")
        return (_db_to_linear(peak_db), _db_to_linear(rms_db))

    def preload(self, uri: str) -> None:
        """Queue ``uri`` so mpv can start its demuxer before we need it."""
        try:
            self._mpv.command("loadfile", uri, "append")
        except Exception as exc:  # pragma: no cover
            _log.debug("Preload failed: %s", exc)

    def set_equalizer(self, bands: list[float], *, enabled: bool) -> None:
        """Build an ``anequalizer`` filter chain from the band gains."""
        try:
            self._apply_audio_filter(bands=bands, enabled=enabled)
        except Exception as exc:
            _log.warning("Equalizer could not be applied: %s", exc)

    def _apply_audio_filter(
        self, *, bands: list[float] | None = None, enabled: bool | None = None
    ) -> None:
        """Compose the audio filter chain.

        The chain always ends with ``astats`` (labelled ``level``) so the
        visualiser can read loudness metadata; the equaliser, when enabled,
        is prepended to it.
        """
        if bands is None:
            bands = self._audio.equalizer_bands
        if enabled is None:
            enabled = self._audio.equalizer_enabled

        filters: list[str] = []
        if enabled and any(abs(gain) > 0.01 for gain in bands):
            # Read from the instance: on a slots dataclass the class attribute
            # is a member descriptor, not the tuple of frequencies.
            frequencies = self._audio.BAND_FREQUENCIES
            segments = [
                f"c0 f={freq} w={max(freq * 0.7, 20):.0f} g={gain:.1f} t=0|"
                f"c1 f={freq} w={max(freq * 0.7, 20):.0f} g={gain:.1f} t=0"
                for freq, gain in zip(frequencies, bands, strict=False)
                if abs(gain) > 0.01
            ]
            if segments:
                filters.append(f"lavfi=[anequalizer={'|'.join(segments)}]")
        # reset=1 makes astats report per-frame levels instead of cumulative
        # ones, otherwise the visualiser freezes at the loudest peak so far.
        filters.append("@level:lavfi=[astats=metadata=1:reset=1]")
        self._mpv.af = ",".join(filters)

    def available_devices(self) -> list[tuple[str, str]]:
        try:
            devices = self._mpv.audio_device_list or []
            return [(d.get("name", "auto"), d.get("description", "")) for d in devices]
        except Exception:  # pragma: no cover
            return super().available_devices()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._mpv.terminate()
        except Exception as exc:  # pragma: no cover
            _log.debug("mpv terminate failed: %s", exc)
        _log.info("mpv backend closed")


def _find_level(levels: dict[str, Any], suffix: str) -> str:
    """Find a ``...RMS_level`` / ``...Peak_level`` value in astats metadata."""
    for key, value in levels.items():
        if isinstance(key, str) and key.endswith(suffix):
            if isinstance(value, (int, float, str)):
                return str(value)
    return "-inf"


def _db_to_linear(value: str) -> float:
    """Convert an astats dBFS value to a 0..1 amplitude."""
    try:
        db = float(value)
    except (TypeError, ValueError):
        return 0.0
    if db <= -60 or db >= 0:
        return 0.0 if db <= -60 else 1.0
    return min(1.0, 10 ** (db / 20.0))


_MPV_END_REASONS = {
    0: "eof",
    1: "restarted",
    2: "aborted",
    3: "quit",
    4: "error",
    5: "redirect",
}


def _end_reason(event: Any) -> str:
    """Extract the ``end-file`` reason across python-mpv versions."""
    data = getattr(event, "data", None) or {}
    reason = getattr(data, "reason", None)
    if reason is None and isinstance(data, dict):
        reason = data.get("reason")
    if reason is None:
        reason = getattr(event, "reason", None)
    if reason is not None and hasattr(reason, "value"):  # ctypes c_int -> enum
        reason = reason.value
    if isinstance(reason, bytes):
        reason = reason.decode("utf-8", "replace")
    if isinstance(reason, int) and reason in _MPV_END_REASONS:
        return _MPV_END_REASONS[reason]
    return str(reason or "unknown").lower()


# --------------------------------------------------------------------------- #
# Null backend
# --------------------------------------------------------------------------- #
class NullBackend(AudioBackend):
    """Silent backend that advances a wall clock.

    Enables the full UI, queue logic and statistics to be exercised without any
    audio hardware — invaluable in CI and on machines without libmpv.
    """

    name = "null"

    def __init__(self, callback: BackendCallback, *, tick: float = 0.25) -> None:
        super().__init__(callback)
        self._tick = tick
        self._position = 0.0
        self._duration: float | None = None
        self._playing = False
        self._paused = False
        self._volume = 70
        self._muted = False
        self._speed = 1.0
        self._thread: threading.Thread | None = None
        self._stop_flag = threading.Event()

    def load(self, uri: str, *, start_at: float = 0.0, title: str | None = None) -> None:
        self._stop_thread()
        self._position = max(0.0, start_at)
        self._duration = self._duration or 180.0
        self._playing = True
        self._paused = False
        self._stop_flag.clear()
        self._thread = threading.Thread(target=self._run, name="null-backend", daemon=True)
        self._thread.start()
        self.emit(BackendEvent(BackendEventType.STARTED, position=self._position,
                               duration=self._duration, data={"uri": uri, "title": title or ""}))

    def set_expected_duration(self, duration: float | None) -> None:
        """Let the engine tell us how long the (silent) track should be."""
        self._duration = duration or 180.0

    def _run(self) -> None:
        while not self._stop_flag.wait(self._tick):
            if self._paused or not self._playing:
                continue
            self._position += self._tick * self._speed
            duration = self._duration or 0.0
            if duration and self._position >= duration:
                self._position = duration
                self._playing = False
                self.emit(BackendEvent(BackendEventType.FINISHED, position=self._position,
                                       duration=self._duration))
                return
            self.emit(BackendEvent(BackendEventType.POSITION, position=self._position,
                                   duration=self._duration))

    def _stop_thread(self) -> None:
        self._stop_flag.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)
        self._thread = None

    def play(self) -> None:
        self._paused = False
        self._playing = True
        self.emit(BackendEvent(BackendEventType.RESUMED, position=self._position))

    def pause(self) -> None:
        self._paused = True
        self.emit(BackendEvent(BackendEventType.PAUSED, position=self._position))

    def stop(self) -> None:
        self._stop_thread()
        self._playing = False
        self._paused = False
        self._position = 0.0
        self.emit(BackendEvent(BackendEventType.STOPPED))

    def seek(self, position: float, *, relative: bool = False) -> None:
        target = self._position + position if relative else position
        limit = self._duration or 0.0
        self._position = max(0.0, min(target, limit) if limit else max(0.0, target))
        self.emit(BackendEvent(BackendEventType.POSITION, position=self._position,
                               duration=self._duration))

    @property
    def position(self) -> float:
        return self._position

    @property
    def duration(self) -> float | None:
        return self._duration

    @property
    def is_playing(self) -> bool:
        return self._playing and not self._paused

    @property
    def is_paused(self) -> bool:
        return self._paused

    def set_volume(self, volume: int) -> None:
        self._volume = max(0, min(130, volume))

    def set_mute(self, muted: bool) -> None:
        self._muted = muted

    def set_speed(self, speed: float) -> None:
        self._speed = max(0.25, min(4.0, speed))

    def audio_levels(self) -> tuple[float, float]:
        if not self.is_playing or self._muted:
            return (0.0, 0.0)
        # A gentle deterministic pulse so the visualiser has something to show.
        phase = (time.monotonic() * 2.0) % 1.0
        level = 0.35 + 0.25 * abs(0.5 - phase) * 2
        return (level, level * 0.8)

    def close(self) -> None:
        self._closed = True
        self._stop_thread()


def create_backend(
    callback: BackendCallback,
    *,
    audio: AudioConfig,
    playback: PlaybackConfig,
    force: str | None = None,
) -> AudioBackend:
    """Instantiate the configured backend, degrading gracefully.

    When libmpv is unavailable we log a prominent warning and fall back to
    :class:`NullBackend` rather than aborting startup, so users can still
    browse their library and read the installation hint in the UI.
    """
    requested = (force or audio.backend or "mpv").lower()
    if requested == "null":
        return NullBackend(callback)
    try:
        return MpvBackend(callback, audio=audio, playback=playback)
    except BackendUnavailableError as exc:
        _log.error("%s — %s", exc.message, exc.hint)
        backend = NullBackend(callback)
        callback(
            BackendEvent(
                BackendEventType.ERROR,
                message="libmpv was not found; running without audio",
                data={"hint": exc.hint or "", "fatal": False},
            )
        )
        return backend
