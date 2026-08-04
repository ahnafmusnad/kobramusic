"""TrackTable activation must carry the full track list, not just the row."""

from __future__ import annotations

import pytest
from textual.app import App, ComposeResult
from textual.widgets import Static

from kobramusic.models.enums import TrackSource
from kobramusic.models.track import Track
from kobramusic.ui.widgets.tables import TrackTable


class _CaptureTable(TrackTable):
    def __init__(
        self,
        *,
        unicode_icons: bool = True,
        show_album: bool = True,
        show_path: bool = False,
        **kw: object,
    ) -> None:
        super().__init__(
            unicode_icons=unicode_icons,
            show_album=show_album,
            show_path=show_path,
            **kw,
        )
        self.captured: list[TrackTable.TrackActivated] = []

    def post_message(self, message: object) -> bool:
        if isinstance(message, TrackTable.TrackActivated):
            self.captured.append(message)
        return super().post_message(message)  # type: ignore[arg-type]


class _TableApp(App[None]):
    def compose(self) -> ComposeResult:
        yield Static("host")
        yield _CaptureTable(id="tracks")


def _track(index: int) -> Track:
    return Track(
        title=f"Track {index}",
        artist="Test Artist",
        album="Test Album",
        duration=180.0,
        source=TrackSource.YOUTUBE,
        url=f"https://example.com/{index}",
        thumbnail_url=f"https://example.com/{index}.jpg",
    )


class _RowKey:
    value = "1"


class _FakeRowSelected:
    row_key = _RowKey()


@pytest.mark.asyncio
async def test_activated_message_carries_all_tracks() -> None:
    app = _TableApp()
    async with app.run_test() as pilot:
        table = app.query_one("#tracks", _CaptureTable)
        tracks = [_track(1), _track(2), _track(3)]
        table.set_tracks(tracks)

        table.on_data_table_row_selected(_FakeRowSelected())  # type: ignore[arg-type]
        await pilot.pause()

        assert len(table.captured) == 1
        message = table.captured[0]
        assert message.index == 1
        assert message.track.title == "Track 2"
        assert message.tracks == tracks, "queueing must use the whole table"
