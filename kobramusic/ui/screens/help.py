"""Keyboard reference."""

from __future__ import annotations

from rich.table import Table
from rich.text import Text
from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Static

from kobramusic.config.keymap import KeyMap
from kobramusic.constants import APP_DISPLAY_NAME, APP_TAGLINE


class HelpScreen(ModalScreen[None]):
    """Shows every binding, grouped by category."""

    BINDINGS = [
        ("escape", "close", "Close"),
        ("q", "close", "Close"),
        ("question_mark", "close", "Close"),
    ]

    def __init__(self, keymap: KeyMap, *, version: str = "1.0.0") -> None:
        super().__init__()
        self._keymap = keymap
        self._version = version

    def compose(self) -> ComposeResult:
        with VerticalScroll(classes="dialog"):
            yield Static(
                Text(f"{APP_DISPLAY_NAME} {self._version} — {APP_TAGLINE}", style="bold"),
                classes="dialog-title",
            )
            for category, bindings in self._keymap.by_category().items():
                table = Table.grid(padding=(0, 3))
                table.add_column(style="bold", justify="right", width=22)
                table.add_column()
                for action, keys in bindings:
                    table.add_row(keys, action.label)
                yield Static(Text(category, style="bold"), classes="section-header")
                yield Static(table)
            yield Static(
                Text(
                    "\nDocs: https://github.com/ahnafmusnad/kobramusic/tree/main/docs"
                    "\nIssues: https://github.com/ahnafmusnad/kobramusic/issues",
                    style="dim",
                )
            )

    def action_close(self) -> None:
        self.dismiss(None)
