"""Track and search-result tables."""

from __future__ import annotations

from rich.text import Text
from textual.widget import Widget
from textual.widgets import DataTable

from kobramusic.constants import ASCII_ICONS, ICONS
from kobramusic.models.search import SearchResult
from kobramusic.models.track import Track
from kobramusic.utils.scripts import display as display_text
from kobramusic.utils.text import ellipsize, format_count


class TrackTable(DataTable):
    """A sortable table of :class:`Track` rows."""

    class TrackActivated(Widget.Message):
        def __init__(self, track: Track, index: int, tracks: list[Track]) -> None:
            self.track = track
            self.index = index
            self.tracks = list(tracks)
            super().__init__()

    def __init__(self, *, unicode_icons: bool = True, show_album: bool = True, show_path: bool = False, **kw: object):
        super().__init__(cursor_type="row", zebra_stripes=True, **kw)
        self._icons = ICONS if unicode_icons else ASCII_ICONS
        self._tracks: list[Track] = []
        self._show_album = show_album
        self._show_path = show_path
        self._columns_ready = False

    def on_mount(self) -> None:
        if self._columns_ready:
            return
        columns = ["", "#", "Title", "Artist"]
        if self._show_album:
            columns.append("Album")
        if self._show_path:
            columns.append("Path")
        columns += ["Time", "★"]
        self.add_columns(*columns)
        self._columns_ready = True

    @property
    def tracks(self) -> list[Track]:
        return list(self._tracks)

    def selected_track(self) -> Track | None:
        row = self.cursor_row
        if 0 <= row < len(self._tracks):
            return self._tracks[row]
        return None

    def set_tracks(self, tracks: list[Track], *, highlight_uid: str | None = None) -> None:
        self._tracks = list(tracks)
        self.clear()
        available = max(30, self.size.width or 100)
        title_width = max(16, int(available * 0.34))
        artist_width = max(12, int(available * 0.22))
        album_width = max(12, int(available * 0.22))

        for index, track in enumerate(tracks):
            playing = highlight_uid is not None and track.uid == highlight_uid
            marker = self._icons["play"] if playing else (
                self._icons["heart"] if track.favorite else " "
            )
            style = "bold" if playing else ("dim" if not track.exists else "")
            row = [
                Text(marker, style="bold" if playing else "dim"),
                Text(str(track.track_number or index + 1), style="dim"),
                Text(ellipsize(display_text(track.display_title), title_width), style=style),
                Text(ellipsize(display_text(track.display_artist), artist_width), style="dim"),
            ]
            if self._show_album:
                row.append(Text(ellipsize(display_text(track.album), album_width), style="dim"))
            if self._show_path:
                row.append(Text(track.path_text, style="dim"))
            row += [
                Text(track.duration_text, style="dim"),
                Text("★" * track.rating if track.rating else "", style="dim"),
            ]
            self.add_row(*row, key=str(index))

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        try:
            index = int(str(event.row_key.value))
        except (TypeError, ValueError):
            return
        if 0 <= index < len(self._tracks):
            self.post_message(
                self.TrackActivated(self._tracks[index], index, self._tracks)
            )


class ResultTable(DataTable):
    """Unified search results (local tracks, videos, albums, playlists…)."""

    class ResultActivated(Widget.Message):
        def __init__(self, result: SearchResult, index: int) -> None:
            self.result = result
            self.index = index
            super().__init__()

    def __init__(self, *, unicode_icons: bool = True, **kw: object) -> None:
        super().__init__(cursor_type="row", zebra_stripes=True, **kw)
        self._icons = ICONS if unicode_icons else ASCII_ICONS
        self._results: list[SearchResult] = []
        self._columns_ready = False

    def on_mount(self) -> None:
        if not self._columns_ready:
            self.add_columns("", "Title", "By", "Time", "Info")
            self._columns_ready = True

    @property
    def results(self) -> list[SearchResult]:
        return list(self._results)

    def selected_result(self) -> SearchResult | None:
        row = self.cursor_row
        if 0 <= row < len(self._results):
            return self._results[row]
        return None

    def set_results(self, results: list[SearchResult]) -> None:
        self._results = list(results)
        self.clear()
        available = max(30, self.size.width or 100)
        title_width = max(20, int(available * 0.42))
        by_width = max(12, int(available * 0.22))

        for index, result in enumerate(results):
            badges = " ".join(result.badges)
            info_parts = [p for p in (result.views_text, result.date_text, badges) if p]
            self.add_row(
                Text(result.kind.icon, style="bold"),
                Text(ellipsize(display_text(result.title), title_width)),
                Text(ellipsize(display_text(result.uploader or result.subtitle), by_width), style="dim"),
                Text(result.duration_text, style="dim"),
                Text(" · ".join(info_parts)[:40], style="dim"),
                key=str(index),
            )

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        try:
            index = int(str(event.row_key.value))
        except (TypeError, ValueError):
            return
        if 0 <= index < len(self._results):
            self.post_message(self.ResultActivated(self._results[index], index))


def format_views(value: int | None) -> str:
    return format_count(value)
