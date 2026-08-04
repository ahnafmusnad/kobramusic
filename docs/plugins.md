# Plugin development

Plugins are plain Python files or packages in `~/.config/kobramusic/plugins/`.
They are discovered at startup, receive a sandboxed `PluginContext`, and can
contribute commands, lyrics providers and search results.

Current API version: **1.0** (`kobramusic.plugins.api.API_VERSION`). A plugin
whose major version differs is refused with a clear message rather than
crashing the app.

## Minimal example

`~/.config/kobramusic/plugins/hello.py`

```python
from kobramusic.plugins.api import Plugin, PluginInfo


class HelloPlugin(Plugin):
    info = PluginInfo(
        name="Hello",
        version="1.0.0",
        author="you",
        description="Announces the current track",
    )

    async def on_load(self) -> None:
        self.context.register_command(
            "hello", self.say_hello, help="Greet the current track"
        )

    async def say_hello(self) -> None:
        track = self.context.player.current_track
        message = f"Now playing: {track.display_name}" if track else "Nothing playing"
        self.context.notify(message, "info")

    async def on_track_changed(self, track) -> None:
        if track is not None:
            self.context.notify(f"♪ {track.display_title}", "info")
```

Restart Kobramusic and run **Hello** from the command palette (`Ctrl+P`).

## The context

`PluginContext` is deliberately small — it exposes capabilities, not internals,
so refactors inside Kobramusic do not break the ecosystem.

| Member | Description |
| --- | --- |
| `event_bus` | Subscribe to any event in `kobramusic.events.types` |
| `config` | The live `Config` tree (read freely; write sparingly) |
| `player` | `PlaybackEngine` — transport control and current state |
| `queue` | `QueueManager` |
| `data_dir` | A writable directory for your plugin's own state |
| `notify(message, level)` | Show a toast (`info`/`success`/`warning`/`error`) |
| `register_command(name, handler, help=...)` | Add a palette entry |
| `register_lyrics_provider(provider)` | Contribute lyrics |
| `register_search_provider(provider)` | Contribute search results |

## Hooks

All hooks are optional and may be sync or async:

```python
async def on_load(self) -> None: ...
async def on_unload(self) -> None: ...
async def on_track_changed(self, track: Track | None) -> None: ...
async def on_playback_state(self, state: str) -> None: ...
async def on_search(self, query: str) -> list[SearchResult]: ...
async def on_lyrics_request(self, track: Track) -> Lyrics | None: ...
```

A raising hook is logged and skipped; it never takes down playback.

## A lyrics provider

```python
from kobramusic.lyrics.providers import LyricsProvider
from kobramusic.models.lyrics import Lyrics
from kobramusic.plugins.api import Plugin, PluginInfo


class MyProvider(LyricsProvider):
    name = "myprovider"
    requires_network = True

    async def fetch(self, track) -> Lyrics | None:
        text = await my_api_lookup(track.display_artist, track.display_title)
        return Lyrics.parse(text, source=self.name) if text else None


class LyricsPlugin(Plugin):
    info = PluginInfo(name="My Lyrics", version="1.0.0")

    async def on_load(self) -> None:
        self.context.register_lyrics_provider(MyProvider())

    async def on_lyrics_request(self, track):
        return await MyProvider().fetch(track)
```

Add `"myprovider"` to `lyrics.providers` in your config to control its priority.

## Reacting to events

```python
from kobramusic.events.types import PlaybackFinished


class ScrobblePlugin(Plugin):
    info = PluginInfo(name="Scrobbler", version="1.0.0")

    async def on_load(self) -> None:
        self._sub = self.context.event_bus.subscribe(
            PlaybackFinished, self._on_finished, weak=False
        )

    async def _on_finished(self, event: PlaybackFinished) -> None:
        if event.track and event.played_seconds > 30:
            await submit_scrobble(event.track, event.played_seconds)

    async def on_unload(self) -> None:
        self._sub.unsubscribe()
```

Use `weak=False` for bound methods you keep a `Subscription` handle for, and
always unsubscribe in `on_unload`.

## Package layout

For anything larger than one file:

```
~/.config/kobramusic/plugins/myplugin/
├── __init__.py      # defines the Plugin subclass (or a setup(context) function)
├── provider.py
└── data/
```

## Function style

If you do not need lifecycle hooks, a module-level `setup()` is enough:

```python
def setup(context) -> None:
    context.register_command("shuffle-all", lambda: context.queue.randomize())
```

## Guidelines

- **Never block the loop.** Wrap synchronous work in
  `kobramusic.utils.async_utils.run_blocking`.
- **Fail loudly in logs, quietly in the UI.** Use
  `kobramusic.utils.logging.get_logger("plugin.myplugin")`.
- **Keep state in `context.data_dir`,** not next to your source file.
- **Declare `api_version`** in your `PluginInfo` so future breaking changes are
  detected instead of guessed.

Disable a plugin without deleting it:

```toml
[plugins]
disabled = ["hello"]
```

Questions and plugin showcases are welcome at
<https://github.com/ahnafmusnad/kobramusic/issues>.
