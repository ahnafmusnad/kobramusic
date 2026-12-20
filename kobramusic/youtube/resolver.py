"""Stream URL resolution with expiry-aware caching.

Signed YouTube URLs expire after a few hours.  We cache them with a TTL that
is deliberately shorter than the real expiry so a queued track never fails to
start because its URL went stale while it waited.
"""

from __future__ import annotations

import time
from urllib.parse import parse_qs, urlparse

from kobramusic.cache.manager import NS_STREAM, CacheManager
from kobramusic.constants import STREAM_URL_REFRESH_MARGIN, STREAM_URL_TTL_SECONDS
from kobramusic.errors import ExtractionError, KobramusicError
from kobramusic.models.enums import TrackSource
from kobramusic.models.track import Track
from kobramusic.utils.logging import get_logger
from kobramusic.youtube.client import YouTubeClient, extract_video_id

_log = get_logger("youtube.resolver")


class StreamResolver:
    """Turns a remote :class:`Track` into a URL libmpv can open."""

    def __init__(self, client: YouTubeClient, cache: CacheManager) -> None:
        self._client = client
        self._cache = cache

    async def resolve(self, track: Track) -> str:
        """Return a fresh, playable stream URL for ``track``."""
        if track.is_local:
            return track.playback_uri

        video_id = _video_id(track)
        if not video_id:
            # Not a YouTube item — assume it is already a direct stream.
            if track.url or track.remote_id:
                return str(track.url or track.remote_id)
            raise ExtractionError(f"Cannot resolve a stream for {track.display_name!r}")

        cached = await self._cache.get(NS_STREAM, video_id)
        now = time.time()
        if cached and isinstance(cached, dict):
            expires_at = float(cached.get("expires_at", 0))
            url = cached.get("url")
            if url and expires_at - STREAM_URL_REFRESH_MARGIN > now:
                _log.debug("Stream URL cache hit for %s", video_id)
                return str(url)

        try:
            url, duration, metadata = await self._client.audio_stream(video_id)
        except KobramusicError:
            raise
        except Exception as exc:  # pragma: no cover
            raise ExtractionError(f"Could not resolve stream: {exc}", cause=exc) from exc

        # Opportunistically fill in details the search result lacked.
        if track.duration is None and duration:
            track.duration = float(duration)
        if not track.thumbnail_url:
            track.thumbnail_url = metadata.get("thumbnail")
        if metadata.get("artist") and track.artist in ("Unknown Artist", ""):
            track.artist = str(metadata["artist"])

        expires_at = now + STREAM_URL_TTL_SECONDS
        signed_expiry = _url_expiry(url)
        if signed_expiry is not None:
            # Never trust a cached URL beyond the expiry YouTube signed into it.
            expires_at = min(expires_at, signed_expiry)
        ttl = max(0.0, expires_at - now)
        if ttl > STREAM_URL_REFRESH_MARGIN:
            await self._cache.set(
                NS_STREAM,
                video_id,
                {"url": url, "expires_at": expires_at},
                ttl=ttl,
            )
        return url

    async def invalidate(self, track: Track) -> None:
        video_id = _video_id(track)
        if video_id:
            await self._cache.delete(NS_STREAM, video_id)


def _url_expiry(url: str) -> float | None:
    """The ``expire=`` unix timestamp embedded in a signed googlevideo URL."""
    try:
        values = parse_qs(urlparse(url).query).get("expire")
        return float(values[0]) if values else None
    except (ValueError, TypeError):
        return None


def _video_id(track: Track) -> str | None:
    """The YouTube video id for ``track``, or ``None`` for other streams.

    Direct stream URLs (``TrackSource.STREAM``) carry the URL itself as their
    ``remote_id``; treating that as a video id produced a bogus
    ``watch?v=https://...`` request, so pasted radio/stream URLs never played.
    """
    if track.source is TrackSource.STREAM:
        return extract_video_id(track.url or track.remote_id or "")
    remote = track.remote_id or ""
    if remote.startswith(("http://", "https://")):
        return extract_video_id(remote)
    return remote or extract_video_id(track.url or "")
