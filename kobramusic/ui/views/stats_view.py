"""Listening statistics."""

from __future__ import annotations

from rich.table import Table
from rich.text import Text
from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.widgets import Static

from kobramusic.models.stats import ListeningStats
from kobramusic.services import Services
from kobramusic.utils.text import format_duration_long, format_relative_time, pluralize

_SPARK = " ▁▂▃▄▅▆▇█"


class StatsView(VerticalScroll):
    """Totals, top lists and a 30-day activity sparkline."""

    def __init__(self, services: Services) -> None:
        super().__init__(id="view-statistics")
        self.services = services

    def compose(self) -> ComposeResult:
        yield Static(Text("Statistics", style="bold"), classes="view-title")
        yield Static("", id="stats-overview")
        yield Static("Activity (last 30 days)", classes="section-header")
        yield Static("", id="stats-activity")
        yield Static("Top tracks", classes="section-header")
        yield Static("", id="stats-tracks")
        yield Static("Top artists", classes="section-header")
        yield Static("", id="stats-artists")
        yield Static("Top albums", classes="section-header")
        yield Static("", id="stats-albums")

    async def load(self, *, force: bool = False) -> None:
        stats = await self.services.stats.compute(top=10, activity_days=60)
        self._render_overview(stats)
        self._render_activity(stats)
        self._render_tracks(stats)
        self._render_artists(stats)
        self._render_albums(stats)

    # ------------------------------------------------------------ rendering --
    def _render_overview(self, stats: ListeningStats) -> None:
        table = Table.grid(padding=(0, 3))
        table.add_column(justify="right", style="dim")
        table.add_column()
        table.add_row("Total listening", stats.total_listening_text)
        table.add_row("Plays", pluralize(stats.total_plays, "play"))
        table.add_row("Unique tracks", str(stats.unique_tracks))
        table.add_row("Unique artists", str(stats.unique_artists))
        table.add_row("Unique albums", str(stats.unique_albums))
        table.add_row("Daily average", format_duration_long(stats.daily_average_seconds))
        table.add_row("First play", format_relative_time(stats.first_play_at))
        table.add_row("Last play", format_relative_time(stats.last_play_at))
        for period in (stats.today, stats.week, stats.month, stats.year):
            if period is not None:
                table.add_row(period.label, period.summary)
        self.query_one("#stats-overview", Static).update(table)

    def _render_activity(self, stats: ListeningStats) -> None:
        window = stats.activity_window(30)
        if not window:
            self.query_one("#stats-activity", Static).update(
                Text("No listening history yet.", style="dim")
            )
            return
        peak = max((point.seconds for point in window), default=0.0) or 1.0
        spark = "".join(
            _SPARK[min(len(_SPARK) - 1, int(point.seconds / peak * (len(_SPARK) - 1)))]
            for point in window
        )
        best = stats.peak_day()
        caption = (
            f"  peak {format_duration_long(best.seconds)} on {best.day.isoformat()}"
            if best
            else ""
        )
        self.query_one("#stats-activity", Static).update(
            Text(f"  {spark}\n{caption}", style="bold")
        )

    def _render_tracks(self, stats: ListeningStats) -> None:
        table = Table.grid(padding=(0, 2))
        table.add_column(justify="right", style="dim", width=3)
        table.add_column()
        table.add_column(style="dim", justify="right")
        for index, item in enumerate(stats.top_tracks, start=1):
            table.add_row(str(index), item.label, f"{item.play_count}× · {item.listening_text}")
        self.query_one("#stats-tracks", Static).update(table)

    def _render_artists(self, stats: ListeningStats) -> None:
        table = Table.grid(padding=(0, 2))
        table.add_column(justify="right", style="dim", width=3)
        table.add_column()
        table.add_column(style="dim", justify="right")
        for index, item in enumerate(stats.top_artists, start=1):
            table.add_row(str(index), item.name, f"{item.play_count}× · {item.listening_text}")
        self.query_one("#stats-artists", Static).update(table)

    def _render_albums(self, stats: ListeningStats) -> None:
        table = Table.grid(padding=(0, 2))
        table.add_column(justify="right", style="dim", width=3)
        table.add_column()
        table.add_column(style="dim", justify="right")
        for index, item in enumerate(stats.top_albums, start=1):
            table.add_row(str(index), item.label, f"{item.play_count}× · {item.listening_text}")
        self.query_one("#stats-albums", Static).update(table)
