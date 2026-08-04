"""Settings browser and editor."""

from __future__ import annotations

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.widgets import DataTable, Static

from kobramusic.config.schema import config_as_flat_dict
from kobramusic.services import Services
from kobramusic.utils.text import ellipsize


class SettingsView(Vertical):
    """A flat ``section.key = value`` table; Enter edits the highlighted row."""

    def __init__(self, services: Services) -> None:
        super().__init__(id="view-settings")
        self.services = services
        self._keys: list[str] = []

    def compose(self) -> ComposeResult:
        yield Static(Text("Settings", style="bold"), classes="view-title")
        yield Static("", id="settings-hint", classes="subtle")
        yield DataTable(id="settings-table", cursor_type="row", zebra_stripes=True)

    def on_mount(self) -> None:
        self.query_one("#settings-table", DataTable).add_columns("Setting", "Value", "Type")
        self.query_one("#settings-hint", Static).update(
            Text(
                f"Enter edits the selected value · file: {self.services.paths.config_file}",
                style="dim",
            )
        )

    async def load(self, *, force: bool = False) -> None:
        self.refresh_settings()

    def refresh_settings(self) -> None:
        try:
            table = self.query_one("#settings-table", DataTable)
        except Exception:  # pragma: no cover
            return
        flat = config_as_flat_dict(self.services.config)
        self._keys = list(flat)
        table.clear()
        for index, key in enumerate(self._keys):
            value = flat[key]
            rendered = ", ".join(str(v) for v in value) if isinstance(value, list) else str(value)
            table.add_row(
                Text(key),
                Text(ellipsize(rendered, 48), style="dim"),
                Text(type(value).__name__, style="dim"),
                key=str(index),
            )

    def selected_key(self) -> str | None:
        table = self.query_one("#settings-table", DataTable)
        row = table.cursor_row
        if 0 <= row < len(self._keys):
            return self._keys[row]
        return None

    def selected_value(self) -> object:
        key = self.selected_key()
        if key is None:
            return None
        return self.services.config.get(key)
