"""The Textual application.

The app is a *pure consumer* of service state: it subscribes to the event bus,
mirrors what it hears into reactive widget attributes, and translates key
presses into service calls.  It never owns domain state, which is why the same
services can be driven headlessly by the CLI.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from pathlib import Path

from textual import events
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import Screen
from textual.widget import Widget
from textual.widgets import ContentSwitcher, Footer, Input

import kobramusic.compat  # noqa: F401  (must precede any widget import)
from kobramusic import __version__
from kobramusic.config.keymap import Action
from kobramusic.events.bus import Subscription
from kobramusic.events.types import (
    ConfigChanged,
    DownloadCompleted,
    DownloadFailed,
    DownloadProgress,
    DownloadStateChanged,
    LibraryScanFinished,
    LibraryScanProgress,
    LibraryUpdated,
    LyricsLoaded,
    LyricsUnavailable,
    NotificationRequested,
    PlaybackErrorOccurred,
    PlaybackPositionChanged,
    PlaybackStateChanged,
    PlaylistsChanged,
    QueueChanged,
    RepeatModeChanged,
    ShuffleChanged,
    SpeedChanged,
    TrackChanged,
    VolumeChanged,
)
from kobramusic.models.enums import (
    NotificationLevel,
    PlaybackState,
    SearchScope,
    TrackSource,
    VisualizerStyle,
)
from kobramusic.models.search import SearchResult, SearchResultKind
from kobramusic.models.track import Track
from kobramusic.services import Services
from kobramusic.ui.screens import (
    ChoiceScreen,
    Command,
    ConfirmScreen,
    HelpScreen,
    MetadataScreen,
    PaletteScreen,
    PromptScreen,
    SplashScreen,
)
from kobramusic.ui.views import (
    VIEW_IDS,
    DownloadsView,
    HomeView,
    LibraryView,
    PlaylistsView,
    QueueView,
    SearchView,
    SettingsView,
    StatsView,
)
from kobramusic.ui.widgets.panels import (
    ArtworkWidget,
    LyricsPanel,
    QueuePanel,
    Sidebar,
    TrackInfoPanel,
    VisualizerWidget,
)
from kobramusic.ui.widgets.player import PlayerBar, SeekBar, StatusBar
from kobramusic.ui.widgets.tables import ResultTable, TrackTable
from kobramusic.utils.logging import get_logger
from kobramusic.utils.text import format_duration_long

_log = get_logger("ui.app")

# Player bar (4) + status bar (1) + footer (1), so the right dock is always
# exactly ``app_height - 6`` rows tall.
_DOCK_OVERHEAD = 6

# Minimum time the cobra splash is shown for at startup (seconds).
_SPLASH_HOLD = 4.0

#: Keymap actions that belong to the focused list/table rather than the app,
#: mapped to the Textual widget action that implements them.
_NAV_ACTIONS: dict[Action, str] = {
    Action.CURSOR_UP: "cursor_up",
    Action.CURSOR_DOWN: "cursor_down",
    Action.CURSOR_TOP: "scroll_top",
    Action.CURSOR_BOTTOM: "scroll_bottom",
    Action.PAGE_UP: "page_up",
    Action.PAGE_DOWN: "page_down",
    Action.ACTIVATE: "select_cursor",
}


_SEVERITY = {
    NotificationLevel.INFO: "information",
    NotificationLevel.SUCCESS: "information",
    NotificationLevel.WARNING: "warning",
    NotificationLevel.ERROR: "error",
}


class KobramusicApp(App[None]):
    """Root Textual application."""

    CSS_PATH = "styles.tcss"
    ENABLE_COMMAND_PALETTE = False
    TITLE = "Kobramusic"
    SUB_TITLE = "A terminal based RAM-efficient music player"

    BINDINGS = [
        ("q", "noop", "Quit"),
        ("space", "noop", "Play/Pause"),
        ("slash", "noop", "Search"),
        ("question_mark", "noop", "Help"),
    ]

    def __init__(self, services: Services) -> None:
        self.services = services
        self._current_view = "home"
        self._artwork_token = 0
        self._current_artwork: bytes | None = None
        self._ui_ready = False
        self._subscriptions: list[Subscription] = []
        super().__init__()

    # ------------------------------------------------------------- theming --
    def get_css_variables(self) -> dict[str, str]:
        variables = super().get_css_variables()
        services = getattr(self, "services", None)
        if services is not None:
            variables.update(services.themes.current.css_variables())
        return variables

    # -------------------------------------------------------------- layout --
    def compose(self) -> ComposeResult:
        config = self.services.config
        with Vertical():
            yield Sidebar(unicode_icons=config.ui.unicode_icons)
            with Horizontal(id="body"):
                with ContentSwitcher(id="content", initial="view-home"):
                    yield HomeView(self.services)
                    yield LibraryView(self.services)
                    yield PlaylistsView(self.services)
                    yield QueueView(self.services)
                    yield SearchView(self.services)
                    yield DownloadsView(self.services)
                    yield StatsView(self.services)
                    yield SettingsView(self.services)
                with Vertical(id="right-dock"):
                    yield ArtworkWidget(size=config.ui.artwork_size)
                    yield TrackInfoPanel()
                    yield VisualizerWidget(
                        config.visualizer, unicode_icons=config.ui.unicode_icons
                    )
                    yield QueuePanel()
                    yield LyricsPanel(centered=config.lyrics.center_active_line)
            yield PlayerBar(
                unicode_icons=config.ui.unicode_icons,
                bar_style=config.ui.progress_bar_style,
            )
            yield StatusBar()
            yield Footer()

    async def on_mount(self) -> None:
        config = self.services.config
        self._apply_panel_visibility()
        self._subscribe()
        self._sync_player_bar()

        self.set_interval(config.ui.tick_interval, self._on_tick)
        if config.ui.show_visualizer:
            self.set_interval(1.0 / max(5, config.visualizer.fps), self._on_visualizer_tick)

        startup = config.general.startup_screen.value
        splash = SplashScreen()
        await self.push_screen(splash)
        await asyncio.sleep(_SPLASH_HOLD)
        await self.pop_screen()
        self._spawn(
            lambda: self.show_view(startup if startup in VIEW_IDS else "home"),
            group="startup",
            title="Startup",
        )

        self._ui_ready = True
        self._sync_player_bar()
        current = self.services.player.current_track
        if current is not None:
            self.track_info.set_track(current)
            if config.ui.show_artwork:
                self._spawn(lambda: self._load_artwork(current), exclusive=True, group="artwork")
        self._refresh_queue_panel()
        self.status_bar.set_right(
            f"backend: {self.services.player.backend_name}"
            + (" (silent)" if self.services.player.degraded else "")
        )
        if self.services.player.degraded:
            self.notify(
                "libmpv was not found — running without audio. "
                "See docs/installation.md for setup instructions.",
                title="Audio backend",
                severity="warning",
                timeout=12,
            )

    # ---------------------------------------------------------- convenience --
    @property
    def base_screen(self) -> Screen:
        return self.screen_stack[0]

    @property
    def player_bar(self) -> PlayerBar:
        return self.base_screen.query_one(PlayerBar)

    @property
    def status_bar(self) -> StatusBar:
        return self.base_screen.query_one(StatusBar)

    @property
    def queue_panel(self) -> QueuePanel:
        return self.base_screen.query_one(QueuePanel)

    @property
    def lyrics_panel(self) -> LyricsPanel:
        return self.base_screen.query_one(LyricsPanel)

    @property
    def visualizer(self) -> VisualizerWidget:
        return self.base_screen.query_one(VisualizerWidget)

    @property
    def artwork(self) -> ArtworkWidget:
        return self.base_screen.query_one(ArtworkWidget)

    @property
    def track_info(self) -> TrackInfoPanel:
        return self.base_screen.query_one(TrackInfoPanel)

    def view(self, key: str):
        view_id = VIEW_IDS[key]
        switcher = self.base_screen.query_one("#content", ContentSwitcher)
        return switcher.get_child_by_id(view_id)

    # ------------------------------------------------------------ event bus --
    def _subscribe(self) -> None:
        bus = self.services.bus
        handlers: list[tuple[type, Callable[..., None]]] = [
            (PlaybackStateChanged, self._on_state_changed),
            (TrackChanged, self._on_track_changed),
            (PlaybackPositionChanged, self._on_position),
            (VolumeChanged, self._on_volume),
            (SpeedChanged, self._on_speed),
            (RepeatModeChanged, self._on_repeat),
            (ShuffleChanged, self._on_shuffle),
            (QueueChanged, self._on_queue_changed),
            (PlaybackErrorOccurred, self._on_playback_error),
            (NotificationRequested, self._on_notification),
            (LibraryScanProgress, self._on_scan_progress),
            (LibraryScanFinished, self._on_scan_finished),
            (LibraryUpdated, self._on_library_updated),
            (PlaylistsChanged, self._on_playlists_changed),
            (LyricsLoaded, self._on_lyrics_loaded),
            (LyricsUnavailable, self._on_lyrics_missing),
            (ConfigChanged, self._on_config_changed),
        ]
        for event_type in (DownloadProgress, DownloadStateChanged, DownloadCompleted,
                           DownloadFailed):
            handlers.append((event_type, self._on_download_event))
        self._subscriptions = [
            bus.subscribe(event_type, handler) for event_type, handler in handlers
        ]

    def detach(self) -> None:
        """Stop listening to the services once the UI is gone.

        The services keep publishing while they shut down (the engine reports
        its final state change, for instance); without this every such event
        hit a torn-down screen stack and logged an ``IndexError``.
        """
        self._ui_ready = False
        for subscription in getattr(self, "_subscriptions", []):
            with contextlib.suppress(Exception):  # best effort
                subscription.unsubscribe()
        self._subscriptions = []

    @property
    def _ui_live(self) -> bool:
        return self._ui_ready and bool(self.screen_stack) and not self._exit

    def _on_state_changed(self, event: PlaybackStateChanged) -> None:
        if not self._ui_live:
            return
        self.player_bar.state = event.state
        self.visualizer.set_playing(event.state is PlaybackState.PLAYING)
        self.track_info.set_loading_hint(
            event.state in {PlaybackState.LOADING, PlaybackState.BUFFERING}
        )

    def _on_track_changed(self, event: TrackChanged) -> None:
        if not self._ui_live:
            return
        track = event.track
        self.player_bar.track = track
        self.player_bar.position = 0.0
        self.player_bar.duration = track.duration or 0.0 if track else 0.0
        self._refresh_queue_panel()
        if track is None:
            self.artwork.clear_art()
            self.track_info.set_track(None)
            self.lyrics_panel.set_lyrics(None)
            self.sub_title = "A terminal based RAM-efficient music player"
            return
        self.sub_title = track.display_name
        self.track_info.set_track(track)
        if self.services.config.lyrics.enabled:
            self.services.lyrics.load_for(track)
        if self.services.config.ui.show_artwork:
            self._spawn(lambda: self._load_artwork(track), exclusive=True, group="artwork")

    def _on_position(self, event: PlaybackPositionChanged) -> None:
        if not self._ui_live:
            return
        self.player_bar.position = event.position
        if event.duration:
            self.player_bar.duration = event.duration
        if self.services.config.ui.show_lyrics_panel:
            self.lyrics_panel.update_position(event.position)

    def _on_volume(self, event: VolumeChanged) -> None:
        if not self._ui_live:
            return
        self.player_bar.volume = event.volume
        self.player_bar.muted = event.muted

    def _on_speed(self, event: SpeedChanged) -> None:
        if not self._ui_live:
            return
        self.player_bar.speed = event.speed

    def _on_repeat(self, event: RepeatModeChanged) -> None:
        if not self._ui_live:
            return
        self.player_bar.repeat = event.mode

    def _on_shuffle(self, event: ShuffleChanged) -> None:
        if not self._ui_live:
            return
        self.player_bar.shuffle = event.enabled

    def _on_queue_changed(self, event: QueueChanged) -> None:
        if not self._ui_live:
            return
        self._refresh_queue_panel()
        try:
            self.view("queue").refresh_queue()
        except Exception:
            pass

    def _on_playback_error(self, event: PlaybackErrorOccurred) -> None:
        if not self.screen_stack or self._exit:
            return
        body = event.message + (f"\n{event.hint}" if event.hint else "")
        self.notify(body, title="Playback", severity="error", timeout=9)

    def _on_notification(self, event: NotificationRequested) -> None:
        if not self.screen_stack or self._exit:
            return
        self.notify(
            event.message,
            title=event.title or "",
            severity=_SEVERITY.get(event.level, "information"),
            timeout=event.effective_timeout,
        )

    def _on_scan_progress(self, event: LibraryScanProgress) -> None:
        if not self._ui_live:
            return
        fraction = event.fraction
        percent = f" {fraction * 100:3.0f}%" if fraction is not None else ""
        self.status_bar.set_left(
            f"Scanning{percent} · {event.processed} files · +{event.added}"
        )

    def _on_scan_finished(self, event: LibraryScanFinished) -> None:
        if not self._ui_live:
            return
        self.status_bar.set_left("Ready")

    def _on_library_updated(self, event: LibraryUpdated) -> None:
        if not self.screen_stack or self._exit:
            return
        # Only views that render library data need a refresh; reloading Home
        # here force-refetched trending from YouTube after every scan.
        if self._current_view not in {"library", "playlists", "statistics"}:
            return
        self._spawn(self._reload_current_view, group="reload")

    def _on_playlists_changed(self, event: PlaylistsChanged) -> None:
        if not self._ui_live:
            return
        if self._current_view == "playlists":
            self._spawn(self._reload_current_view, group="reload")

    def _on_lyrics_loaded(self, event: LyricsLoaded) -> None:
        if self._ui_live:
            self.lyrics_panel.set_lyrics(event.lyrics)

    def _on_lyrics_missing(self, event: LyricsUnavailable) -> None:
        if self._ui_live:
            self.lyrics_panel.set_lyrics(None)

    def _on_download_event(self, event: object) -> None:
        try:
            self.view("downloads").refresh_jobs()
        except Exception:
            pass

    def _on_config_changed(self, event: ConfigChanged) -> None:
        if not self.screen_stack or self._exit:
            return
        if event.section in {"playback", "*"} and event.key in {"auto_radio", None}:
            self.player_bar.radio = self.services.config.playback.auto_radio
        if event.section in {"ui", "*"}:
            if event.key == "theme" or event.section == "*":
                self.services.themes.apply(self.services.config.ui.theme)
                self.refresh_css()
            self._apply_panel_visibility()
        if self._current_view == "settings":
            try:
                self.view("settings").refresh_settings()
            except Exception:
                pass

    # ---------------------------------------------------------------- ticks --
    def _on_tick(self) -> None:
        try:
            queue = self.services.queue
            remaining = format_duration_long(queue.remaining_duration)
            self.status_bar.set_right(
                f"queue {max(queue.index + 1, 0)}/{len(queue)} · {remaining} left"
            )
        except Exception:  # pragma: no cover - status bar may be gone during teardown
            pass

    def _on_visualizer_tick(self) -> None:
        if not self.services.config.ui.show_visualizer:
            return
        if self.services.config.visualizer.style is VisualizerStyle.OFF:
            return
        peak, rms = self.services.player.audio_levels()
        try:
            self.visualizer.tick(peak, rms)
        except Exception:
            pass

    # ------------------------------------------------------------ artwork --
    def _artwork_size(self) -> int:
        """Cap the artwork to the space left in the right dock so the
        visualiser and queue panel stay visible on short terminals."""
        configured = self.services.config.ui.artwork_size
        try:
            dock_height = max(0, self.size.height - _DOCK_OVERHEAD)
            visualizer_height = self.visualizer.size.height or 9
            track_height = self.track_info.size.height or 5
        except Exception:
            return configured
        if dock_height <= 0:
            return configured
        available = max(0, dock_height - visualizer_height - track_height - 1)
        by_height = available * 2
        return max(8, min(configured, by_height))

    def _render_artwork(self) -> None:
        size = self._artwork_size()
        self.artwork.set_size(size)
        if self._current_artwork is None:
            self.artwork.clear_art()
            return
        self.artwork.show(
            self.services.artwork.render_text(
                self._current_artwork, width=size, height=size // 2
            )
        )

    async def _load_artwork(self, track: Track) -> None:
        self._artwork_token += 1
        token = self._artwork_token
        renderer = self.services.artwork
        data = await renderer.load(
            path=track.artwork_path, url=track.thumbnail_url, key=track.uid
        )
        if token != self._artwork_token:
            return
        self._current_artwork = data
        self._render_artwork()

    async def _on_resize(self, event: events.Resize) -> None:
        # ``App._on_resize`` is dispatched separately by the MRO (it reposts
        # the event to the screen); we only need to re-fit the artwork, and the
        # app size is already final here even though child widgets lag.
        if self._ui_ready and self.services.config.ui.show_artwork:
            self._render_artwork()

    def _new_view(self, key: str) -> Widget:
        """Construct a fresh content view for ``key`` (used for self-healing)."""
        services = self.services
        factories: dict[str, Callable[[], Widget]] = {
            "home": lambda: HomeView(services),
            "library": lambda: LibraryView(services),
            "playlists": lambda: PlaylistsView(services),
            "queue": lambda: QueueView(services),
            "search": lambda: SearchView(services),
            "downloads": lambda: DownloadsView(services),
            "statistics": lambda: StatsView(services),
            "settings": lambda: SettingsView(services),
        }
        return factories[key]()

    # ------------------------------------------------------------ navigation --
    async def show_view(self, key: str) -> None:
        if key not in VIEW_IDS:
            return
        self._current_view = key
        switcher = self.base_screen.query_one("#content", ContentSwitcher)
        view_id = VIEW_IDS[key]
        try:
            switcher.get_child_by_id(view_id)
        except Exception:
            _log.warning(
                "View %r (%s) missing from the content switcher; re-mounting it",
                key,
                view_id,
            )
            await switcher.add_content(self._new_view(key), id=view_id, set_current=True)
        else:
            switcher.current = view_id
        self.base_screen.query_one(Sidebar).highlight(key)
        view = self.view(key)
        loader = getattr(view, "load", None)
        if loader is not None:
            await loader()
        if key == "search":
            self.view("search").focus_input()

    async def _reload_current_view(self) -> None:
        try:
            view = self.view(self._current_view)
        except Exception:
            _log.debug("Reload skipped; current view is not mounted")
            return
        loader = getattr(view, "load", None)
        if loader is not None:
            await loader(force=True)

    def _apply_panel_visibility(self) -> None:
        ui = self.services.config.ui
        self.base_screen.query_one("#sidebar").set_class(not ui.show_sidebar, "hidden")
        dock_visible = ui.show_queue_panel or ui.show_lyrics_panel or ui.show_visualizer
        self.base_screen.query_one("#right-dock").set_class(not dock_visible, "hidden")
        self.queue_panel.display = ui.show_queue_panel
        self.lyrics_panel.display = ui.show_lyrics_panel
        self.visualizer.display = ui.show_visualizer
        self.artwork.display = ui.show_artwork

    def _refresh_queue_panel(self) -> None:
        queue = self.services.queue
        self.queue_panel.update_queue(queue.tracks, queue.index)

    def _sync_player_bar(self) -> None:
        snapshot = self.services.player.snapshot()
        bar = self.player_bar
        bar.track = snapshot.track
        bar.state = snapshot.state
        bar.position = snapshot.position
        bar.duration = snapshot.duration or 0.0
        bar.volume = snapshot.volume
        bar.muted = snapshot.muted
        bar.speed = snapshot.speed
        bar.repeat = snapshot.repeat
        bar.shuffle = snapshot.shuffle
        bar.radio = self.services.config.playback.auto_radio

    # ------------------------------------------------------- widget messages --
    def on_sidebar_navigate(self, message: Sidebar.Navigate) -> None:
        self._spawn(lambda: self.show_view(message.view), group="navigation", title="Navigation")

    def _spawn(
        self,
        work: Callable[[], Awaitable[object]],
        *,
        group: str,
        title: str | None = None,
        exclusive: bool = False,
    ) -> None:
        """Run ``work`` as a worker whose failure can never kill the app.

        Textual's default for a failing worker is to exit the whole
        application; a flaky network request must not do that.  Failures are
        logged and, when ``title`` is given, shown as a notification.
        """

        async def guarded() -> None:
            try:
                await work()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                _log.warning("%s task failed: %s", group, exc, exc_info=True)
                if title is not None and self._ui_live:
                    message = getattr(exc, "message", None) or str(exc)
                    self.notify(message, title=title, severity="error", timeout=8)

        self.run_worker(guarded(), group=group, exclusive=exclusive, exit_on_error=False)

    def _start_playback(self, work: Callable[[], Awaitable[object]]) -> None:
        """Run a playback request without blocking the app's message queue.

        Resolving a YouTube stream takes seconds; awaiting it inside a message
        handler froze every key binding (including pause/next) until it
        finished.  The engine's loading token makes the newest request win.
        """
        self._spawn(work, group="playback", title="Playback")

    async def on_queue_panel_track_activated(
        self, message: QueuePanel.TrackActivated
    ) -> None:
        self._start_playback(lambda: self.services.player.play_index(message.index))

    async def on_seek_bar_seeked(self, message: SeekBar.Seeked) -> None:
        self.services.player.seek_fraction(message.fraction)

    async def on_lyrics_panel_seek_requested(
        self, message: LyricsPanel.SeekRequested
    ) -> None:
        self.services.player.seek(message.position)

    async def on_track_table_track_activated(
        self, message: TrackTable.TrackActivated
    ) -> None:
        if self._current_view == "queue":
            self._start_playback(lambda: self.services.player.play_index(message.index))
            return
        allow_radio = self._current_view != "playlists"
        tracks = message.tracks or [message.track]
        self.services.queue.set_tracks(
            tracks,
            start_index=message.index,
            reason="activated",
            allow_radio=allow_radio,
        )
        self._start_playback(lambda: self.services.player.play_track(message.track))

    async def on_result_table_result_activated(
        self, message: ResultTable.ResultActivated
    ) -> None:
        self._start_playback(lambda: self._activate_result(message.result))

    async def on_library_view_album_selected(
        self, message: LibraryView.AlbumSelected
    ) -> None:
        async def play() -> None:
            tracks = await self.services.library.album_tracks(message.album, message.artist)
            await self._play_collection(tracks, f"{message.artist} — {message.album}")

        self._start_playback(play)

    async def on_library_view_artist_selected(
        self, message: LibraryView.ArtistSelected
    ) -> None:
        async def play() -> None:
            tracks = await self.services.library.artist_tracks(message.artist)
            await self._play_collection(tracks, message.artist)

        self._start_playback(play)

    async def _play_collection(
        self, tracks: list[Track], label: str, *, allow_radio: bool = True
    ) -> None:
        if not tracks:
            self.notify("Nothing to play there", severity="warning")
            return
        self.services.queue.set_tracks(
            tracks, start_index=0, reason="collection", allow_radio=allow_radio
        )
        await self.services.player.play_track(tracks[0])
        self.notify(f"Playing {label} ({len(tracks)} tracks)")

    async def _activate_result(self, result: SearchResult) -> None:
        if result.kind is SearchResultKind.PLAYLIST and result.source is TrackSource.LOCAL:
            try:
                playlist = await self.services.playlists.get(int(result.identifier))
            except Exception:
                self.notify("Playlist not found", severity="error")
                return
            tracks = await self.services.playlists.resolve(playlist)
            await self._play_collection(tracks, playlist.name, allow_radio=False)
            return

        if result.kind in {SearchResultKind.PLAYLIST, SearchResultKind.CHANNEL}:
            url = result.url or f"https://www.youtube.com/playlist?list={result.identifier}"
            self.notify("Importing…", title="YouTube")
            tracks = await self.services.importer.fetch_tracks(url)
            await self._play_collection(tracks, result.title)
            return

        if result.kind is SearchResultKind.ALBUM:
            artist, _, album = result.identifier.partition("||")
            tracks = await self.services.library.album_tracks(album, artist)
            await self._play_collection(tracks, result.title)
            return

        if result.kind is SearchResultKind.ARTIST:
            tracks = await self.services.library.artist_tracks(result.identifier)
            await self._play_collection(tracks, result.title)
            return

        track = result.to_track()
        self.services.queue.add_next([track])
        index = self.services.queue.index_of(track.uid)
        if index >= 0:
            await self.services.player.play_index(index)
        else:
            await self.services.player.play_track(track)

    # --------------------------------------------------------------- keys --
    async def on_key(self, event: events.Key) -> None:
        if isinstance(self.focused, Input):
            return
        if self.screen is not self.screen_stack[0]:
            return
        action = self.services.config_manager.keymap.action_for(event.key)
        if action is None:
            return
        # Textual delivers keys to the app even after the focused widget acted
        # on them (Enter on a table row both selected the row *and* fired the
        # global "play" action, which resumed or skipped the old track).
        if (action in _NAV_ACTIONS or action is Action.PLAY) and self._focused_binds(event.key):
            return
        if action in _NAV_ACTIONS:
            widget_action = _NAV_ACTIONS[action]
            focused = self.focused
            if widget_action and focused is not None:
                handler = getattr(focused, f"action_{widget_action}", None)
                if handler is not None:
                    # Alternative keys (vim-style j/k, g g, G...) drive the
                    # focused list the same way its native keys do.
                    event.stop()
                    result = handler()
                    if asyncio.iscoroutine(result):
                        await result
            return
        event.stop()
        self._spawn(lambda: self.dispatch(action), group="dispatch", title="Kobramusic")

    def _focused_binds(self, key: str) -> bool:
        """Whether the focused widget (or an ancestor below the screen) binds ``key``."""
        node = self.focused
        while node is not None and not isinstance(node, Screen):
            bindings = getattr(node, "_bindings", None)
            if bindings is not None and key in getattr(bindings, "key_to_bindings", {}):
                return True
            node = node.parent  # type: ignore[assignment]
        return False

    def action_noop(self) -> None:
        """Placeholder so the footer can advertise bindings we handle in on_key."""

    # ------------------------------------------------------------ dispatch --
    async def dispatch(self, action: Action) -> None:
        player = self.services.player
        queue = self.services.queue
        config = self.services.config

        match action:
            case Action.PLAY_PAUSE:
                await player.toggle_pause()
            case Action.PLAY:
                await player.play()
            case Action.PAUSE:
                player.pause()
            case Action.STOP:
                await player.stop()
            case Action.NEXT_TRACK:
                await player.next()
            case Action.PREVIOUS_TRACK:
                await player.previous()
            case Action.SEEK_FORWARD:
                player.seek_forward()
            case Action.SEEK_BACKWARD:
                player.seek_backward()
            case Action.SEEK_FORWARD_LARGE:
                player.seek_forward(large=True)
            case Action.SEEK_BACKWARD_LARGE:
                player.seek_backward(large=True)
            case Action.SEEK_START:
                player.seek(0.0)
            case Action.VOLUME_UP:
                player.adjust_volume(5)
            case Action.VOLUME_DOWN:
                player.adjust_volume(-5)
            case Action.TOGGLE_MUTE:
                player.toggle_mute()
            case Action.CYCLE_REPEAT:
                self.notify(player.cycle_repeat().label, timeout=2)
            case Action.TOGGLE_SHUFFLE:
                self.notify(
                    "Shuffle on" if player.toggle_shuffle() else "Shuffle off", timeout=2
                )
            case Action.SPEED_UP:
                player.adjust_speed(0.1)
            case Action.SPEED_DOWN:
                player.adjust_speed(-0.1)
            case Action.SPEED_RESET:
                player.reset_speed()
            case Action.STOP_AFTER_CURRENT:
                self.notify(
                    "Will stop after this track"
                    if player.toggle_stop_after_current()
                    else "Continuous playback",
                    timeout=3,
                )
            case Action.TOGGLE_BOOKMARK:
                await self._toggle_bookmark()
            case Action.START_RADIO:
                await self._start_radio()
            case Action.TOGGLE_RADIO:
                await self._toggle_radio()

            case Action.GOTO_HOME:
                await self.show_view("home")
            case Action.GOTO_LIBRARY:
                await self.show_view("library")
            case Action.GOTO_PLAYLISTS:
                await self.show_view("playlists")
            case Action.GOTO_QUEUE:
                await self.show_view("queue")
            case Action.GOTO_DOWNLOADS:
                await self.show_view("downloads")
            case Action.GOTO_STATISTICS:
                await self.show_view("statistics")
            case Action.GOTO_SETTINGS:
                await self.show_view("settings")
            case Action.FOCUS_NEXT_PANEL:
                self.screen.focus_next()
            case Action.FOCUS_PREVIOUS_PANEL:
                self.screen.focus_previous()
            case Action.BACK:
                await self.show_view("home")

            case Action.SEARCH | Action.SEARCH_YOUTUBE:
                await self.show_view("search")
                view = self.view("search")
                if action is Action.SEARCH_YOUTUBE:
                    view.scope = SearchScope.YOUTUBE
                view.focus_input()
            case Action.COMMAND_PALETTE:
                await self._open_palette()

            case Action.ENQUEUE_LAST:
                await self._enqueue(next_up=False)
            case Action.ENQUEUE_NEXT:
                await self._enqueue(next_up=True)
            case Action.REMOVE_SELECTED:
                await self._remove_selected()
            case Action.MOVE_UP:
                self._move_selected(-1)
            case Action.MOVE_DOWN:
                self._move_selected(1)
            case Action.TOGGLE_FAVORITE:
                await self._toggle_favorite()
            case Action.RATE_TRACK:
                await self._rate_track()
            case Action.EDIT_METADATA:
                await self._edit_metadata()
            case Action.DOWNLOAD_SELECTED:
                await self._download_selected()
            case Action.SHOW_INFO:
                await self._show_info()
            case Action.ADD_TO_PLAYLIST:
                await self._add_to_playlist()

            case Action.CLEAR_QUEUE:
                removed = queue.clear()
                self.notify(f"Cleared {removed} tracks", timeout=3)
            case Action.SHUFFLE_QUEUE:
                queue.randomize()
            case Action.UNDO_QUEUE:
                label = queue.undo()
                self.notify(f"Undid '{label}'" if label else "Nothing to undo", timeout=2)
            case Action.REDO_QUEUE:
                label = queue.redo()
                self.notify(f"Redid '{label}'" if label else "Nothing to redo", timeout=2)
            case Action.SAVE_QUEUE:
                await self._save_queue_as_playlist()

            case Action.TOGGLE_SIDEBAR:
                self.services.config_manager.update("ui.show_sidebar", not config.ui.show_sidebar)
            case Action.TOGGLE_QUEUE_PANEL:
                self.services.config_manager.update(
                    "ui.show_queue_panel", not config.ui.show_queue_panel
                )
            case Action.TOGGLE_LYRICS_PANEL:
                self.services.config_manager.update(
                    "ui.show_lyrics_panel", not config.ui.show_lyrics_panel
                )
            case Action.TOGGLE_VISUALIZER:
                self.services.config_manager.update(
                    "ui.show_visualizer", not config.ui.show_visualizer
                )
            case Action.CYCLE_VISUALIZER:
                styles = list(VisualizerStyle)
                index = styles.index(config.visualizer.style)
                new_style = styles[(index + 1) % len(styles)]
                self.services.config_manager.update("visualizer.style", new_style.value)
                self.notify(f"Visualizer: {new_style.label}", timeout=2)
            case Action.TOGGLE_THEME_SELECTOR:
                await self._choose_theme()

            case Action.RESCAN_LIBRARY:
                self.services.library.scan_in_background(full=False)
                self.notify("Library scan started", timeout=3)
            case Action.SORT_MENU:
                await self._choose_sort()
            case Action.REFRESH:
                self.services.config_manager.reload()
                await self._reload_current_view()
                self.notify("Configuration reloaded", timeout=3)
            case Action.HELP:
                await self.push_screen(
                    HelpScreen(self.services.config_manager.keymap, version=__version__)
                )
            case Action.QUIT:
                await self._quit()
            case _:
                _log.debug("Unhandled action %s", action.value)

    # ---------------------------------------------------------- selection --
    def _selected_track(self) -> Track | None:
        try:
            view = self.view(self._current_view)
        except Exception:
            return None
        for table in view.query(TrackTable):
            track = table.selected_track()
            if track is not None:
                return track
        for table in view.query(ResultTable):
            result = table.selected_result()
            if result is not None and not result.kind.is_container:
                return result.to_track()
        return self.services.player.current_track

    async def _enqueue(self, *, next_up: bool) -> None:
        track = self._selected_track()
        if track is None:
            self.notify("Nothing selected", severity="warning", timeout=3)
            return
        if next_up:
            self.services.queue.add_next([track])
        else:
            self.services.queue.add(track)
        self.notify(f"Queued {track.display_title}", timeout=3)

    async def _remove_selected(self) -> None:
        if self._current_view != "queue":
            self.notify("Removal works in the queue view", severity="warning", timeout=3)
            return
        index = self.view("queue").selected_index()
        removed = self.services.queue.remove_at(index)
        if removed is not None:
            self.notify(f"Removed {removed.display_title}", timeout=3)

    def _move_selected(self, delta: int) -> None:
        if self._current_view != "queue":
            return
        index = self.view("queue").selected_index()
        if delta < 0:
            self.services.queue.move_up(index)
        else:
            self.services.queue.move_down(index)

    async def _toggle_favorite(self) -> None:
        track = self._selected_track()
        if track is None:
            return
        favorite = await self.services.library.toggle_favorite(track)
        self.notify(
            f"{'Added to' if favorite else 'Removed from'} favourites: {track.display_title}",
            timeout=3,
        )

    async def _toggle_bookmark(self) -> None:
        track = self.services.player.current_track
        if track is None:
            return
        position = self.services.player.bookmark_position()
        await self.services.library.set_bookmark(track, position)
        self.notify(
            "Bookmark saved" if position else "Bookmark cleared", timeout=3
        )

    async def _start_radio(self) -> None:
        track = self._selected_track()
        if track is None:
            self.notify("Nothing to start a radio from", severity="warning", timeout=3)
            return
        self.notify(f"Building radio from '{track.display_title}'…", title="Radio", timeout=4)
        ok = await self.services.player.start_radio(track)
        if not ok:
            self.notify(
                "Could not start a radio (YouTube disabled or offline?)",
                title="Radio",
                severity="warning",
                timeout=5,
            )

    async def _toggle_radio(self) -> None:
        enabled = not self.services.config.playback.auto_radio
        self.services.config_manager.update("playback.auto_radio", enabled)
        self.player_bar.radio = enabled
        self.notify(
            "Auto-radio on — playback continues with similar tracks"
            if enabled
            else "Auto-radio off",
            timeout=3,
        )

    async def _rate_track(self) -> None:
        track = self._selected_track()
        if track is None:
            return
        options = [(str(value), "★" * value or "No rating") for value in range(0, 6)]
        choice = await self.push_screen_wait(
            ChoiceScreen(options, title=f"Rate {track.display_title}", initial=track.rating)
        )
        if choice is None:
            return
        await self.services.library.set_rating(track, int(choice))

    async def _edit_metadata(self) -> None:
        track = self._selected_track()
        if track is None:
            return
        if not track.is_local:
            self.notify("Only local files can be tagged", severity="warning", timeout=4)
            return
        changes = await self.push_screen_wait(MetadataScreen(track))
        if not changes:
            return
        try:
            await self.services.library.update_metadata(track, changes)
            self.notify("Metadata saved", timeout=3)
        except Exception as exc:
            self.notify(f"Could not save tags: {exc}", severity="error", timeout=8)

    async def _download_selected(self) -> None:
        track = self._selected_track()
        if track is None:
            return
        if track.is_local:
            self.notify("That track is already local", timeout=3)
            return
        job = self.services.downloads.enqueue_track(track)
        self.notify(f"Downloading {job.label}", title="Downloads", timeout=4)
        await self.show_view("downloads")

    async def _show_info(self) -> None:
        track = self._selected_track()
        if track is None:
            return
        lines = [
            f"Title: {track.display_title}",
            f"Artist: {track.display_artist}",
            f"Album: {track.album}",
            f"Year: {track.year_text}   Track: {track.track_number_text}",
            f"Duration: {track.duration_text}",
            f"Source: {track.source.label}",
            f"Audio: {track.metadata.summary()}",
            f"Plays: {track.play_count}   Rating: {'★' * track.rating or '—'}",
            f"Location: {track.path or track.url or '—'}",
        ]
        await self.push_screen_wait(
            ConfirmScreen("\n".join(lines), title="Track information")
        )

    async def _add_to_playlist(self) -> None:
        track = self._selected_track()
        if track is None:
            return
        playlists = [p for p in await self.services.playlists.all() if not p.is_smart]
        options = [("__new__", "＋ New playlist…")] + [
            (str(p.id), f"{p.name} ({p.track_count})") for p in playlists
        ]
        choice = await self.push_screen_wait(
            ChoiceScreen(options, title="Add to playlist")
        )
        if choice is None:
            return
        if choice == "__new__":
            name = await self.push_screen_wait(
                PromptScreen("Playlist name", title="New playlist", initial=track.album)
            )
            if not name:
                return
            await self.services.playlists.create_named(name, [track])
            self.notify(f"Created '{name}'", timeout=3)
            return
        await self.services.playlists.add_tracks(int(choice), [track])
        self.notify("Added to playlist", timeout=3)

    async def _save_queue_as_playlist(self) -> None:
        tracks = list(self.services.queue.tracks)
        if not tracks:
            self.notify("The queue is empty", severity="warning", timeout=3)
            return
        name = await self.push_screen_wait(
            PromptScreen("Playlist name", title="Save queue", initial="Saved queue")
        )
        if not name:
            return
        playlist = await self.services.playlists.create_named(name, tracks)
        self.notify(f"Saved {len(tracks)} tracks to '{playlist.name}'", timeout=4)

    async def _choose_theme(self) -> None:
        themes = self.services.themes.available()
        options = [(theme.slug, theme.name) for theme in themes]
        current = self.services.themes.current.slug
        initial = next((i for i, (slug, _) in enumerate(options) if slug == current), 0)
        choice = await self.push_screen_wait(
            ChoiceScreen(options, title="Choose a theme", initial=initial)
        )
        if choice is None:
            return
        self.services.config_manager.update("ui.theme", choice)

    async def _choose_sort(self) -> None:
        from kobramusic.models.enums import SortField

        options = [(field.value, field.label) for field in SortField]
        choice = await self.push_screen_wait(ChoiceScreen(options, title="Sort library by"))
        if choice is None:
            return
        self.services.config_manager.update("library.default_sort_field", choice)
        await self._reload_current_view()

    # -------------------------------------------------------------- palette --
    def _palette_commands(self) -> list[Command]:
        keymap = self.services.config_manager.keymap
        commands = [
            Command(
                id=f"action:{action.value}",
                label=action.label,
                category=action.category,
                shortcut=keymap.describe(action),
            )
            for action in Action
        ]
        commands += [
            Command("app:scan-full", "Rescan library (full)", "Library"),
            Command("app:start-radio", "Start radio from selection", "Playback"),
            Command("app:toggle-radio", "Toggle auto-radio", "Playback"),
            Command("app:import-playlist", "Import playlist file…", "Playlists"),
            Command("app:import-youtube", "Import YouTube playlist…", "Playlists"),
            Command("app:export-playlist", "Export selected playlist…", "Playlists"),
            Command("app:new-playlist", "New playlist…", "Playlists"),
            Command("app:delete-playlist", "Delete selected playlist…", "Playlists"),
            Command("app:clear-cache", "Clear cache", "Maintenance"),
            Command("app:cancel-downloads", "Cancel all downloads", "Downloads"),
            Command("app:clear-downloads", "Clear finished downloads", "Downloads"),
            Command("app:remove-missing", "Remove missing files from library", "Maintenance"),
            Command("app:open-config", "Show configuration file path", "Maintenance"),
        ]
        for name in self.services.plugins.commands:
            commands.append(Command(f"plugin:{name}", name, "Plugins"))
        return commands

    async def _open_palette(self) -> None:
        selection = await self.push_screen_wait(PaletteScreen(self._palette_commands()))
        if not selection:
            return
        kind, _, payload = selection.partition(":")
        if kind == "action":
            await self.dispatch(Action(payload))
        elif kind == "plugin":
            handler = self.services.plugins.commands.get(payload)
            if handler is not None:
                result = handler()
                if asyncio.iscoroutine(result):
                    await result
        else:
            await self._run_app_command(payload)

    async def _run_app_command(self, command: str) -> None:
        services = self.services
        match command:
            case "scan-full":
                services.library.scan_in_background(full=True)
                self.notify("Full rescan started", timeout=3)
            case "start-radio":
                await self._start_radio()
            case "toggle-radio":
                await self._toggle_radio()
            case "import-playlist":
                raw = await self.push_screen_wait(
                    PromptScreen("Path to an .m3u / .m3u8 / .pls file", title="Import playlist")
                )
                if not raw:
                    return
                playlist = await services.playlists.import_file(Path(raw).expanduser())
                self.notify(
                    f"Imported '{playlist.name}'" if playlist else "Nothing was imported",
                    timeout=4,
                )
            case "import-youtube":
                url = await self.push_screen_wait(
                    PromptScreen("YouTube playlist or channel URL", title="Import from YouTube")
                )
                if not url:
                    return
                await services.importer.import_url(url)
            case "export-playlist":
                playlist = self.view("playlists").selected_playlist()
                if playlist is None or playlist.id is None:
                    self.notify("Select a playlist first", severity="warning", timeout=3)
                    return
                target = await services.playlists.export_file(
                    playlist.id, services.config.downloads.directory
                )
                self.notify(f"Exported to {target}", timeout=6)
            case "new-playlist":
                name = await self.push_screen_wait(
                    PromptScreen("Playlist name", title="New playlist")
                )
                if name:
                    await services.playlists.create_named(name, [])
            case "delete-playlist":
                playlist = self.view("playlists").selected_playlist()
                if playlist is None or playlist.id is None:
                    return
                confirmed = await self.push_screen_wait(
                    ConfirmScreen(
                        f"Delete '{playlist.name}'? This cannot be undone.",
                        title="Delete playlist",
                        danger=True,
                    )
                )
                if confirmed:
                    await services.playlists.delete(playlist.id)
            case "clear-cache":
                removed = await services.cache.clear()
                self.notify(f"Cleared {removed} cache entries", timeout=4)
            case "cancel-downloads":
                self.notify(f"Cancelled {services.downloads.cancel_all()} downloads", timeout=3)
            case "clear-downloads":
                services.downloads.clear_finished()
                self.view("downloads").refresh_jobs()
            case "remove-missing":
                removed = await services.library.remove_missing()
                self.notify(f"Removed {removed} missing files", timeout=4)
            case "open-config":
                self.notify(str(services.paths.config_file), title="Configuration", timeout=10)

    # ------------------------------------------------------------ shutdown --
    async def _quit(self) -> None:
        if self.services.config.general.confirm_quit:
            confirmed = await self.push_screen_wait(
                ConfirmScreen("Quit Kobramusic?", title="Quit")
            )
            if not confirmed:
                return
        self.exit()
