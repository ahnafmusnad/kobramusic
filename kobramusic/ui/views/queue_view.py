"""Full-screen queue editor."""

from __future__ import annotations

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.widgets import Static

from kobramusic.services import Services
from kobramusic.ui.widgets.tables import TrackTable
from kobramusic.utils.text import format_duration_long


class QueueView(Vertical):
    """Shows the whole queue with reordering and removal."""

    def __init__(self, services: Services) -> None:
        super().__init__(id="view-queue")
        self.services = services

    def compose(self) -> ComposeResult:
        yield Static(Text("Queue", style="bold"), classes="view-title")
        yield Static("", id="queue-summary", classes="subtle")
        yield TrackTable(
            id="queue-tracks",
            unicode_icons=self.services.config.ui.unicode_icons,
        )

    async def load(self, *, force: bool = False) -> None:
        self.refresh_queue()

    def refresh_queue(self) -> None:
        queue = self.services.queue
        tracks = list(queue.tracks)
        current = queue.current
        try:
            table = self.query_one("#queue-tracks", TrackTable)
        except Exception:  # pragma: no cover - not mounted yet
            return
        table.set_tracks(tracks, highlight_uid=current.uid if current else None)
        if 0 <= queue.index < len(tracks):
            try:
                table.move_cursor(row=queue.index)
            except Exception:
                pass

        modes: list[str] = []
        if queue.shuffle:
            modes.append("shuffle")
        if queue.repeat.value != "off":
            modes.append(queue.repeat.label.lower())
        if queue.stop_after_current:
            modes.append("stop after current")

        self.query_one("#queue-summary", Static).update(
            Text(
                f"{len(tracks)} tracks · {format_duration_long(queue.total_duration)} total · "
                f"{format_duration_long(queue.remaining_duration)} remaining"
                + (f" · {', '.join(modes)}" if modes else ""),
                style="dim",
            )
        )

    def selected_index(self) -> int:
        try:
            return self.query_one("#queue-tracks", TrackTable).cursor_row
        except Exception:
            return -1
