"""Fuzzy command palette."""

from __future__ import annotations

from dataclasses import dataclass

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Input, ListItem, ListView, Static

from kobramusic.utils.fuzzy import fuzzy_filter


@dataclass(slots=True, frozen=True)
class Command:
    """One entry in the palette."""

    id: str
    label: str
    category: str = "General"
    shortcut: str = ""

    @property
    def haystack(self) -> str:
        return f"{self.category} {self.label}"


class PaletteScreen(ModalScreen[str | None]):
    """Type to filter, Enter to run.  Returns the selected command id."""

    BINDINGS = [
        ("escape", "close", "Close"),
        ("down", "cursor_down", "Down"),
        ("up", "cursor_up", "Up"),
    ]

    def __init__(self, commands: list[Command]) -> None:
        super().__init__()
        self._commands = commands
        self._visible: list[Command] = list(commands)

    def compose(self) -> ComposeResult:
        with Vertical(classes="palette"):
            yield Input(placeholder="Type a command…", id="palette-input")
            yield ListView(id="palette-list")
            yield Static("", id="palette-hint", classes="subtle")

    def on_mount(self) -> None:
        self._populate(self._commands)
        self.query_one("#palette-input", Input).focus()

    def _populate(self, commands: list[Command]) -> None:
        self._visible = commands
        view = self.query_one("#palette-list", ListView)
        view.clear()
        for command in commands:
            line = Text()
            line.append(f"{command.category:<12}", style="dim")
            line.append(command.label)
            if command.shortcut:
                line.append(f"   {command.shortcut}", style="dim")
            view.append(ListItem(Static(line)))
        if commands:
            view.index = 0
        self.query_one("#palette-hint", Static).update(
            Text(f"{len(commands)} of {len(self._commands)} commands", style="dim")
        )

    def on_input_changed(self, event: Input.Changed) -> None:
        query = event.value.strip()
        if not query:
            self._populate(self._commands)
            return
        matches = fuzzy_filter(
            query, self._commands, key=lambda c: c.label, secondary_key=lambda c: c.haystack
        )
        self._populate([command for command, _match in matches])

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self._accept()

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        self._accept()

    def _accept(self) -> None:
        index = self.query_one("#palette-list", ListView).index
        if index is not None and 0 <= index < len(self._visible):
            self.dismiss(self._visible[index].id)
        else:
            self.dismiss(None)

    def action_cursor_down(self) -> None:
        self.query_one("#palette-list", ListView).action_cursor_down()

    def action_cursor_up(self) -> None:
        self.query_one("#palette-list", ListView).action_cursor_up()

    def action_close(self) -> None:
        self.dismiss(None)
