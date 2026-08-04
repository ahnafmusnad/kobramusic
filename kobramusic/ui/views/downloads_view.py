"""Download queue view."""

from __future__ import annotations

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.widgets import DataTable, Static

from kobramusic.services import Services
from kobramusic.utils.text import ellipsize, format_bytes, format_eta, format_speed


class DownloadsView(Vertical):
    """Live progress for every queued, running and finished download."""

    def __init__(self, services: Services) -> None:
        super().__init__(id="view-downloads")
        self.services = services

    def compose(self) -> ComposeResult:
        yield Static(Text("Downloads", style="bold"), classes="view-title")
        yield Static("", id="downloads-summary", classes="subtle")
        yield DataTable(id="downloads-table", cursor_type="row", zebra_stripes=True)

    def on_mount(self) -> None:
        self.query_one("#downloads-table", DataTable).add_columns(
            "State", "Title", "Progress", "Size", "Speed", "ETA"
        )

    async def load(self, *, force: bool = False) -> None:
        self.refresh_jobs()

    def selected_job_id(self) -> str | None:
        table = self.query_one("#downloads-table", DataTable)
        jobs = self.services.downloads.jobs
        row = table.cursor_row
        if 0 <= row < len(jobs):
            return jobs[row].id
        return None

    def refresh_jobs(self) -> None:
        try:
            table = self.query_one("#downloads-table", DataTable)
        except Exception:  # pragma: no cover
            return
        jobs = self.services.downloads.jobs
        table.clear()
        for job in jobs:
            fraction = job.fraction
            bar_width = 16
            filled = int(fraction * bar_width)
            bar = "█" * filled + "░" * (bar_width - filled)
            style = {
                "completed": "green",
                "failed": "red",
                "cancelled": "yellow",
            }.get(job.state.value, "")
            table.add_row(
                Text(job.state.label, style=style),
                Text(ellipsize(job.label, 44)),
                Text(f"{bar} {fraction * 100:3.0f}%", style="dim"),
                Text(format_bytes(job.total_bytes), style="dim"),
                Text(format_speed(job.speed), style="dim"),
                Text(format_eta(job.eta), style="dim"),
                key=job.id,
            )
        active = self.services.downloads.active_count
        self.query_one("#downloads-summary", Static).update(
            Text(
                f"{len(jobs)} jobs · {active} active · "
                f"saving to {self.services.config.downloads.directory}",
                style="dim",
            )
        )
