"""Keybinding definitions and lookup.

Actions are identified by a stable string enum so that plugins and the command
palette can reference them without importing UI code.  A single action may be
bound to several keys; a single key may not be bound to several actions within
the same context (later definitions win, and the conflict is reported).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum, unique
from typing import Any


@unique
class Action(StrEnum):
    """Every user-invocable command."""

    # Playback
    PLAY_PAUSE = "play_pause"
    PLAY = "play"
    PAUSE = "pause"
    STOP = "stop"
    NEXT_TRACK = "next_track"
    PREVIOUS_TRACK = "previous_track"
    SEEK_FORWARD = "seek_forward"
    SEEK_BACKWARD = "seek_backward"
    SEEK_FORWARD_LARGE = "seek_forward_large"
    SEEK_BACKWARD_LARGE = "seek_backward_large"
    SEEK_START = "seek_start"
    VOLUME_UP = "volume_up"
    VOLUME_DOWN = "volume_down"
    TOGGLE_MUTE = "toggle_mute"
    CYCLE_REPEAT = "cycle_repeat"
    TOGGLE_SHUFFLE = "toggle_shuffle"
    SPEED_UP = "speed_up"
    SPEED_DOWN = "speed_down"
    SPEED_RESET = "speed_reset"
    TOGGLE_BOOKMARK = "toggle_bookmark"
    STOP_AFTER_CURRENT = "stop_after_current"
    START_RADIO = "start_radio"
    TOGGLE_RADIO = "toggle_radio"

    # Navigation
    FOCUS_NEXT_PANEL = "focus_next_panel"
    FOCUS_PREVIOUS_PANEL = "focus_previous_panel"
    GOTO_HOME = "goto_home"
    GOTO_LIBRARY = "goto_library"
    GOTO_PLAYLISTS = "goto_playlists"
    GOTO_QUEUE = "goto_queue"
    GOTO_DOWNLOADS = "goto_downloads"
    GOTO_STATISTICS = "goto_statistics"
    GOTO_SETTINGS = "goto_settings"
    BACK = "back"
    CURSOR_UP = "cursor_up"
    CURSOR_DOWN = "cursor_down"
    CURSOR_TOP = "cursor_top"
    CURSOR_BOTTOM = "cursor_bottom"
    PAGE_UP = "page_up"
    PAGE_DOWN = "page_down"

    # Actions on the selection
    ACTIVATE = "activate"
    ENQUEUE_LAST = "enqueue_last"
    ENQUEUE_NEXT = "enqueue_next"
    REMOVE_SELECTED = "remove_selected"
    MOVE_UP = "move_up"
    MOVE_DOWN = "move_down"
    TOGGLE_FAVORITE = "toggle_favorite"
    RATE_TRACK = "rate_track"
    EDIT_METADATA = "edit_metadata"
    DOWNLOAD_SELECTED = "download_selected"
    SHOW_INFO = "show_info"
    ADD_TO_PLAYLIST = "add_to_playlist"

    # Queue management
    CLEAR_QUEUE = "clear_queue"
    SHUFFLE_QUEUE = "shuffle_queue"
    UNDO_QUEUE = "undo_queue"
    REDO_QUEUE = "redo_queue"
    SAVE_QUEUE = "save_queue"

    # Search / palette
    SEARCH = "search"
    SEARCH_YOUTUBE = "search_youtube"
    COMMAND_PALETTE = "command_palette"

    # Panels
    TOGGLE_SIDEBAR = "toggle_sidebar"
    TOGGLE_QUEUE_PANEL = "toggle_queue_panel"
    TOGGLE_LYRICS_PANEL = "toggle_lyrics_panel"
    TOGGLE_VISUALIZER = "toggle_visualizer"
    CYCLE_VISUALIZER = "cycle_visualizer"
    TOGGLE_THEME_SELECTOR = "toggle_theme_selector"

    # Library
    RESCAN_LIBRARY = "rescan_library"
    SORT_MENU = "sort_menu"

    # Application
    HELP = "help"
    QUIT = "quit"
    REFRESH = "refresh"

    @property
    def label(self) -> str:
        return self.value.replace("_", " ").capitalize()

    @property
    def category(self) -> str:
        if self in _PLAYBACK_ACTIONS:
            return "Playback"
        if self in _NAVIGATION_ACTIONS:
            return "Navigation"
        if self in _QUEUE_ACTIONS:
            return "Queue"
        if self in _PANEL_ACTIONS:
            return "Panels"
        if self in _SEARCH_ACTIONS:
            return "Search"
        return "General"


_PLAYBACK_ACTIONS = frozenset(
    {
        Action.PLAY_PAUSE, Action.PLAY, Action.PAUSE, Action.STOP,
        Action.NEXT_TRACK, Action.PREVIOUS_TRACK, Action.SEEK_FORWARD,
        Action.SEEK_BACKWARD, Action.SEEK_FORWARD_LARGE, Action.SEEK_BACKWARD_LARGE,
        Action.SEEK_START, Action.VOLUME_UP, Action.VOLUME_DOWN, Action.TOGGLE_MUTE,
        Action.CYCLE_REPEAT, Action.TOGGLE_SHUFFLE, Action.SPEED_UP, Action.SPEED_DOWN,
        Action.SPEED_RESET, Action.TOGGLE_BOOKMARK, Action.STOP_AFTER_CURRENT,
        Action.START_RADIO, Action.TOGGLE_RADIO,
    }
)
_NAVIGATION_ACTIONS = frozenset(
    {
        Action.FOCUS_NEXT_PANEL, Action.FOCUS_PREVIOUS_PANEL, Action.GOTO_HOME,
        Action.GOTO_LIBRARY, Action.GOTO_PLAYLISTS, Action.GOTO_QUEUE,
        Action.GOTO_DOWNLOADS, Action.GOTO_STATISTICS, Action.GOTO_SETTINGS,
        Action.BACK, Action.CURSOR_UP, Action.CURSOR_DOWN, Action.CURSOR_TOP,
        Action.CURSOR_BOTTOM, Action.PAGE_UP, Action.PAGE_DOWN,
    }
)
_QUEUE_ACTIONS = frozenset(
    {
        Action.ENQUEUE_LAST, Action.ENQUEUE_NEXT, Action.REMOVE_SELECTED,
        Action.MOVE_UP, Action.MOVE_DOWN, Action.CLEAR_QUEUE, Action.SHUFFLE_QUEUE,
        Action.UNDO_QUEUE, Action.REDO_QUEUE, Action.SAVE_QUEUE,
    }
)
_PANEL_ACTIONS = frozenset(
    {
        Action.TOGGLE_SIDEBAR, Action.TOGGLE_QUEUE_PANEL, Action.TOGGLE_LYRICS_PANEL,
        Action.TOGGLE_VISUALIZER, Action.CYCLE_VISUALIZER, Action.TOGGLE_THEME_SELECTOR,
    }
)
_SEARCH_ACTIONS = frozenset(
    {Action.SEARCH, Action.SEARCH_YOUTUBE, Action.COMMAND_PALETTE}
)


#: Vim-flavoured defaults.  Keys use Textual's naming scheme.
DEFAULT_BINDINGS: dict[Action, tuple[str, ...]] = {
    Action.PLAY_PAUSE: ("space", "p"),
    # No default key: Enter already activates the highlighted row, and
    # binding it to "play" as well fired both actions on every row selection.
    Action.PLAY: (),
    Action.STOP: ("ctrl+s",),
    Action.NEXT_TRACK: ("n", ">"),
    Action.PREVIOUS_TRACK: ("b", "<"),
    Action.SEEK_FORWARD: ("right", "l"),
    Action.SEEK_BACKWARD: ("left", "h"),
    Action.SEEK_FORWARD_LARGE: ("shift+right", "L"),
    Action.SEEK_BACKWARD_LARGE: ("shift+left", "H"),
    Action.SEEK_START: ("0",),
    Action.VOLUME_UP: ("plus", "equals_sign", "="),
    Action.VOLUME_DOWN: ("minus", "-"),
    Action.TOGGLE_MUTE: ("m",),
    Action.CYCLE_REPEAT: ("r",),
    Action.TOGGLE_SHUFFLE: ("s",),
    Action.SPEED_UP: ("]",),
    Action.SPEED_DOWN: ("[",),
    Action.SPEED_RESET: ("backslash",),
    Action.TOGGLE_BOOKMARK: ("ctrl+b",),
    Action.STOP_AFTER_CURRENT: ("ctrl+e",),
    Action.START_RADIO: ("z",),
    Action.TOGGLE_RADIO: ("Z",),

    Action.FOCUS_NEXT_PANEL: ("tab",),
    Action.FOCUS_PREVIOUS_PANEL: ("shift+tab",),
    Action.GOTO_HOME: ("1", "g h"),
    Action.GOTO_LIBRARY: ("2", "g l"),
    Action.GOTO_PLAYLISTS: ("3", "g p"),
    Action.GOTO_QUEUE: ("4", "g q"),
    Action.GOTO_DOWNLOADS: ("5", "g d"),
    Action.GOTO_STATISTICS: ("6", "g s"),
    Action.GOTO_SETTINGS: ("comma",),
    Action.BACK: ("escape",),
    Action.CURSOR_UP: ("up", "k"),
    Action.CURSOR_DOWN: ("down", "j"),
    Action.CURSOR_TOP: ("home", "g g"),
    Action.CURSOR_BOTTOM: ("end", "G"),
    Action.PAGE_UP: ("pageup", "ctrl+u"),
    Action.PAGE_DOWN: ("pagedown", "ctrl+d"),

    Action.ACTIVATE: ("enter",),
    Action.ENQUEUE_LAST: ("a",),
    Action.ENQUEUE_NEXT: ("A",),
    Action.REMOVE_SELECTED: ("delete", "x"),
    Action.MOVE_UP: ("ctrl+up", "K"),
    Action.MOVE_DOWN: ("ctrl+down", "J"),
    Action.TOGGLE_FAVORITE: ("f",),
    Action.RATE_TRACK: ("*",),
    Action.EDIT_METADATA: ("e",),
    Action.DOWNLOAD_SELECTED: ("d",),
    Action.SHOW_INFO: ("i",),
    Action.ADD_TO_PLAYLIST: ("ctrl+a",),

    Action.CLEAR_QUEUE: ("ctrl+shift+x",),
    Action.SHUFFLE_QUEUE: ("ctrl+r",),
    Action.UNDO_QUEUE: ("u",),
    Action.REDO_QUEUE: ("ctrl+y",),
    Action.SAVE_QUEUE: ("ctrl+w",),

    Action.SEARCH: ("/", "ctrl+f"),
    Action.SEARCH_YOUTUBE: ("ctrl+g",),
    Action.COMMAND_PALETTE: ("ctrl+p", ":"),

    Action.TOGGLE_SIDEBAR: ("f1",),
    Action.TOGGLE_QUEUE_PANEL: ("f2",),
    Action.TOGGLE_LYRICS_PANEL: ("f3",),
    Action.TOGGLE_VISUALIZER: ("f4",),
    Action.CYCLE_VISUALIZER: ("f5",),
    Action.TOGGLE_THEME_SELECTOR: ("f6",),

    Action.RESCAN_LIBRARY: ("f9",),
    Action.SORT_MENU: ("o",),

    Action.HELP: ("question_mark", "?", "f12"),
    Action.QUIT: ("q", "ctrl+q"),
    Action.REFRESH: ("ctrl+shift+r",),
}


@dataclass(slots=True)
class KeyMap:
    """Bidirectional key ⇄ action mapping."""

    bindings: dict[Action, tuple[str, ...]] = field(default_factory=dict)
    conflicts: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.bindings:
            self.bindings = {action: keys for action, keys in DEFAULT_BINDINGS.items()}
        self._detect_conflicts()

    def _detect_conflicts(self) -> None:
        seen: dict[str, Action] = {}
        self.conflicts.clear()
        for action, keys in self.bindings.items():
            for key in keys:
                owner = seen.get(key)
                if owner is not None and owner is not action:
                    self.conflicts.append(
                        f"Key '{key}' is bound to both '{owner.value}' and '{action.value}'"
                    )
                seen[key] = action

    # ------------------------------------------------------------- lookups --
    def keys_for(self, action: Action) -> tuple[str, ...]:
        return self.bindings.get(action, ())

    def primary_key(self, action: Action) -> str:
        keys = self.keys_for(action)
        return keys[0] if keys else ""

    def action_for(self, key: str) -> Action | None:
        for action, keys in self.bindings.items():
            if key in keys:
                return action
        return None

    def describe(self, action: Action) -> str:
        keys = self.keys_for(action)
        return " / ".join(_pretty_key(k) for k in keys) if keys else "—"

    def rebind(self, action: Action, keys: tuple[str, ...]) -> None:
        self.bindings[action] = keys
        self._detect_conflicts()

    def by_category(self) -> dict[str, list[tuple[Action, str]]]:
        """Group bindings for the help screen."""
        grouped: dict[str, list[tuple[Action, str]]] = {}
        for action in sorted(self.bindings, key=lambda a: (a.category, a.value)):
            grouped.setdefault(action.category, []).append((action, self.describe(action)))
        return grouped

    # -------------------------------------------------------- serialisation --
    def to_dict(self) -> dict[str, Any]:
        return {action.value: list(keys) for action, keys in sorted(self.bindings.items())}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> KeyMap:
        bindings = dict(DEFAULT_BINDINGS)
        for raw_action, raw_keys in (data or {}).items():
            try:
                action = Action(str(raw_action))
            except ValueError:
                continue
            if isinstance(raw_keys, str):
                keys: tuple[str, ...] = (raw_keys,)
            elif isinstance(raw_keys, (list, tuple)):
                keys = tuple(str(k) for k in raw_keys if str(k))
            else:
                continue
            if keys:
                bindings[action] = keys
        # Keymaps written by older versions bound Enter to both "play" and
        # "activate"; the extra "play" made Enter on a row resume/skip the old
        # track while the selected one was starting.
        if bindings.get(Action.PLAY) == ("enter",) and "enter" in bindings.get(
            Action.ACTIVATE, ()
        ):
            bindings[Action.PLAY] = ()
        return cls(bindings=bindings)


def default_keymap() -> KeyMap:
    return KeyMap()


_KEY_LABELS = {
    "space": "Space",
    "enter": "Enter",
    "escape": "Esc",
    "tab": "Tab",
    "shift+tab": "Shift+Tab",
    "up": "↑",
    "down": "↓",
    "left": "←",
    "right": "→",
    "pageup": "PgUp",
    "pagedown": "PgDn",
    "home": "Home",
    "end": "End",
    "delete": "Del",
    "plus": "+",
    "minus": "-",
    "equals_sign": "=",
    "question_mark": "?",
    "backslash": "\\",
    "comma": ",",
}


def _pretty_key(key: str) -> str:
    return _KEY_LABELS.get(key, key)
