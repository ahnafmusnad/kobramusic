"""Composition root.

Every service is constructed exactly once, here, and handed its dependencies
explicitly.  Nothing in the application reaches for a global — which is what
makes the whole stack instantiable inside a test with three lines of code.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

from kobramusic.artwork.renderer import ArtworkRenderer
from kobramusic.cache.manager import CacheManager
from kobramusic.config.manager import ConfigManager
from kobramusic.config.schema import Config
from kobramusic.database.connection import Database
from kobramusic.database.repositories import (
    CacheRepository,
    DownloadRepository,
    HistoryRepository,
    PlaylistRepository,
    QueueRepository,
    SearchHistoryRepository,
    StatsRepository,
    TrackRepository,
)
from kobramusic.downloads.manager import DownloadManager
from kobramusic.events.bus import EventBus
from kobramusic.events.types import NotificationRequested
from kobramusic.library.service import LibraryService
from kobramusic.lyrics.service import LyricsService
from kobramusic.models.enums import NotificationLevel
from kobramusic.player.engine import PlaybackEngine
from kobramusic.playlist.service import PlaylistService
from kobramusic.plugins.api import PluginContext
from kobramusic.plugins.loader import PluginManager
from kobramusic.queue.manager import QueueManager
from kobramusic.radio.service import RadioService
from kobramusic.search.service import SearchService
from kobramusic.themes.palettes import ThemeManager
from kobramusic.utils.async_utils import executor_pool
from kobramusic.utils.logging import get_logger
from kobramusic.utils.paths import AppPaths, default_paths
from kobramusic.utils.scripts import set_enabled as set_script_transliteration
from kobramusic.youtube.client import YouTubeClient
from kobramusic.youtube.importer import YouTubeImporter
from kobramusic.youtube.resolver import StreamResolver

_log = get_logger("services")


@dataclass(slots=True)
class Services:
    """Container holding every long-lived service."""

    paths: AppPaths
    bus: EventBus
    config_manager: ConfigManager
    database: Database
    tracks: TrackRepository
    playlists_repo: PlaylistRepository
    queue_repo: QueueRepository
    history: HistoryRepository
    search_history: SearchHistoryRepository
    stats: StatsRepository
    downloads_repo: DownloadRepository
    cache: CacheManager
    themes: ThemeManager
    youtube: YouTubeClient
    resolver: StreamResolver
    library: LibraryService
    playlists: PlaylistService
    importer: YouTubeImporter
    search: SearchService
    lyrics: LyricsService
    artwork: ArtworkRenderer
    queue: QueueManager
    player: PlaybackEngine
    downloads: DownloadManager
    radio: RadioService
    plugins: PluginManager

    @property
    def config(self) -> Config:
        return self.config_manager.config

    # ------------------------------------------------------------- factory --
    @classmethod
    async def create(
        cls,
        *,
        paths: AppPaths | None = None,
        backend: str | None = None,
        in_memory_db: bool = False,
    ) -> Services:
        resolved = paths or default_paths()
        resolved.ensure()

        bus = EventBus(name="app")
        bus.bind_loop(asyncio.get_running_loop())

        config_manager = ConfigManager(resolved, event_bus=bus)
        config = await config_manager.load_async()

        database = Database(resolved.database_file, in_memory=in_memory_db)
        await database.migrate_async()

        tracks = TrackRepository(database)
        playlists_repo = PlaylistRepository(database, tracks)
        queue_repo = QueueRepository(database)
        history = HistoryRepository(database)
        search_history = SearchHistoryRepository(database)
        stats = StatsRepository(database)
        downloads_repo = DownloadRepository(database)
        cache_repo = CacheRepository(database)

        cache = CacheManager(
            cache_repo,
            config.cache,
            thumbnail_dir=resolved.thumbnail_cache_dir,
            artwork_dir=resolved.artwork_cache_dir,
        )
        if config.cache.purge_on_startup:
            await cache.clear()

        themes = ThemeManager(resolved.themes_dir)
        themes.apply(config.ui.theme)

        youtube = YouTubeClient(config.youtube, config.network, cache)
        resolver = StreamResolver(youtube, cache)

        library = LibraryService(
            tracks=tracks,
            history=history,
            config=config,
            event_bus=bus,
            artwork_dir=resolved.artwork_cache_dir,
        )
        playlists = PlaylistService(playlists_repo, tracks, bus)
        importer = YouTubeImporter(youtube, playlists, bus)
        search = SearchService(
            library=library,
            youtube=youtube,
            playlists=playlists,
            history=search_history,
            config=config,
            event_bus=bus,
            play_history=history,
            database=database,
        )
        lyrics = LyricsService(
            config=config,
            cache=cache,
            event_bus=bus,
            lyrics_dir=resolved.lyrics_cache_dir,
        )
        artwork = ArtworkRenderer(
            cache,
            protocol=config.ui.artwork_protocol,
            verify_ssl=config.network.verify_ssl,
        )

        queue = QueueManager(
            bus, repeat=config.playback.repeat, shuffle=config.playback.shuffle
        )
        radio = RadioService(youtube=youtube, config=config)
        player = PlaybackEngine(
            event_bus=bus,
            queue=queue,
            config=config,
            stream_resolver=resolver.resolve,
            play_recorder=library.record_play,
            radio_expander=radio.expand,
            stream_invalidator=resolver.invalidate,
            backend_override=backend,
        )
        player.bind_loop(asyncio.get_running_loop())

        downloads = DownloadManager(
            config=config,
            event_bus=bus,
            repository=downloads_repo,
            on_complete=library.import_track,
        )

        plugin_context = PluginContext(
            event_bus=bus,
            config=config,
            player=player,
            queue=queue,
            data_dir=resolved.data_dir,
            notify=lambda message, level="info": bus.publish(
                NotificationRequested(
                    message=message, level=NotificationLevel(level)
                )
            ),
        )
        plugins = PluginManager(plugin_context, resolved.plugins_dir)
        if config.plugins.enabled:
            await plugins.load_all(disabled=config.plugins.disabled)

        services = cls(
            paths=resolved,
            bus=bus,
            config_manager=config_manager,
            database=database,
            tracks=tracks,
            playlists_repo=playlists_repo,
            queue_repo=queue_repo,
            history=history,
            search_history=search_history,
            stats=stats,
            downloads_repo=downloads_repo,
            cache=cache,
            themes=themes,
            youtube=youtube,
            resolver=resolver,
            library=library,
            playlists=playlists,
            importer=importer,
            search=search,
            lyrics=lyrics,
            artwork=artwork,
            queue=queue,
            player=player,
            downloads=downloads,
            radio=radio,
            plugins=plugins,
        )
        await services._first_run_setup()
        return services

    # ------------------------------------------------------------ lifecycle --
    async def _first_run_setup(self) -> None:
        set_script_transliteration(self.config.ui.transliterate_script)

    async def restore_session(self) -> None:
        """Reload the previous queue and, optionally, resume playback."""
        if not self.config.general.resume_session:
            return
        tracks, index, position, order = await self.queue_repo.load()
        if not tracks:
            return
        self.queue.set_tracks(tracks, start_index=max(0, index), reason="restored")
        if order:
            self.queue.load_dict(
                {
                    "tracks": [t.to_dict() for t in tracks],
                    "index": index,
                    "order": order,
                    "repeat": self.config.playback.repeat.value,
                    "shuffle": self.config.playback.shuffle,
                }
            )
        _log.info("Restored a queue of %d tracks", len(tracks))

        if self.config.playback.autoplay_on_start:
            track = self.queue.current
            if track is not None:
                start = position if self.config.playback.resume_position else 0.0
                await self.player.play_track(track, start_at=start)

    async def persist_session(self) -> None:
        await self.queue_repo.save(
            self.queue.tracks,
            self.queue.index,
            position=self.player.position,
        )
        self.config_manager.save()

    def start_background_jobs(self) -> None:
        if self.config.library.scan_on_startup:
            self.library.scan_in_background()
        self.library.start_watcher()

    async def shutdown(self) -> None:
        """Tear everything down in dependency order."""
        _log.info("Shutting down services")
        try:
            await self.persist_session()
        except Exception:  # pragma: no cover
            _log.exception("Could not persist the session")

        for closer in (
            self.plugins.unload_all,
            self.downloads.shutdown,
            self.lyrics.shutdown,
            self.library.shutdown,
            self.player.shutdown,
        ):
            try:
                await closer()
            except Exception:  # pragma: no cover
                _log.exception("Error during shutdown of %s", closer.__qualname__)

        try:
            await self.cache.maintain()
        except Exception:  # pragma: no cover
            _log.debug("Cache maintenance skipped")

        await self.bus.close()
        self.database.close()
        executor_pool().shutdown(wait=False)
        _log.info("Shutdown complete")

    def statistics(self) -> dict[str, Any]:
        return {
            "database": self.database.statistics(),
            "backend": self.player.backend_name,
            "degraded": self.player.degraded,
            "queue": len(self.queue),
        }
