"""Reusable modal dialogs.

All dialogs are awaited with ``await app.push_screen_wait(dialog)`` and return
their result through ``dismiss()``, which keeps call-sites linear and free of
callback plumbing.
"""

from __future__ import annotations

from typing import Any

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, ListItem, ListView, Static

from kobramusic.models.track import Track


class ConfirmScreen(ModalScreen[bool]):
    """Yes/no confirmation."""

    BINDINGS = [("escape", "cancel", "Cancel"), ("y", "confirm", "Yes"), ("n", "cancel", "No")]

    def __init__(self, question: str, *, title: str = "Confirm", danger: bool = False) -> None:
        super().__init__()
        self._question = question
        self._title = title
        self._danger = danger

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Static(Text(self._title, style="bold"), classes="dialog-title")
            yield Static(self._question)
            with Horizontal(classes="dialog-buttons"):
                yield Button("Cancel", id="cancel")
                yield Button(
                    "Confirm",
                    id="confirm",
                    variant="error" if self._danger else "primary",
                )

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "confirm")

    def action_confirm(self) -> None:
        self.dismiss(True)

    def action_cancel(self) -> None:
        self.dismiss(False)


class PromptScreen(ModalScreen[str | None]):
    """Single-line text input."""

    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(
        self,
        prompt: str,
        *,
        title: str = "Input",
        initial: str = "",
        placeholder: str = "",
    ) -> None:
        super().__init__()
        self._prompt = prompt
        self._title = title
        self._initial = initial
        self._placeholder = placeholder

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Static(Text(self._title, style="bold"), classes="dialog-title")
            yield Static(self._prompt, classes="muted")
            yield Input(value=self._initial, placeholder=self._placeholder, id="prompt-input")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Cancel", id="cancel")
                yield Button("OK", id="ok", variant="primary")

    def on_mount(self) -> None:
        self.query_one("#prompt-input", Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.dismiss(event.value)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "ok":
            self.dismiss(self.query_one("#prompt-input", Input).value)
        else:
            self.dismiss(None)

    def action_cancel(self) -> None:
        self.dismiss(None)


class ChoiceScreen(ModalScreen[str | None]):
    """Pick one option from a list; returns the option's key."""

    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(
        self, options: list[tuple[str, str]], *, title: str = "Select", initial: int = 0
    ) -> None:
        super().__init__()
        self._options = options
        self._title = title
        self._initial = initial

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Static(Text(self._title, style="bold"), classes="dialog-title")
            yield ListView(
                *[ListItem(Static(label)) for _key, label in self._options],
                id="choice-list",
            )

    def on_mount(self) -> None:
        view = self.query_one("#choice-list", ListView)
        if self._options:
            view.index = min(self._initial, len(self._options) - 1)
        view.focus()

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        index = self.query_one("#choice-list", ListView).index
        if index is not None and 0 <= index < len(self._options):
            self.dismiss(self._options[index][0])
        else:
            self.dismiss(None)

    def action_cancel(self) -> None:
        self.dismiss(None)


_FIELDS: tuple[tuple[str, str], ...] = (
    ("title", "Title"),
    ("artist", "Artist"),
    ("album", "Album"),
    ("album_artist", "Album artist"),
    ("genre", "Genre"),
    ("year", "Year"),
    ("track_number", "Track number"),
    ("disc_number", "Disc number"),
    ("composer", "Composer"),
    ("comment", "Comment"),
)


class MetadataScreen(ModalScreen[dict[str, Any] | None]):
    """Editor for the common tag fields."""

    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, track: Track) -> None:
        super().__init__()
        self._track = track

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Static(
                Text(f"Edit metadata — {self._track.display_name}", style="bold"),
                classes="dialog-title",
            )
            with VerticalScroll():
                for name, label in _FIELDS:
                    value = getattr(self._track, name, None)
                    yield Label(label, classes="muted")
                    yield Input(value="" if value is None else str(value), id=f"meta-{name}")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Cancel", id="cancel")
                yield Button("Save", id="save", variant="primary")

    def on_mount(self) -> None:
        self.query_one("#meta-title", Input).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id != "save":
            self.dismiss(None)
            return
        self.dismiss(self._collect())

    def _collect(self) -> dict[str, Any]:
        changes: dict[str, Any] = {}
        for name, _label in _FIELDS:
            raw = self.query_one(f"#meta-{name}", Input).value.strip()
            original = getattr(self._track, name, None)
            if name in {"year", "track_number", "disc_number"}:
                parsed: Any = None
                if raw:
                    try:
                        parsed = int(raw)
                    except ValueError:
                        parsed = original
            else:
                parsed = raw or None
            if parsed != original:
                changes[name] = parsed
        return changes

    def action_cancel(self) -> None:
        self.dismiss(None)
