"""High-level local-library API used by the UI and the CLI."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from kobramusic.config.schema import Config
from kobramusic.database.repositories import HistoryRepository, TrackRepository
from kobramusic.events.bus import EventBus
from kobramusic.events.types import (
    FavoriteToggled,
    LibraryUpdated,
    NotificationRequested,
    RatingChanged,
    TrackMetadataUpdated,
)
from kobramusic.library.metadata import MetadataWriter
from kobramusic.library.scanner import LibraryScanner, ScanResult
from kobramusic.models.enums import NotificationLevel, SortDirection, SortField, TrackSource
from kobramusic.models.track import Album, Artist, Track
from kobramusic.utils.async_utils import TaskRegistry, run_blocking
from kobramusic.utils.logging import get_logger

_log = get_logger("library.service")


class LibraryService:
    """Owns scanning, querying and mutation of the local music library."""

    def __init__(
        self,
        *,
        tracks: TrackRepository,
        history: HistoryRepository,
        config: Config,
        event_bus: EventBus,
        artwork_dir: Path,
    ) -> None:
        self._tracks = tracks
        self._history = history
        self._config = config
        self._bus = event_bus
        self._writer = MetadataWriter()
        self._scanner = LibraryScanner(
            tracks, config.library, event_bus, artwork_dir=artwork_dir
        )
        self._tasks = TaskRegistry("library")
        self._scanning = False

    # ------------------------------------------------------------- scanning --
    @property
    def scanning(self) -> bool:
        return self._scanning

    async def scan(self, roots: list[Path] | None = None, *, full: bool = False) -> ScanResult:
        if self._scanning:
            return ScanResult(cancelled=True)
        self._scanning = True
        try:
            return await self._scanner.scan(roots, full=full)
        finally:
            self._scanning = False

    def scan_in_background(self, *, full: bool = False) -> None:
        self._tasks.spawn(self._background_scan(full), name="scan")

    async def _background_scan(self, full: bool) -> None:
        result = await self.scan(full=full)
        if result.changed:
            self._bus.publish(
                NotificationRequested(
                    message=result.summary(),
                    level=NotificationLevel.SUCCESS,
                    title="Library",
                )
            )

    def cancel_scan(self) -> None:
        self._scanner.cancel()

    def start_watcher(self) -> None:
        """Poll library roots periodically for changes."""
        if not self._config.library.watch_folders:
            return
        self._tasks.spawn(self._watch_loop(), name="watch")

    async def _watch_loop(self) -> None:
        interval = max(15.0, self._config.library.watch_interval)
        while True:
            await asyncio.sleep(interval)
            if self._scanning:
                continue
            try:
                await self.scan()
            except Exception:  # pragma: no cover - watchdog must never die
                _log.exception("Background library scan failed")

    async def add_path(self, path: Path) -> bool:
        """Register a new library root and scan it immediately."""
        resolved = Path(path).expanduser().resolve()
        if not resolved.is_dir():
            return False
        if resolved in self._config.library.paths:
            return False
        self._config.library.paths.append(resolved)
        await self.scan([resolved])
        return True

    # -------------------------------------------------------------- queries --
    async def all_tracks(
        self,
        *,
        sort_field: SortField | None = None,
        direction: SortDirection | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[Track]:
        return await self._tracks.all(
            sort_field=sort_field or self._config.library.default_sort_field,
            direction=direction or self._config.library.default_sort_direction,
            limit=limit,
            offset=offset,
        )

    async def albums(self, *, artist: str | None = None) -> list[Album]:
        return await self._tracks.albums(artist=artist)

    async def artists(self) -> list[Artist]:
        return await self._tracks.artists()

    async def genres(self) -> list[tuple[str, int]]:
        return await self._tracks.genres()

    async def album_tracks(self, album: str, artist: str) -> list[Track]:
        return await self._tracks.tracks_for_album(album, artist)

    async def artist_tracks(self, artist: str) -> list[Track]:
        return await self._tracks.tracks_for_artist(artist)

    async def search(self, query: str, *, limit: int = 200) -> list[Track]:
        return await self._tracks.search(query, limit=limit)

    async def recently_added(self, limit: int = 20) -> list[Track]:
        return await self._tracks.recently_added(limit)

    async def recently_played(self, limit: int = 20) -> list[Track]:
        return await self._history.recent(limit)

    async def most_played(self, limit: int = 20) -> list[Track]:
        return await self._tracks.most_played(limit)

    async def favorites(self) -> list[Track]:
        return await self._tracks.favorites()

    async def random(self, limit: int = 50) -> list[Track]:
        return await self._tracks.random(limit)

    async def suggested(self, limit: int = 20) -> list[Track]:
        return await self._tracks.suggested(limit)

    async def statistics(self) -> dict[str, Any]:
        return {
            "tracks": await self._tracks.count(),
            "duration": await self._tracks.total_duration(),
        }

    # ------------------------------------------------------------- mutation --
    async def toggle_favorite(self, track: Track) -> bool:
        favorite = not track.favorite
        track.favorite = favorite
        if track.id is not None:
            await self._tracks.set_favorite(track.id, favorite)
        self._bus.publish(FavoriteToggled(track=track, favorite=favorite))
        return favorite

    async def set_rating(self, track: Track, rating: int) -> None:
        clamped = max(0, min(5, rating))
        track.rating = clamped
        if track.id is not None:
            await self._tracks.set_rating(track.id, clamped)
        self._bus.publish(RatingChanged(track=track, rating=clamped))

    async def set_bookmark(self, track: Track, position: float | None) -> None:
        track.bookmark = position
        if track.id is not None:
            await self._tracks.set_bookmark(track.id, position)

    async def update_metadata(
        self, track: Track, fields: dict[str, Any], *, write_to_file: bool = True
    ) -> bool:
        """Persist edited tags to the database and (optionally) the file."""
        if write_to_file and track.is_local and track.path is not None:
            await run_blocking(self._writer.write, track.path, fields, pool="metadata")
        for key, value in fields.items():
            if hasattr(track, key):
                setattr(track, key, value)
        if track.id is not None:
            await self._tracks.update_fields(track.id, fields)
        self._bus.publish(TrackMetadataUpdated(track=track, fields=tuple(fields)))
        self._bus.publish(LibraryUpdated(reason="metadata"))
        return True

    async def record_play(self, track: Track, seconds: float, completed: bool) -> None:
        """Play recorder handed to the playback engine."""
        await self._history.record(track, seconds=seconds, completed=completed)
        if track.id is not None:
            await self._tracks.register_play(track.id)

    async def import_track(self, track: Track) -> int:
        """Insert a downloaded or remote track into the library."""
        track_id = await self._tracks.upsert(track)
        self._bus.publish(LibraryUpdated(reason="import", affected_ids=(track_id,)))
        return track_id

    async def remove_missing(self) -> int:
        index = await self._tracks.path_index()
        missing = [Path(p) for p in index if not Path(p).is_file()]
        if not missing:
            return 0
        removed = await self._tracks.delete_by_paths(missing)
        self._bus.publish(LibraryUpdated(reason="cleanup"))
        return removed

    async def shutdown(self) -> None:
        self.cancel_scan()
        await self._tasks.shutdown()
