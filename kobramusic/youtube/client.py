"""yt-dlp wrapper.

yt-dlp is entirely synchronous and occasionally slow, so every call is pushed
onto the ``network`` thread pool.  Extractor failures are translated into the
Kobramusic error hierarchy so the UI can render a useful hint instead of a
stack trace.
"""

from __future__ import annotations

import functools
import re
import shutil
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from kobramusic.cache.manager import NS_METADATA, NS_SEARCH, NS_TRENDING, CacheManager
from kobramusic.config.schema import NetworkConfig, YouTubeConfig
from kobramusic.constants import MAX_SEARCH_RESULTS
from kobramusic.errors import (
    ExtractionError,
    GeoRestrictedError,
    KobramusicError,
    MediaUnavailableError,
    ProviderError,
    RateLimitedError,
)
from kobramusic.models.enums import SearchScope, TrackSource
from kobramusic.models.search import SearchResult, SearchResultKind
from kobramusic.utils.async_utils import AsyncRateLimiter, run_blocking, with_retry
from kobramusic.utils.logging import get_logger
from kobramusic.utils.text import slugify

_log = get_logger("youtube.client")

_VIDEO_ID_RE: Final = re.compile(r"(?:v=|/shorts/|youtu\.be/|/embed/|/v/)([A-Za-z0-9_-]{11})")
_PLAYLIST_ID_RE: Final = re.compile(r"[?&]list=([A-Za-z0-9_-]+)")
_ARTIST_TITLE_RE: Final = re.compile(r"^(?P<artist>.{2,80}?)\s*[-\u2013]\s*(?P<title>.+)$")
_GROUP_RE: Final = re.compile(r"[(\[]([^)\]()]*)[)\]]")
_LAST_DASH_RE: Final = re.compile(r"^(.*)\s+[-\u2013]\s+([^(\[\]]+)$")
_YT_HOSTS: Final = ("youtube.com", "youtu.be", "music.youtube.com", "m.youtube.com")

#: Words that make a title fragment noise ("(Official Audio)", " - HD", ...).
#: A fragment is stripped only when *every* token is one of these, so meaningful
#: tags like "(Slowed Reverb)", "(With Lyrics)" or "(1982)" survive.
_NOISE_TOKENS: Final[frozenset[str]] = frozenset(
    {
        "official", "audio", "video", "music", "lyric", "lyrics", "visualizer",
        "hd", "4k", "8k", "2k", "1080p", "1440p", "2160p", "60fps", "remastered",
        "album", "version", "ultra", "quad", "quality", "officialhd",
    }
)

# The music Trending tab now redirects to the YouTube home page for anonymous
# visitors, so it is only tried when sign-in cookies are configured.  Everyone
# else falls back to YouTube Music's public chart playlists.
_TRENDING_FEED_URL: Final = (
    "https://www.youtube.com/feed/trending?bp=4gINGgt5dG1hX2NoYXJ0cw%3D%3D"
)
_TRENDING_FALLBACKS: Final = (
    "https://www.youtube.com/playlist?list=PL4fGSI1pDJn5kI81J1fYWK5eZRl1zJ5kM",
    "https://www.youtube.com/playlist?list=PL4fGSI1pDJn6t3TXLGiiJdD-sZbrG3tG0",
)


_ANSI_RE: Final = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

#: Fragments of yt-dlp error messages that mean "the browser cookies could not
#: be loaded" (missing keyring module, browser not installed, locked DB, ...).
#: Such a failure has nothing to do with the video itself, so the request is
#: retried without cookies instead of failing every search and every play.
_COOKIE_ERROR_TOKENS: Final = (
    "secretstorage",
    "keyring",
    "cookies database",
    "cookie database",
    "could not find chrome",
    "could not find firefox",
    "could not copy",
    "failed to decrypt",
    "failed to load cookies",
    "cookiesfrombrowser",
    "unsupported browser",
    "could not find browser",
)

#: JavaScript runtimes yt-dlp can use to solve YouTube's signature challenges.
#: Without one, many formats are missing and playback randomly fails.
_JS_RUNTIMES: Final = ("deno", "node", "bun", "quickjs")
_JS_RUNTIME_EXECUTABLES: Final = {
    "deno": ("deno",),
    "node": ("node", "nodejs"),
    "bun": ("bun",),
    "quickjs": ("qjs", "quickjs"),
}


class CookieLoadError(ExtractionError):
    """yt-dlp could not read cookies from the configured browser."""


def strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text or "")


def is_cookie_error(message: str) -> bool:
    lowered = strip_ansi(message).lower()
    return any(token in lowered for token in _COOKIE_ERROR_TOKENS)


def detect_js_runtimes() -> dict[str, dict[str, str]]:
    """Return a fresh ``js_runtimes`` mapping for yt-dlp (it mutates it)."""
    return {name: {"path": path} for name, path in _find_js_runtimes()}


@functools.cache
def _find_js_runtimes() -> tuple[tuple[str, str], ...]:
    """Locate JavaScript runtimes yt-dlp can use.

    The app is frequently launched from a desktop entry whose ``PATH`` lacks
    per-user install locations, so a few well-known directories (and the
    virtualenv's own ``bin``, where the ``deno`` wheel installs) are probed too.
    """
    home = Path.home()
    extra_dirs = [
        Path(sys.executable).parent,
        home / ".deno" / "bin",
        home / ".bun" / "bin",
        home / ".local" / "bin",
        home / ".volta" / "bin",
        Path("/usr/local/bin"),
        Path("/opt/homebrew/bin"),
    ]
    bundled_deno: str | None = None
    try:  # the ``deno`` wheel (pulled in by ``yt-dlp[deno]``) knows its binary
        from deno import find_deno_bin

        bundled_deno = find_deno_bin()
    except Exception:
        bundled_deno = None

    found: list[tuple[str, str]] = []
    for runtime in _JS_RUNTIMES:
        for executable in _JS_RUNTIME_EXECUTABLES[runtime]:
            path = shutil.which(executable)
            if path is None and runtime == "deno" and bundled_deno:
                path = bundled_deno if Path(bundled_deno).is_file() else None
            if path is None:
                for directory in extra_dirs:
                    candidate = directory / executable
                    if candidate.is_file():
                        path = str(candidate)
                        break
            if path:
                found.append((runtime, path))
                break
    return tuple(found)


class YtDlpLogger:
    """Routes yt-dlp output into our log file.

    Without a logger yt-dlp writes errors straight to stderr even with
    ``quiet`` set, which scribbles over the full-screen terminal UI.
    """

    def debug(self, message: str) -> None:
        if not message.startswith("[debug] "):
            _log.debug("yt-dlp: %s", strip_ansi(message))

    def info(self, message: str) -> None:
        _log.debug("yt-dlp: %s", strip_ansi(message))

    def warning(self, message: str) -> None:
        _log.debug("yt-dlp warning: %s", strip_ansi(message))

    def error(self, message: str) -> None:
        _log.debug("yt-dlp error: %s", strip_ansi(message))


_YT_DLP_STALE_DAYS: Final = 90


def yt_dlp_age_days() -> int | None:
    """Days since the installed yt-dlp release (``None`` if unknown)."""
    try:
        from yt_dlp.version import __version__ as version
    except Exception:
        return None
    try:
        released = datetime.strptime(".".join(version.split(".")[:3]), "%Y.%m.%d")
    except ValueError:
        return None
    return (datetime.now() - released).days


def js_runtime_options() -> dict[str, Any]:
    """yt-dlp options enabling YouTube's JavaScript challenge solver."""
    runtimes = detect_js_runtimes()
    if not runtimes:
        return {}
    return {"js_runtimes": runtimes}


def extract_video_id(url: str) -> str | None:
    match = _VIDEO_ID_RE.search(url or "")
    return match.group(1) if match else None


def extract_playlist_id(url: str) -> str | None:
    match = _PLAYLIST_ID_RE.search(url or "")
    return match.group(1) if match else None


def is_youtube_url(text: str) -> bool:
    lowered = (text or "").strip().lower()
    return lowered.startswith(("http://", "https://")) and any(h in lowered for h in _YT_HOSTS)


def is_url(text: str) -> bool:
    return (text or "").strip().lower().startswith(("http://", "https://"))


class YouTubeClient:
    """Search, metadata extraction and stream resolution."""

    def __init__(
        self,
        config: YouTubeConfig,
        network: NetworkConfig,
        cache: CacheManager,
    ) -> None:
        self._config = config
        self._network = network
        self._cache = cache
        self._limiter = AsyncRateLimiter(rate=4.0, burst=6)
        # Set once browser cookies fail to load, so every later request skips
        # them instead of failing (and logging) over and over again.
        self._browser_cookies_broken = False
        self._cookie_file_broken = False
        self._runtimes_logged = False

    # ------------------------------------------------------------- ydl opts --
    @property
    def cookies_active(self) -> bool:
        """Whether requests are currently sent with sign-in cookies."""
        return bool(
            (self._config.cookies_file and not self._cookie_file_broken)
            or (self._config.use_cookies_from_browser and not self._browser_cookies_broken)
        )

    def _runtime_options(self) -> dict[str, Any]:
        runtimes = detect_js_runtimes()
        if not self._runtimes_logged:
            self._runtimes_logged = True
            age = yt_dlp_age_days()
            if age is not None and age > _YT_DLP_STALE_DAYS:
                _log.warning(
                    "yt-dlp is %d days old; YouTube playback often breaks with old "
                    "releases. Update it (re-run install.sh, or "
                    "'pip install -U \"yt-dlp[default,deno]\"' in the venv).",
                    age,
                )
            if runtimes:
                _log.debug("yt-dlp JavaScript runtimes: %s", ", ".join(runtimes))
            else:
                _log.warning(
                    "No JavaScript runtime (deno/node/bun) found; some YouTube "
                    "videos may fail to play. Install deno to fix this."
                )
        return js_runtime_options()

    def _options(self, **overrides: Any) -> dict[str, Any]:
        options: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "ignoreerrors": False,
            "skip_download": True,
            "socket_timeout": self._network.timeout,
            "retries": self._network.retries,
            "geo_bypass": self._config.geo_bypass,
            "nocheckcertificate": not self._network.verify_ssl,
            "extract_flat": False,
            "cachedir": False,
            "source_address": None,
            "logger": YtDlpLogger(),
        }
        # yt-dlp ships an up-to-date browser User-Agent and YouTube clients
        # rely on it; only override when the user explicitly asked for one.
        if self._network.user_agent:
            options["http_headers"] = {"User-Agent": self._network.user_agent}
        options.update(self._runtime_options())
        proxy = self._config.proxy or self._network.proxy
        if proxy:
            options["proxy"] = proxy
        if self._config.cookies_file and not self._cookie_file_broken:
            cookie_path = Path(self._config.cookies_file).expanduser()
            if cookie_path.is_file():
                options["cookiefile"] = str(cookie_path)
            else:
                self._cookie_file_broken = True
                _log.warning("Cookies file %s does not exist; ignoring it", cookie_path)
        if self._config.use_cookies_from_browser and not self._browser_cookies_broken:
            options["cookiesfrombrowser"] = (self._config.use_cookies_from_browser,)
        options.update(overrides)
        return options

    async def _extract(self, target: str, **overrides: Any) -> dict[str, Any]:
        """Run yt-dlp off-thread, falling back to no cookies if they break.

        A browser whose cookies cannot be read (missing ``secretstorage``
        module, browser not installed, locked profile...) makes yt-dlp abort
        *every* request.  That used to break search, trending and playback all
        at once; now the cookies are dropped for the rest of the session and
        the request is retried anonymously.
        """
        options = self._options(**overrides)
        try:
            return await run_blocking(self._extract_sync, target, options, pool="network")
        except CookieLoadError as exc:
            if not options.get("cookiesfrombrowser") and not options.get("cookiefile"):
                raise
            if options.get("cookiesfrombrowser"):
                self._browser_cookies_broken = True
            else:
                self._cookie_file_broken = True
            _log.warning(
                "Could not load YouTube cookies (%s); continuing without them. "
                "On Linux, Chrome-based browsers need the 'secretstorage' package.",
                exc.message,
            )
            options = self._options(**overrides)
            return await run_blocking(self._extract_sync, target, options, pool="network")

    # --------------------------------------------------------------- search --
    async def search(
        self,
        query: str,
        *,
        limit: int | None = None,
        scope: SearchScope = SearchScope.YOUTUBE,
    ) -> list[SearchResult]:
        """Search YouTube (or YouTube Music) and return flat results."""
        cleaned = (query or "").strip()
        if not cleaned:
            return []
        count = min(limit or self._config.search_results, MAX_SEARCH_RESULTS)
        prefix = "ytsearch"
        suffix = ""
        if scope is SearchScope.YOUTUBE_MUSIC or (
            self._config.prefer_music and scope is SearchScope.ALL
        ):
            suffix = " music"
        cache_key = f"{slugify(cleaned)}:{scope.value}:{count}"

        cached = await self._cache.get(NS_SEARCH, cache_key)
        if cached:
            return [SearchResult.from_dict(item) for item in cached]

        await self._limiter.acquire()
        target = f"{prefix}{count}:{cleaned}{suffix}"

        async def _run() -> dict[str, Any]:
            return await self._extract(target, extract_flat="in_playlist", skip_download=True)

        # Only transient extraction failures are worth retrying; "video
        # unavailable" style errors would fail identically every time.
        payload = await with_retry(
            _run,
            attempts=max(1, min(self._network.retries or 2, 3)),
            retry_on=(ExtractionError, OSError),
        )
        entries = payload.get("entries") or []
        music = scope is SearchScope.YOUTUBE_MUSIC
        results = [r for r in (self._entry_to_result(e, music=music) for e in entries)
                   if r is not None]
        if self._config.skip_live:
            results = [r for r in results if not r.is_live]

        await self._cache.set(NS_SEARCH, cache_key, [r.to_dict() for r in results])
        return results

    async def trending(self, *, limit: int = 25, force: bool = False) -> list[SearchResult]:
        """Popular music videos, used on the home screen.

        Results are cached for a few hours; pass ``force=True`` (used by an
        explicit UI refresh) to bypass the cached copy.
        """
        if not force:
            cached = await self._cache.get(NS_TRENDING, f"music:{limit}")
            if cached:
                return [SearchResult.from_dict(item) for item in cached]

        sources: list[str] = []
        if self.cookies_active:
            sources.append(_TRENDING_FEED_URL)
        sources.extend(_TRENDING_FALLBACKS)

        results: list[SearchResult] = []
        for source in sources:
            try:
                payload = await self._extract(
                    source, extract_flat="in_playlist", playlistend=limit
                )
            except (ProviderError, OSError) as exc:
                _log.debug("Trending source %s unavailable: %s", source, exc)
                continue
            entries = (payload.get("entries") or [])[:limit]
            converted = [
                r for r in (self._entry_to_result(e) for e in entries) if r is not None
            ]
            if converted:
                results = converted
                break

        if not results:
            return []
        await self._cache.set(NS_TRENDING, f"music:{limit}", [r.to_dict() for r in results])
        return results

    async def related(self, video_id: str, *, limit: int = 20) -> list[SearchResult]:
        """Recommendations derived from a video's mix playlist."""
        try:
            payload = await self._extract(
                f"https://www.youtube.com/watch?v={video_id}&list=RD{video_id}",
                extract_flat="in_playlist",
                playlistend=limit + 1,
            )
        except (ProviderError, OSError):
            return []
        entries = (payload.get("entries") or [])[1 : limit + 1]
        return [r for r in (self._entry_to_result(e) for e in entries) if r is not None]

    # ------------------------------------------------------------ metadata --
    async def metadata(self, video_id_or_url: str, *, use_cache: bool = True) -> dict[str, Any]:
        """Full metadata for one video."""
        video_id = extract_video_id(video_id_or_url) or video_id_or_url
        if use_cache:
            cached = await self._cache.get(NS_METADATA, video_id)
            if isinstance(cached, dict) and cached:
                return cached
        url = (
            video_id_or_url
            if is_url(video_id_or_url)
            else f"https://www.youtube.com/watch?v={video_id}"
        )
        await self._limiter.acquire()
        payload = await self._extract(url)
        slim = self._slim_metadata(payload)
        await self._cache.set(NS_METADATA, video_id, slim)
        return slim

    async def audio_stream(self, video_id: str) -> tuple[str, float | None, dict[str, Any]]:
        """Return ``(stream_url, duration, metadata)`` for direct playback."""
        selector = self._config.format_selector or self._format_selector()
        url = f"https://www.youtube.com/watch?v={video_id}"
        await self._limiter.acquire()
        try:
            payload = await self._extract(url, format=selector, skip_download=True)
        except ExtractionError as exc:
            # Signed-in requests use YouTube web clients that need a working
            # JavaScript challenge solver; when that fails only storyboards
            # are offered.  Anonymous clients usually still have audio.
            lowered = exc.message.lower()
            if not self.cookies_active or not (
                "format is not available" in lowered or "only images" in lowered
            ):
                raise
            _log.info("No audio formats for %s with cookies; retrying anonymously", video_id)
            payload = await self._extract(
                url, format=selector, skip_download=True, cookiefile=None,
                cookiesfrombrowser=None,
            )
        stream_url = payload.get("url")
        if not stream_url:
            formats = payload.get("formats") or []
            audio_only = [
                f for f in formats
                if f.get("acodec") not in (None, "none") and f.get("vcodec") in (None, "none")
            ]
            audio_only.sort(key=lambda f: f.get("abr") or 0, reverse=True)
            if audio_only:
                stream_url = audio_only[0].get("url")
        if not stream_url:
            raise ExtractionError(
                "No audio stream was offered for this video",
                hint="Try a different quality setting, or download the track instead.",
            )
        return str(stream_url), payload.get("duration"), self._slim_metadata(payload)

    def _format_selector(self) -> str:
        target = self._config.audio_quality.target_abr
        return (
            f"bestaudio[abr<={target}][acodec!=none]/"
            f"bestaudio[acodec!=none]/bestaudio/best"
        )

    # ------------------------------------------------------------ playlists --
    async def playlist(self, url: str, *, limit: int | None = None) -> tuple[str, list[SearchResult]]:
        """Return ``(title, entries)`` for a playlist or channel URL."""
        maximum = limit or self._config.max_playlist_items
        await self._limiter.acquire()
        payload = await self._extract(url, extract_flat="in_playlist", playlistend=maximum)
        title = payload.get("title") or payload.get("uploader") or "Imported playlist"
        entries = payload.get("entries") or []
        results: list[SearchResult] = []
        for entry in entries:
            # Channel URLs nest playlists one level deeper.
            if entry and entry.get("_type") == "playlist":
                results.extend(
                    r for r in (self._entry_to_result(e) for e in entry.get("entries") or [])
                    if r is not None
                )
            else:
                converted = self._entry_to_result(entry)
                if converted is not None:
                    results.append(converted)
        return str(title), results[:maximum]

    # ------------------------------------------------------------ internals --
    @staticmethod
    def _extract_sync(target: str, options: dict[str, Any]) -> dict[str, Any]:
        """Blocking yt-dlp call; runs on a worker thread."""
        import yt_dlp
        from yt_dlp.utils import DownloadError as YTDownloadError
        from yt_dlp.utils import ExtractorError
        from yt_dlp.utils import GeoRestrictedError as YTGeo

        try:
            with yt_dlp.YoutubeDL(options) as ydl:
                info = ydl.extract_info(target, download=False)
                if info is None:
                    raise ExtractionError("yt-dlp returned no information")
                return ydl.sanitize_info(info)  # type: ignore[no-any-return]
        except KobramusicError:
            raise
        except YTGeo as exc:
            raise GeoRestrictedError(_first_line(str(exc)), cause=exc) from exc
        except (YTDownloadError, ExtractorError) as exc:
            message = strip_ansi(str(exc))
            lowered = message.lower()
            if is_cookie_error(message):
                raise CookieLoadError(_first_line(message), cause=exc) from exc
            if "429" in lowered or "too many requests" in lowered:
                raise RateLimitedError("YouTube is rate limiting requests", cause=exc) from exc
            if "not a bot" in lowered:
                raise MediaUnavailableError(
                    "YouTube wants to confirm you're not a bot",
                    hint=(
                        "Set youtube.use_cookies_from_browser to a browser where you are "
                        "logged into YouTube, then try again."
                    ),
                    cause=exc,
                ) from exc
            if "sign in" in lowered or ("age" in lowered and "confirm" in lowered):
                raise MediaUnavailableError(
                    "This video requires sign-in",
                    hint=(
                        "Set youtube.use_cookies_from_browser to a browser where you are "
                        "logged into YouTube."
                    ),
                    cause=exc,
                ) from exc
            if any(
                token in lowered
                for token in ("private video", "removed", "unavailable", "deleted", "terminated")
            ):
                raise MediaUnavailableError(
                    "This video is no longer available",
                    hint="It may have been deleted or made private.",
                    cause=exc,
                ) from exc
            raise ExtractionError(_first_line(message), cause=exc) from exc
        except Exception as exc:  # pragma: no cover - defensive
            if is_cookie_error(str(exc)):
                raise CookieLoadError(_first_line(str(exc)), cause=exc) from exc
            raise ProviderError(f"yt-dlp failed: {_first_line(str(exc))}", cause=exc) from exc

    @staticmethod
    def _slim_metadata(payload: dict[str, Any]) -> dict[str, Any]:
        """Keep only the fields we actually use — full payloads are megabytes."""
        keys = (
            "id", "title", "uploader", "uploader_id", "channel", "channel_id",
            "duration", "view_count", "like_count", "upload_date", "thumbnail",
            "is_live", "webpage_url", "description", "album", "artist", "track",
            "release_year", "categories", "channel_is_verified",
        )
        return {key: payload.get(key) for key in keys if payload.get(key) is not None}

    def _entry_to_result(
        self, entry: dict[str, Any] | None, *, music: bool = False
    ) -> SearchResult | None:
        if not entry or not isinstance(entry, dict):
            return None
        entry_type = entry.get("_type", "video")
        identifier = entry.get("id") or extract_video_id(entry.get("url", "") or "")
        if not identifier:
            return None

        source = TrackSource.YOUTUBE_MUSIC if music else TrackSource.YOUTUBE

        if entry_type in {"playlist", "multi_video"}:
            return SearchResult(
                kind=SearchResultKind.PLAYLIST,
                source=source,
                title=entry.get("title") or "Untitled playlist",
                identifier=identifier,
                uploader=entry.get("uploader") or entry.get("channel"),
                item_count=entry.get("playlist_count") or len(entry.get("entries") or []),
                url=entry.get("url") or f"https://www.youtube.com/playlist?list={identifier}",
                thumbnail_url=_first_thumbnail(entry),
            )
        if entry_type == "channel":
            return SearchResult(
                kind=SearchResultKind.CHANNEL,
                source=source,
                title=entry.get("title") or entry.get("channel") or "Channel",
                identifier=identifier,
                uploader=entry.get("channel"),
                url=entry.get("url") or f"https://www.youtube.com/channel/{identifier}",
                thumbnail_url=_first_thumbnail(entry),
            )

        title = (entry.get("track") or entry.get("title") or "Untitled").strip()
        artist: str | None = entry.get("artist")
        album: str | None = entry.get("album")

        if music:
            if not artist:
                match = _ARTIST_TITLE_RE.match(title)
                if match:
                    artist = match.group("artist").strip()
                    title = match.group("title").strip()
            title = _clean_title(title)
        if not artist:
            artist = entry.get("uploader") or entry.get("channel") or entry.get("artist")

        return SearchResult(
            kind=SearchResultKind.VIDEO,
            source=source,
            title=title,
            identifier=identifier,
            subtitle=album or "",
            uploader=artist,
            duration=_as_float(entry.get("duration")),
            upload_date=_parse_upload_date(entry.get("upload_date") or entry.get("timestamp")),
            view_count=entry.get("view_count"),
            thumbnail_url=_first_thumbnail(entry),
            url=entry.get("url") or f"https://www.youtube.com/watch?v={identifier}",
            is_live=bool(entry.get("is_live")),
            is_verified=bool(entry.get("channel_is_verified")),
            extra={"album": album, "artist": artist},
        )


def _clean_title(title: str) -> str:
    """Strip titling noise from YouTube Music results.

    Removes pure-noise parenthesised/bracketed groups wherever they appear
    ("Song (Official Audio) (Slowed)" to "Song (Slowed)") and trailing
    dash fragments ("Artist - Song - Lyrics" to "Artist - Song").
    """
    text = (title or "").strip()
    if not text:
        return text
    original = text

    text = _GROUP_RE.sub(lambda m: "" if _is_noise(m.group(1)) else m.group(0), text)

    changed = True
    while changed:
        changed = False
        dash = _LAST_DASH_RE.match(text)
        if dash and _is_noise(dash.group(2)):
            text = dash.group(1).rstrip()
            changed = True

    text = re.sub(r"\s{2,}", " ", text).strip()
    return text or original


def _is_noise(fragment: str) -> bool:
    tokens = [t for t in re.split(r"[^a-z0-9]+", (fragment or "").casefold()) if t]
    if not tokens:
        return False
    return all(token in _NOISE_TOKENS for token in tokens)


def _first_thumbnail(entry: dict[str, Any]) -> str | None:
    thumbnail = entry.get("thumbnail")
    if isinstance(thumbnail, str):
        return thumbnail
    thumbnails = entry.get("thumbnails") or []
    if thumbnails and isinstance(thumbnails, list):
        return thumbnails[-1].get("url")
    identifier = entry.get("id")
    return f"https://i.ytimg.com/vi/{identifier}/hqdefault.jpg" if identifier else None


def _parse_upload_date(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value), tz=UTC)
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value)
    if len(text) == 8 and text.isdigit():
        try:
            return datetime.strptime(text, "%Y%m%d").replace(tzinfo=UTC)
        except ValueError:
            return None
    return None


def _as_float(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _first_line(message: str) -> str:
    cleaned = strip_ansi(message).replace("ERROR:", "").strip()
    return cleaned.splitlines()[0][:200] if cleaned else "Extraction failed"
