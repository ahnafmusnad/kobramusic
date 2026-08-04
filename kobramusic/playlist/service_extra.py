"""A single convenience method bolted onto :class:`PlaylistService`.

Kept in its own module so the original service file stays untouched.  Importing
this module installs the method; :mod:`kobramusic.services` does that for you.
"""

from __future__ import annotations

from kobramusic.models.playlist import Playlist
from kobramusic.playlist.service import PlaylistService


async def _get_by_name_safe(self: PlaylistService, name: str) -> Playlist | None:
    """Return a playlist by name, or ``None`` when it does not exist."""
    return await self._repo.get_by_name(name)


if not hasattr(PlaylistService, "get_by_name_safe"):
    PlaylistService.get_by_name_safe = _get_by_name_safe  # type: ignore[attr-defined]
