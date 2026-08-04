"""Transport bar and status bar."""

from __future__ import annotations

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.reactive import reactive
from textual.widget import Widget
from textual.widgets import Static

from kobramusic.constants import ASCII_ICONS, ICONS
from kobramusic.models.enums import PlaybackState, RepeatMode
from kobramusic.models.track import Track
from kobramusic.utils.scripts import display as display_text
from kobramusic.utils.text import ellipsize, format_duration


def icons(unicode_enabled: bool) -> dict[str, str]:
    return ICONS if unicode_enabled else ASCII_ICONS


class SeekBar(Static):
    """Click-to-seek progress bar drawn with block characters."""

    position = reactive(0.0)
    duration = reactive(0.0)

    class Seeked(Widget.Message):
        def __init__(self, fraction: float) -> None:
            self.fraction = fraction
            super().__init__()

    def __init__(self, *, style: str = "smooth", **kwargs: object) -> None:
        super().__init__(**kwargs)
        self._style = style

    def watch_position(self) -> None:
        self.refresh()

    def watch_duration(self) -> None:
        self.refresh()

    def render(self) -> Text:
        width = max(1, self.size.width)
        fraction = (self.position / self.duration) if self.duration else 0.0
        fraction = max(0.0, min(1.0, fraction))
        filled = int(fraction * width)

        if self._style == "ascii":
            body = "=" * filled + ">" + "-" * max(0, width - filled - 1)
            return Text(body[:width], style="bold")
        if self._style == "blocks":
            body = "█" * filled + "░" * (width - filled)
            return Text(body, style="bold")

        # Smooth: an eighth-block remainder gives sub-cell resolution.
        remainder = (fraction * width) - filled
        partial = " ▏▎▍▌▋▊▉"[int(remainder * 8)] if filled < width else ""
        body = "█" * filled + partial + " " * max(0, width - filled - len(partial))
        text = Text()
        text.append(body[:filled], style="bold")
        if partial:
            text.append(partial, style="bold")
        text.append(" " * max(0, width - filled - len(partial)), style="dim")
        return text

    def on_click(self, event: object) -> None:
        width = max(1, self.size.width)
        offset = getattr(getattr(event, "offset", None), "x", 0)
        self.post_message(self.Seeked(max(0.0, min(1.0, offset / width))))


class PlayerBar(Widget):
    """Bottom transport: title, transport glyphs, progress and volume."""

    DEFAULT_CSS = ""

    track: reactive[Track | None] = reactive(None)
    state: reactive[PlaybackState] = reactive(PlaybackState.IDLE)
    position: reactive[float] = reactive(0.0)
    duration: reactive[float] = reactive(0.0)
    volume: reactive[int] = reactive(70)
    muted: reactive[bool] = reactive(False)
    repeat: reactive[RepeatMode] = reactive(RepeatMode.OFF)
    shuffle: reactive[bool] = reactive(False)
    radio: reactive[bool] = reactive(False)
    speed: reactive[float] = reactive(1.0)

    def __init__(self, *, unicode_icons: bool = True, bar_style: str = "smooth") -> None:
        super().__init__(id="player-bar")
        self._icons = icons(unicode_icons)
        self._bar_style = bar_style

    def compose(self) -> ComposeResult:
        with Horizontal():
            with Vertical(id="now-playing"):
                yield Static("Nothing playing", id="track-title")
                yield Static("", id="track-artist")
            yield Static("", id="transport")
        with Horizontal(id="progress-row"):
            yield Static("0:00", id="time-elapsed")
            yield SeekBar(style=self._bar_style, id="seek-bar")
            yield Static("--:--", id="time-total")

    # ------------------------------------------------------------ reactives --
    def watch_track(self, track: Track | None) -> None:
        title = self.query_one("#track-title", Static)
        artist = self.query_one("#track-artist", Static)
        if track is None:
            title.update("Nothing playing")
            artist.update("")
            return
        badge = ""
        if track.favorite:
            badge = f" {self._icons['heart']}"
        if track.is_remote:
            badge += f" [{self._icons['youtube']}]"
        title.update(
            Text(ellipsize(display_text(track.display_title), max(10, self.size.width // 2)) + badge)
        )
        subtitle = display_text(track.display_artist)
        if track.album and track.album not in {"Unknown Album", "YouTube"}:
            subtitle += f" · {display_text(track.album)}"
        artist.update(Text(subtitle, style="dim"))

    def watch_state(self, _state: PlaybackState) -> None:
        self._refresh_transport()

    def watch_repeat(self, _mode: RepeatMode) -> None:
        self._refresh_transport()

    def watch_shuffle(self, _enabled: bool) -> None:
        self._refresh_transport()

    def watch_radio(self, _enabled: bool) -> None:
        self._refresh_transport()

    def watch_volume(self, _volume: int) -> None:
        self._refresh_transport()

    def watch_muted(self, _muted: bool) -> None:
        self._refresh_transport()

    def watch_speed(self, _speed: float) -> None:
        self._refresh_transport()

    def watch_position(self, value: float) -> None:
        try:
            self.query_one("#seek-bar", SeekBar).position = value
            self.query_one("#time-elapsed", Static).update(format_duration(value))
        except Exception:
            pass

    def watch_duration(self, value: float) -> None:
        try:
            self.query_one("#seek-bar", SeekBar).duration = value
            self.query_one("#time-total", Static).update(
                format_duration(value) if value else "--:--"
            )
        except Exception:
            pass

    def _refresh_transport(self) -> None:
        try:
            widget = self.query_one("#transport", Static)
        except Exception:
            return
        glyph = {
            PlaybackState.PLAYING: self._icons["play"],
            PlaybackState.PAUSED: self._icons["pause"],
            PlaybackState.BUFFERING: self._icons["spinner"],
            PlaybackState.LOADING: self._icons["spinner"],
        }.get(self.state, self._icons["stop"])

        repeat_glyph = {
            RepeatMode.OFF: self._icons["repeat_off"],
            RepeatMode.ONE: self._icons["repeat_one"],
            RepeatMode.ALL: self._icons["repeat_all"],
        }[self.repeat]

        volume_glyph = self._icons["mute"] if self.muted else self._icons["volume"]
        parts = [
            glyph,
            repeat_glyph,
            self._icons["shuffle"] if self.shuffle else "",
            self._icons["radio"] if self.radio else "",
            f"{volume_glyph} {0 if self.muted else self.volume}%",
        ]
        if abs(self.speed - 1.0) > 0.01:
            parts.append(f"×{self.speed:g}")
        widget.update(Text("  ".join(p for p in parts if p)))


class StatusBar(Static):
    """One-line context bar: queue size, library state, transient messages."""

    def __init__(self) -> None:
        super().__init__("", id="status-bar")
        self._left = "Ready"
        self._right = ""

    def set_left(self, text: str) -> None:
        self._left = text
        self._compose_text()

    def set_right(self, text: str) -> None:
        self._right = text
        self._compose_text()

    def _compose_text(self) -> None:
        width = max(20, self.size.width)
        gap = max(1, width - len(self._left) - len(self._right) - 2)
        self.update(Text(f"{self._left}{' ' * gap}{self._right}"))
