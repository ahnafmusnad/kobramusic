"""Sidebar, queue, lyrics, visualiser and artwork panels."""

from __future__ import annotations

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.reactive import reactive
from textual.widget import Widget
from textual.widgets import Button, DataTable, Static

from kobramusic.config.schema import VisualizerConfig
from kobramusic.models.lyrics import Lyrics
from kobramusic.models.track import Track
from kobramusic.utils.scripts import display as display_text
from kobramusic.utils.text import ellipsize
from kobramusic.visualizer.spectrum import SpectrumAnalyzer, render_visualizer

NAV_ITEMS: tuple[tuple[str, str, str], ...] = (
    ("home", "Home", "⌂"),
    ("library", "Local", "♪"),
    ("playlists", "Playlists", "≡"),
    ("queue", "Queue", "⏭"),
    ("search", "Search", "🔍"),
    ("downloads", "Downloads", "⬇"),
    ("statistics", "Statistics", "📊"),
    ("settings", "Settings", "⚙"),
)


class Sidebar(Horizontal):
    """Top navigation bar."""

    class Navigate(Widget.Message):
        def __init__(self, view: str) -> None:
            self.view = view
            super().__init__()

    def __init__(self, *, unicode_icons: bool = True) -> None:
        super().__init__(id="sidebar")
        self._unicode = unicode_icons

    def compose(self) -> ComposeResult:
        for key, label, icon in NAV_ITEMS:
            yield Button(
                f"{icon} {label}" if self._unicode else label,
                id=f"nav-{key}",
                classes="nav-item",
            )

    def on_button_pressed(self, event: Button.Pressed) -> None:
        identifier = event.button.id or ""
        if identifier.startswith("nav-"):
            self.post_message(self.Navigate(identifier[4:]))

    def highlight(self, view: str) -> None:
        for key, _label, _icon in NAV_ITEMS:
            try:
                button = self.query_one(f"#nav-{key}", Button)
            except Exception:
                continue
            button.set_class(key == view, "active")


class QueuePanel(Widget):
    """Compact, always-visible view of what is coming next."""

    class TrackActivated(Widget.Message):
        def __init__(self, index: int) -> None:
            self.index = index
            super().__init__()

    def __init__(self) -> None:
        super().__init__()
        self._tracks: tuple[Track, ...] = ()
        self._index = -1

    def compose(self) -> ComposeResult:
        yield Static(Text("QUEUE", style="bold"), classes="panel-title")
        table = DataTable(id="queue-table", cursor_type="row", zebra_stripes=False)
        table.add_columns(" ", "Title", "Time")
        yield table

    def update_queue(self, tracks: tuple[Track, ...], index: int) -> None:
        self._tracks = tracks
        self._index = index
        try:
            table = self.query_one("#queue-table", DataTable)
        except Exception:
            return
        table.clear()
        width = max(12, self.size.width - 14)
        for position, track in enumerate(tracks):
            marker = "▶" if position == index else str(position + 1)
            label = ellipsize(f"{display_text(track.display_artist)} — {display_text(track.display_title)}", width)
            style = "bold" if position == index else ""
            table.add_row(
                Text(marker, style="bold" if position == index else "dim"),
                Text(label, style=style),
                Text(track.duration_text, style="dim"),
                key=str(position),
            )
        if 0 <= index < len(tracks):
            try:
                table.move_cursor(row=index)
            except Exception:
                pass

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        try:
            self.post_message(self.TrackActivated(int(str(event.row_key.value))))
        except (TypeError, ValueError):
            pass


class LyricsPanel(VerticalScroll):
    """Scrolling lyrics with the active line highlighted."""

    class SeekRequested(Widget.Message):
        def __init__(self, position: float) -> None:
            self.position = position
            super().__init__()

    def __init__(self, *, centered: bool = True) -> None:
        super().__init__()
        self._lyrics: Lyrics | None = None
        self._active = -1
        self._centered = centered

    def compose(self) -> ComposeResult:
        yield Static(Text("LYRICS", style="bold"), classes="panel-title")
        yield Static("No lyrics loaded", id="lyrics-body", classes="subtle")

    def set_lyrics(self, lyrics: Lyrics | None) -> None:
        self._lyrics = lyrics
        self._active = -1
        if lyrics is None or lyrics.is_empty:
            self._body().update(Text("No lyrics found", style="dim"))
            return
        self._render_lyrics(0.0)

    def update_position(self, position: float) -> None:
        if self._lyrics is None or not self._lyrics.is_synced:
            return
        index = self._lyrics.index_at(position)
        if index != self._active:
            self._active = index
            self._render_lyrics(position)

    def _body(self) -> Static:
        return self.query_one("#lyrics-body", Static)

    def _render_lyrics(self, position: float) -> None:
        lyrics = self._lyrics
        if lyrics is None:
            return
        text = Text()
        if lyrics.is_synced:
            window = lyrics.window(position, before=6, after=12)
            for index, line in window:
                if index == self._active:
                    text.append(f"  {line.text or '♪'}\n", style="bold")
                else:
                    text.append(f"  {line.text}\n", style="dim")
        else:
            for line in lyrics.lines:
                text.append(f"  {line.text}\n", style="dim")
        self._body().update(text)
        if self._centered and lyrics.is_synced and self._active > 4:
            self.scroll_to(y=max(0, self._active - 5), animate=False)


class TrackInfoPanel(Widget):
    """Now-playing details: channel, release date, views, codec, etc."""

    def __init__(self) -> None:
        super().__init__()
        self._track: Track | None = None

    def compose(self) -> ComposeResult:
        yield Static("", id="track-info")
        yield Static("", id="track-loading", classes="subtle")

    def set_track(self, track: Track | None) -> None:
        self._track = track
        try:
            widget = self.query_one("#track-info", Static)
        except Exception:
            return
        widget.update(self._build_text(track))

    def set_loading_hint(self, loading: bool) -> None:
        try:
            widget = self.query_one("#track-loading", Static)
        except Exception:
            return
        widget.update(Text("Loading track…", style="italic") if loading else "")

    def _build_text(self, track: Track | None) -> Text:
        text = Text()
        if track is None:
            text.append("Nothing playing", style="dim")
            return text

        text.append(display_text(track.display_title) + "\n", style="bold")

        subtitle = display_text(track.display_artist)
        if track.album and track.album not in {"Unknown Album", "YouTube"}:
            subtitle += f" · {display_text(track.album)}"
            if track.year:
                subtitle += f" ({track.year})"
        text.append(subtitle + "\n", style="dim")

        if track.is_remote:
            if track.uploader:
                text.append(f"Channel: {track.uploader}\n", style="dim")
            details: list[str] = []
            released = _release_date(track)
            if released:
                details.append(f"Released: {released}")
            if track.view_count is not None:
                details.append(f"{_compact_number(track.view_count)} views")
            if track.like_count is not None:
                details.append(f"{_compact_number(track.like_count)} likes")
            if track.is_live:
                details.append("live")
            if details:
                text.append(" · ".join(details), style="dim")
        else:
            parts: list[str] = []
            if track.track_number_text != "—":
                parts.append(f"Track {track.track_number_text}")
            if track.genre:
                parts.append(track.genre)
            if track.duration:
                parts.append(track.duration_text)
            if track.metadata.summary() != "—":
                parts.append(track.metadata.summary())
            if parts:
                text.append(" · ".join(parts), style="dim")

        return text


def _release_date(track: Track) -> str | None:
    if track.upload_date:
        return track.upload_date.strftime("%Y-%m-%d")
    if track.year:
        return str(track.year)
    return None


def _compact_number(value: int) -> str:
    """Format 1234567 as 1.2M, 45000 as 45K."""
    if value >= 1_000_000_000:
        return f"{value / 1_000_000_000:.1f}B".rstrip("0").rstrip(".")
    if value >= 1_000_000:
        return f"{value / 1_000_000:.1f}M".rstrip("0").rstrip(".")
    if value >= 1_000:
        return f"{value / 1_000:.1f}K".rstrip("0").rstrip(".")
    return str(value)


class VisualizerWidget(Static):
    """Renders the spectrum analyser."""

    def __init__(self, config: VisualizerConfig, *, unicode_icons: bool = True) -> None:
        super().__init__("")
        self._config = config
        self._analyzer = SpectrumAnalyzer(config)
        self._unicode = unicode_icons
        self._playing = False

    def set_playing(self, playing: bool) -> None:
        self._playing = playing
        if not playing:
            self._analyzer.reset()

    def tick(self, peak: float, rms: float) -> None:
        self._analyzer.update(peak, rms, playing=self._playing)
        width = max(4, self.size.width)
        height = max(3, min(self._config.height, self.size.height or self._config.height))
        self._analyzer.resize(min(self._config.bands, width))
        self.update(
            render_visualizer(
                self._analyzer,
                self._config,
                width=width,
                height=height,
                unicode_icons=self._unicode,
            )
        )


class ArtworkWidget(Static):
    """Album art rendered with half blocks (composites correctly in Textual)."""

    def __init__(self, *, size: int = 24) -> None:
        super().__init__("")
        self._art_size = size

    def set_size(self, size: int) -> None:
        self._art_size = size

    def show(self, rendered: Text | None) -> None:
        from kobramusic.artwork.renderer import blank_artwork

        self.update(rendered if rendered is not None else blank_artwork(self._art_size, self._art_size // 2))

    def clear_art(self) -> None:
        self.show(None)
