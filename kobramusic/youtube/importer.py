"""Importing YouTube playlists and channels into Kobramusic playlists."""

from __future__ import annotations

from kobramusic.events.bus import EventBus
from kobramusic.events.types import NotificationRequested
from kobramusic.models.enums import NotificationLevel
from kobramusic.models.playlist import Playlist, PlaylistKind
from kobramusic.models.search import SearchResultKind
from kobramusic.models.track import Track
from kobramusic.playlist.service import PlaylistService
from kobramusic.utils.logging import get_logger
from kobramusic.youtube.client import YouTubeClient

_log = get_logger("youtube.importer")


class YouTubeImporter:
    """Converts remote collections into local playlist records."""

    def __init__(
        self,
        client: YouTubeClient,
        playlists: PlaylistService,
        event_bus: EventBus,
    ) -> None:
        self._client = client
        self._playlists = playlists
        self._bus = event_bus

    async def import_url(self, url: str, *, name: str | None = None) -> Playlist | None:
        """Import a playlist/channel URL, returning the created playlist."""
        try:
            title, entries = await self._client.playlist(url)
        except Exception as exc:
            self._bus.publish(
                NotificationRequested(
                    message=f"Import failed: {exc}",
                    level=NotificationLevel.ERROR,
                    title="YouTube",
                )
            )
            return None

        tracks: list[Track] = []
        for entry in entries:
            if entry.kind.is_container:
                continue
            tracks.append(entry.to_track())

        if not tracks:
            self._bus.publish(
                NotificationRequested(
                    message="Nothing importable was found at that URL",
                    level=NotificationLevel.WARNING,
                )
            )
            return None

        playlist = Playlist(
            name=await self._playlists.unique_name(name or title),
            kind=PlaylistKind.STATIC,
            description=f"Imported from {url}",
            source_url=url,
            tracks=tracks,
        )
        playlist.refresh_totals()
        await self._playlists.create(playlist)
        self._bus.publish(
            NotificationRequested(
                message=f"Imported {len(tracks)} tracks into '{playlist.name}'",
                level=NotificationLevel.SUCCESS,
                title="YouTube",
            )
        )
        _log.info("Imported %d tracks from %s", len(tracks), url)
        return playlist

    async def fetch_tracks(self, url: str, *, limit: int | None = None) -> list[Track]:
        """Return the tracks behind a URL without creating a playlist."""
        _title, entries = await self._client.playlist(url, limit=limit)
        return [
            entry.to_track()
            for entry in entries
            if entry.kind in {SearchResultKind.VIDEO, SearchResultKind.TRACK}
        ]
