"""Playlist orchestration on top of :class:`PlaylistRepository`."""

from __future__ import annotations

from pathlib import Path
from typing import Sequence

from kobramusic.database.repositories import PlaylistRepository, TrackRepository
from kobramusic.errors import DuplicatePlaylistError, PlaylistNotFoundError
from kobramusic.events.bus import EventBus
from kobramusic.events.types import PlaylistsChanged
from kobramusic.models.playlist import Playlist, PlaylistKind, SmartRuleSet
from kobramusic.models.track import Track
from kobramusic.playlist.m3u import read_playlist_file, write_playlist_file
from kobramusic.utils.async_utils import run_blocking
from kobramusic.utils.logging import get_logger
from kobramusic.utils.text import sanitize_filename

_log = get_logger("playlist.service")


class PlaylistService:
    """Create, mutate, import and export playlists."""

    def __init__(
        self,
        repository: PlaylistRepository,
        tracks: TrackRepository,
        event_bus: EventBus,
    ) -> None:
        self._repo = repository
        self._tracks = tracks
        self._bus = event_bus

    # -------------------------------------------------------------- queries --
    async def all(self) -> list[Playlist]:
        return await self._repo.all()

    async def get(self, playlist_id: int) -> Playlist:
        playlist = await self._repo.get(playlist_id)
        if playlist is None:
            raise PlaylistNotFoundError(f"Playlist {playlist_id} does not exist")
        return playlist

    async def resolve(self, playlist: Playlist) -> list[Track]:
        """Return the effective track list, evaluating smart rules if needed."""
        if playlist.is_smart and playlist.rules is not None:
            library = await self._tracks.all(limit=None)
            return playlist.rules.apply(library)
        if not playlist.tracks and playlist.id is not None:
            playlist.tracks = await self._repo.tracks(playlist.id)
            playlist.refresh_totals()
        return list(playlist.tracks)

    async def unique_name(self, base: str) -> str:
        """Return ``base``, or ``base (2)`` etc. if it is taken."""
        candidate = base.strip() or "Untitled playlist"
        if not await self._repo.exists(candidate):
            return candidate
        for index in range(2, 1000):
            alternative = f"{candidate} ({index})"
            if not await self._repo.exists(alternative):
                return alternative
        raise DuplicatePlaylistError(f"Too many playlists named like {base!r}")

    # ------------------------------------------------------------- mutation --
    async def create(self, playlist: Playlist) -> Playlist:
        if await self._repo.exists(playlist.name):
            playlist.name = await self.unique_name(playlist.name)
        await self._repo.create(playlist)
        self._notify("created", playlist)
        return playlist

    async def create_named(
        self, name: str, tracks: Sequence[Track] | None = None
    ) -> Playlist:
        playlist = Playlist(
            name=await self.unique_name(name),
            kind=PlaylistKind.STATIC,
            tracks=list(tracks or []),
        )
        playlist.refresh_totals()
        return await self.create(playlist)

    async def create_smart(self, name: str, rules: SmartRuleSet) -> Playlist:
        playlist = Playlist(
            name=await self.unique_name(name), kind=PlaylistKind.SMART, rules=rules
        )
        return await self.create(playlist)

    async def rename(self, playlist_id: int, name: str) -> bool:
        if await self._repo.exists(name):
            raise DuplicatePlaylistError(f"A playlist called {name!r} already exists")
        renamed = await self._repo.rename(playlist_id, name)
        if renamed:
            self._bus.publish(
                PlaylistsChanged(reason="renamed", playlist_id=playlist_id, playlist_name=name)
            )
        return renamed

    async def delete(self, playlist_id: int) -> bool:
        deleted = await self._repo.delete(playlist_id)
        if deleted:
            self._bus.publish(PlaylistsChanged(reason="deleted", playlist_id=playlist_id))
        return deleted

    async def duplicate(self, playlist_id: int) -> Playlist | None:
        original = await self._repo.get(playlist_id, with_tracks=False)
        if original is None:
            return None
        new_id = await self._repo.duplicate(playlist_id, await self.unique_name(original.name))
        if new_id is None:
            return None
        self._bus.publish(PlaylistsChanged(reason="duplicated", playlist_id=new_id))
        return await self._repo.get(new_id)

    async def add_tracks(self, playlist_id: int, tracks: Sequence[Track]) -> int:
        if not tracks:
            return 0
        added = await self._repo.add_tracks(playlist_id, tracks)
        self._bus.publish(PlaylistsChanged(reason="tracks_added", playlist_id=playlist_id))
        return added

    async def remove_track(self, playlist_id: int, position: int) -> bool:
        removed = await self._repo.remove_track_at(playlist_id, position)
        if removed:
            self._bus.publish(PlaylistsChanged(reason="tracks_removed", playlist_id=playlist_id))
        return removed

    async def reorder(self, playlist_id: int, tracks: Sequence[Track]) -> None:
        await self._repo.replace_tracks(playlist_id, tracks)
        self._bus.publish(PlaylistsChanged(reason="reordered", playlist_id=playlist_id))

    async def set_favorite(self, playlist_id: int, favorite: bool) -> None:
        await self._repo.set_favorite(playlist_id, favorite)
        self._bus.publish(PlaylistsChanged(reason="favorite", playlist_id=playlist_id))

    async def update_rules(self, playlist_id: int, rules: SmartRuleSet) -> None:
        await self._repo.update_rules(playlist_id, rules)
        self._bus.publish(PlaylistsChanged(reason="rules", playlist_id=playlist_id))

    # ------------------------------------------------------ import / export --
    async def import_file(self, path: Path) -> Playlist | None:
        name, tracks = await run_blocking(read_playlist_file, path)
        if not tracks:
            return None
        playlist = Playlist(
            name=await self.unique_name(name or path.stem),
            kind=PlaylistKind.STATIC,
            description=f"Imported from {path.name}",
            tracks=tracks,
        )
        playlist.refresh_totals()
        await self._repo.create(playlist)
        self._notify("imported", playlist)
        _log.info("Imported %d tracks from %s", len(tracks), path)
        return playlist

    async def export_file(self, playlist_id: int, directory: Path) -> Path:
        playlist = await self.get(playlist_id)
        playlist.tracks = await self.resolve(playlist)
        target = directory / f"{sanitize_filename(playlist.name)}.m3u8"
        return await run_blocking(write_playlist_file, playlist, target)

    # ------------------------------------------------------------ internals --
    def _notify(self, reason: str, playlist: Playlist) -> None:
        self._bus.publish(
            PlaylistsChanged(
                reason=reason, playlist_id=playlist.id, playlist_name=playlist.name
            )
        )
