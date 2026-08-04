"""Public plugin API.

A plugin is a Python module in ``~/.config/kobramusic/plugins/`` that defines a
subclass of :class:`Plugin` (or a module-level ``setup(context)`` function).
Plugins receive a :class:`PluginContext` giving them controlled access to the
event bus, configuration, playback and the command registry — never to private
service internals, so that internal refactors do not break the ecosystem.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from kobramusic.events.bus import EventBus
from kobramusic.models.lyrics import Lyrics
from kobramusic.models.search import SearchResult
from kobramusic.models.track import Track

if TYPE_CHECKING:  # pragma: no cover
    from kobramusic.config.schema import Config
    from kobramusic.player.engine import PlaybackEngine
    from kobramusic.queue.manager import QueueManager

#: Bumped whenever the plugin contract changes incompatibly.
API_VERSION = "1.0"

CommandHandler = Callable[..., Awaitable[Any] | Any]


@dataclass(slots=True)
class PluginInfo:
    """Metadata every plugin must declare."""

    name: str
    version: str = "0.1.0"
    author: str = "unknown"
    description: str = ""
    api_version: str = API_VERSION
    homepage: str | None = None


@dataclass(slots=True)
class PluginContext:
    """The sandboxed surface a plugin is allowed to touch."""

    event_bus: EventBus
    config: "Config"
    player: "PlaybackEngine"
    queue: "QueueManager"
    data_dir: Path
    notify: Callable[[str, str], None]
    _commands: dict[str, CommandHandler] = field(default_factory=dict)
    _lyrics_providers: list[Any] = field(default_factory=list)
    _search_providers: list[Any] = field(default_factory=list)

    def register_command(self, name: str, handler: CommandHandler, *, help: str = "") -> None:
        """Expose a command in the command palette."""
        setattr(handler, "__plugin_help__", help)
        self._commands[name] = handler

    def register_lyrics_provider(self, provider: Any) -> None:
        self._lyrics_providers.append(provider)

    def register_search_provider(self, provider: Any) -> None:
        self._search_providers.append(provider)

    @property
    def commands(self) -> dict[str, CommandHandler]:
        return dict(self._commands)


class Plugin:
    """Base class for plugins.

    Override the hooks you need; all of them are optional and may be either
    synchronous or coroutine functions.
    """

    info: PluginInfo = PluginInfo(name="unnamed")

    def __init__(self, context: PluginContext) -> None:
        self.context = context

    # ------------------------------------------------------------ lifecycle --
    async def on_load(self) -> None:
        """Called once after the plugin is instantiated."""

    async def on_unload(self) -> None:
        """Called during shutdown; release resources here."""

    # ---------------------------------------------------------------- hooks --
    async def on_track_changed(self, track: Track | None) -> None:
        """A new track started playing."""

    async def on_playback_state(self, state: str) -> None:
        """Playback state transitioned."""

    async def on_search(self, query: str) -> list[SearchResult]:
        """Contribute extra search results."""
        return []

    async def on_lyrics_request(self, track: Track) -> Lyrics | None:
        """Provide lyrics for a track."""
        return None

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Plugin {self.info.name} v{self.info.version}>"
