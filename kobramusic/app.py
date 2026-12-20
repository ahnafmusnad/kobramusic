"""Application controller.

Owns the :class:`~kobramusic.services.Services` container and knows how to run it
either behind the Textual UI or headlessly.  Keeping this separate from
:mod:`kobramusic.cli` means the CLI stays a thin argument parser and the same
lifecycle code serves both modes.
"""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass, field
from pathlib import Path

from kobramusic.constants import AUDIO_EXTENSIONS
from kobramusic.errors import KobramusicError
from kobramusic.models.enums import PlaybackState, SearchScope
from kobramusic.models.track import Track
from kobramusic.playlist.m3u import read_playlist_file
from kobramusic.services import Services
from kobramusic.utils.logging import get_logger
from kobramusic.utils.paths import AppPaths, default_paths, make_paths
from kobramusic.youtube.client import is_url

_log = get_logger("app")


@dataclass(slots=True)
class LaunchOptions:
    """Everything the entry point can influence."""

    debug: bool = False
    headless: bool = False
    backend: str | None = None
    portable_root: Path | None = None
    config_dir: Path | None = None
    autoplay: bool = True
    targets: list[str] = field(default_factory=list)
    playlist: str | None = None
    query: str | None = None
    download: str | None = None
    scan: bool = False

    def resolve_paths(self) -> AppPaths:
        if self.portable_root is not None:
            return make_paths(self.portable_root)
        if self.config_dir is not None:
            root = Path(self.config_dir).expanduser().resolve()
            return AppPaths(
                config_dir=root,
                data_dir=root / "data",
                cache_dir=root / "cache",
                state_dir=root / "state",
            )
        return default_paths()


class KobramusicApplication:
    """Lifecycle wrapper around :class:`Services`."""

    def __init__(self, options: LaunchOptions) -> None:
        self.options = options
        self.services: Services | None = None

    # ------------------------------------------------------------ lifecycle --
    async def start(self) -> Services:
        paths = self.options.resolve_paths()
        self.services = await Services.create(paths=paths, backend=self.options.backend)
        return self.services

    async def stop(self) -> None:
        if self.services is not None:
            await self.services.shutdown()
            self.services = None

    # ---------------------------------------------------------------- modes --
    async def run_tui(self) -> int:
        services = self.services or await self.start()
        from kobramusic.ui.app import KobramusicApp

        await services.restore_session()
        await self._apply_startup_targets(services)
        services.start_background_jobs()

        app = KobramusicApp(services)
        try:
            await app.run_async()
        finally:
            app.detach()
            await self.stop()
        return 0

    async def run_headless(self) -> int:
        services = self.services or await self.start()
        try:
            if self.options.scan:
                result = await services.library.scan(full=True)
                print(result.summary())

            if self.options.download:
                job = services.downloads.enqueue(self.options.download)
                print(f"Downloading {job.url} …")
                while not job.state.is_terminal:
                    await asyncio.sleep(0.5)
                    self._print_progress(job)
                print()
                print(f"{job.state.label}: {job.path or job.error or ''}")
                return 0 if job.state.value == "completed" else 1

            if self.options.query:
                await self._print_search(services, self.options.query)
                return 0

            tracks = await self._collect_tracks(services)
            if not tracks:
                print("Nothing to play.")
                return 1

            services.queue.set_tracks(tracks, start_index=0, reason="cli")
            await services.player.play_track(tracks[0])
            await self._follow_playback(services)
            return 0
        finally:
            await self.stop()

    # ------------------------------------------------------------- helpers --
    async def _apply_startup_targets(self, services: Services) -> None:
        tracks = await self._collect_tracks(services)
        if not tracks:
            return
        services.queue.set_tracks(tracks, start_index=0, reason="cli")
        if self.options.autoplay:
            await services.player.play_track(tracks[0])

    async def _collect_tracks(self, services: Services) -> list[Track]:
        tracks: list[Track] = []

        if self.options.playlist:
            playlist = await services.playlists.get_by_name_safe(self.options.playlist)
            if playlist is not None:
                tracks.extend(await services.playlists.resolve(playlist))
            else:
                print(f"No playlist named {self.options.playlist!r}")

        for target in self.options.targets:
            tracks.extend(await self._resolve_target(services, target))
        return tracks

    async def _resolve_target(self, services: Services, target: str) -> list[Track]:
        if is_url(target):
            try:
                response = await services.search.search(target, scope=SearchScope.YOUTUBE)
            except KobramusicError as exc:
                print(f"Could not resolve {target}: {exc.message}")
                return []
            playable = [r for r in response.results if not r.kind.is_container]
            if playable:
                return [r.to_track() for r in playable]
            if response.results:
                return await services.importer.fetch_tracks(target)
            return []

        path = Path(target).expanduser()
        if path.is_dir():
            found: list[Track] = []
            for child in sorted(path.rglob("*")):
                if child.suffix.lower() in AUDIO_EXTENSIONS:
                    with contextlib.suppress(Exception):
                        found.append(await self._read_local(services, child))
            return found
        if path.is_file():
            if path.suffix.lower() in {".m3u", ".m3u8", ".pls"}:
                _name, tracks = read_playlist_file(path)
                return tracks
            with contextlib.suppress(Exception):
                return [await self._read_local(services, path)]
            return []

        results = await services.library.search(target, limit=50)
        if results:
            return results
        response = await services.search.search(target, scope=SearchScope.YOUTUBE, limit=1)
        return [r.to_track() for r in response.results if not r.kind.is_container]

    @staticmethod
    async def _read_local(services: Services, path: Path) -> Track:
        from kobramusic.library.metadata import MetadataReader
        from kobramusic.utils.async_utils import run_blocking

        existing = await services.tracks.get_by_path(path.resolve())
        if existing is not None:
            return existing
        return await run_blocking(MetadataReader().read, path.resolve(), pool="metadata")

    async def _follow_playback(self, services: Services) -> None:
        player = services.player
        last_line = ""
        try:
            while True:
                await asyncio.sleep(0.5)
                state = player.state
                if state in {PlaybackState.IDLE, PlaybackState.STOPPED} and not player.current_track:
                    break
                track = player.current_track
                if track is None:
                    continue
                from kobramusic.utils.text import format_duration

                line = (
                    f"\r{state.value:<9} {track.display_name[:52]:<52} "
                    f"{format_duration(player.position)} / {format_duration(player.duration)}"
                )
                if line != last_line:
                    print(line, end="", flush=True)
                    last_line = line
        except (KeyboardInterrupt, asyncio.CancelledError):
            pass
        finally:
            print()

    @staticmethod
    def _print_progress(job: object) -> None:
        from kobramusic.utils.text import format_bytes, format_speed

        fraction = getattr(job, "fraction", 0.0)
        bar = "█" * int(fraction * 24) + "░" * (24 - int(fraction * 24))
        print(
            f"\r{bar} {fraction * 100:5.1f}%  "
            f"{format_bytes(getattr(job, 'downloaded_bytes', 0))}  "
            f"{format_speed(getattr(job, 'speed', None))}   ",
            end="",
            flush=True,
        )

    @staticmethod
    async def _print_search(services: Services, query: str) -> None:
        response = await services.search.search(query, scope=SearchScope.ALL, limit=25)
        if response.is_empty:
            print("No results.")
            return
        for index, result in enumerate(response.results, start=1):
            print(
                f"{index:>3}. [{result.kind.value:<8}] {result.title[:60]:<60} "
                f"{result.duration_text:>8}  {result.uploader or ''}"
            )
        if response.errors:
            print("\nWarnings: " + "; ".join(response.errors))
