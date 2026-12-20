"""Concurrent audio downloads with progress reporting.

yt-dlp runs on worker threads; its progress hooks publish through
``EventBus.publish_threadsafe`` so the UI updates without any polling.  Jobs
are cancellable: the hook raises inside the worker as soon as the token flips,
which is the only reliable way to abort yt-dlp mid-transfer.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kobramusic.config.schema import Config
from kobramusic.database.repositories import DownloadRepository, new_download_id
from kobramusic.errors import DownloadCancelled, DownloadError, PostProcessingError
from kobramusic.events.bus import EventBus
from kobramusic.events.types import (
    DownloadCompleted,
    DownloadFailed,
    DownloadProgress,
    DownloadStarted,
    DownloadStateChanged,
    NotificationRequested,
)
from kobramusic.library.metadata import MetadataReader
from kobramusic.models.enums import DownloadFormat, DownloadState, NotificationLevel, TrackSource
from kobramusic.models.track import Track
from kobramusic.utils.async_utils import CancellationToken, TaskRegistry, run_blocking
from kobramusic.utils.logging import get_logger
from kobramusic.utils.paths import unique_path
from kobramusic.utils.text import sanitize_filename
from kobramusic.youtube.client import (
    YtDlpLogger,
    is_cookie_error,
    js_runtime_options,
    strip_ansi,
)

_log = get_logger("downloads.manager")


@dataclass(slots=True)
class DownloadJob:
    """One queued or running download."""

    id: str
    url: str
    title: str
    artist: str | None = None
    fmt: DownloadFormat = DownloadFormat.MP3
    state: DownloadState = DownloadState.QUEUED
    downloaded_bytes: int = 0
    total_bytes: int | None = None
    speed: float | None = None
    eta: float | None = None
    path: Path | None = None
    error: str | None = None
    created_at: float = field(default_factory=time.monotonic)
    token: CancellationToken = field(default_factory=CancellationToken)
    track: Track | None = None

    @property
    def fraction(self) -> float:
        if not self.total_bytes:
            return 0.0
        return max(0.0, min(1.0, self.downloaded_bytes / self.total_bytes))

    @property
    def label(self) -> str:
        return f"{self.artist} — {self.title}" if self.artist else self.title


class DownloadManager:
    """Bounded-concurrency download queue."""

    def __init__(
        self,
        *,
        config: Config,
        event_bus: EventBus,
        repository: DownloadRepository | None = None,
        on_complete: Any = None,
    ) -> None:
        self._config = config
        self._bus = event_bus
        self._repo = repository
        self._on_complete = on_complete  # async callable(Track) -> None
        self._jobs: dict[str, DownloadJob] = {}
        self._tasks = TaskRegistry("downloads")
        self._semaphore = asyncio.Semaphore(max(1, config.downloads.max_concurrent))
        self._reader = MetadataReader()

    # ------------------------------------------------------------- queueing --
    @property
    def jobs(self) -> list[DownloadJob]:
        return sorted(self._jobs.values(), key=lambda j: j.created_at)

    @property
    def active_count(self) -> int:
        return sum(1 for job in self._jobs.values() if job.state.is_active)

    def enqueue_track(self, track: Track, *, fmt: DownloadFormat | None = None) -> DownloadJob:
        return self.enqueue(
            track.playback_uri,
            title=track.display_title,
            artist=track.display_artist,
            fmt=fmt,
            track=track,
        )

    def enqueue(
        self,
        url: str,
        *,
        title: str | None = None,
        artist: str | None = None,
        fmt: DownloadFormat | None = None,
        track: Track | None = None,
    ) -> DownloadJob:
        job = DownloadJob(
            id=new_download_id(),
            url=url,
            title=title or url,
            artist=artist,
            fmt=fmt or self._config.downloads.format,
            track=track,
        )
        self._jobs[job.id] = job
        self._bus.publish(DownloadStarted(download_id=job.id, title=job.label, url=url))
        self._tasks.spawn(self._run(job), name=f"download-{job.id}")
        return job

    def cancel(self, download_id: str) -> bool:
        job = self._jobs.get(download_id)
        if job is None or job.state.is_terminal:
            return False
        job.token.cancel("Cancelled by user")
        self._set_state(job, DownloadState.CANCELLED, "Cancelled")
        self._tasks.cancel(f"download-{download_id}")
        return True

    def cancel_all(self) -> int:
        return sum(1 for job in list(self._jobs.values()) if self.cancel(job.id))

    def clear_finished(self) -> int:
        finished = [i for i, j in self._jobs.items() if j.state.is_terminal]
        for identifier in finished:
            del self._jobs[identifier]
        return len(finished)

    async def shutdown(self) -> None:
        self.cancel_all()
        await self._tasks.shutdown()

    # ------------------------------------------------------------- pipeline --
    async def _run(self, job: DownloadJob) -> None:
        async with self._semaphore:
            if job.token.cancelled:
                return
            started = time.monotonic()
            self._set_state(job, DownloadState.RESOLVING)
            try:
                if job.fmt.requires_ffmpeg and not _ffmpeg_present():
                    raise PostProcessingError(
                        f"Converting to {job.fmt.value.upper()} requires FFmpeg"
                    )
                destination = self._destination(job)
                self._set_state(job, DownloadState.DOWNLOADING)
                path = await run_blocking(
                    self._download_sync, job, destination, pool="download", cancellable=False
                )
                job.path = path
                self._set_state(job, DownloadState.TAGGING)
                track = await self._finalise(job, path)
                self._set_state(job, DownloadState.COMPLETED)
                self._bus.publish(
                    DownloadCompleted(
                        download_id=job.id,
                        path=path,
                        track=track,
                        elapsed=time.monotonic() - started,
                    )
                )
                self._bus.publish(
                    NotificationRequested(
                        message=f"Downloaded {job.label}",
                        level=NotificationLevel.SUCCESS,
                        title="Downloads",
                    )
                )
            except DownloadCancelled:
                self._set_state(job, DownloadState.CANCELLED, "Cancelled")
            except Exception as exc:
                message = getattr(exc, "message", None) or str(exc)
                hint = getattr(exc, "hint", None)
                job.error = message
                self._set_state(job, DownloadState.FAILED, message)
                self._bus.publish(
                    DownloadFailed(download_id=job.id, message=message, hint=hint)
                )
                _log.warning("Download %s failed: %s", job.id, message)
            finally:
                await self._persist(job)

    def _destination(self, job: DownloadJob) -> Path:
        settings = self._config.downloads
        directory = Path(settings.directory)
        if settings.organize_by_artist and job.artist:
            directory /= sanitize_filename(job.artist)
        if settings.organize_by_album and job.track is not None:
            directory /= sanitize_filename(job.track.album)
        directory.mkdir(parents=True, exist_ok=True)

        name = settings.filename_template.format(
            artist=job.artist or "Unknown Artist",
            title=job.title,
            album=job.track.album if job.track else "",
            year=job.track.year if job.track and job.track.year else "",
            track=job.track.track_number if job.track and job.track.track_number else "",
        )
        base = sanitize_filename(name)
        candidate = directory / f"{base}{job.fmt.extension}"
        return candidate if settings.overwrite_existing else unique_path(candidate)

    # ---------------------------------------------------------- yt-dlp call --
    def _download_sync(self, job: DownloadJob, destination: Path) -> Path:
        """Blocking download; executed on the ``download`` pool."""
        import yt_dlp
        from yt_dlp.utils import DownloadError as YTDownloadError

        settings = self._config.downloads
        stem = destination.with_suffix("")

        def hook(status: dict[str, Any]) -> None:
            if job.token.cancelled:
                raise DownloadCancelled("Cancelled")
            phase = status.get("status")
            if phase == "downloading":
                job.downloaded_bytes = int(status.get("downloaded_bytes") or 0)
                total = status.get("total_bytes") or status.get("total_bytes_estimate")
                job.total_bytes = int(total) if total else None
                job.speed = status.get("speed")
                job.eta = status.get("eta")
                self._bus.publish_threadsafe(
                    DownloadProgress(
                        download_id=job.id,
                        downloaded_bytes=job.downloaded_bytes,
                        total_bytes=job.total_bytes,
                        speed=job.speed,
                        eta=job.eta,
                        fragment_index=status.get("fragment_index"),
                        fragment_count=status.get("fragment_count"),
                    )
                )
            elif phase == "finished":
                self._bus.publish_threadsafe(
                    DownloadStateChanged(
                        download_id=job.id, state=DownloadState.CONVERTING
                    )
                )

        options: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "outtmpl": f"{stem}.%(ext)s",
            "progress_hooks": [hook],
            "postprocessor_hooks": [hook],
            "retries": self._config.network.retries,
            "socket_timeout": self._config.network.timeout,
            "continuedl": settings.keep_partial_files,
            "overwrites": settings.overwrite_existing,
            "writethumbnail": settings.embed_thumbnail,
            "geo_bypass": self._config.youtube.geo_bypass,
            "format": self._format_selector(job.fmt),
            "postprocessors": self._postprocessors(job.fmt),
            "logger": YtDlpLogger(),
        }
        proxy = self._config.youtube.proxy or self._config.network.proxy
        if proxy:
            options["proxy"] = proxy
        options.update(js_runtime_options())
        if self._config.youtube.cookies_file:
            options["cookiefile"] = str(Path(self._config.youtube.cookies_file).expanduser())
        if self._config.youtube.use_cookies_from_browser:
            options["cookiesfrombrowser"] = (self._config.youtube.use_cookies_from_browser,)
        if self._config.youtube.sponsorblock:
            options.setdefault("postprocessors", []).insert(
                0, {"key": "SponsorBlock", "categories": ["music_offtopic"]}
            )

        def run(opts: dict[str, Any]) -> None:
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.download([job.url])

        try:
            try:
                run(options)
            except YTDownloadError as exc:
                has_cookies = "cookiefile" in options or "cookiesfrombrowser" in options
                if not (has_cookies and is_cookie_error(str(exc))):
                    raise
                # Unreadable browser cookies abort every request; retry
                # anonymously rather than failing the download outright.
                _log.warning("Could not load YouTube cookies; downloading without them")
                options.pop("cookiefile", None)
                options.pop("cookiesfrombrowser", None)
                run(options)
        except DownloadCancelled:
            raise
        except YTDownloadError as exc:
            message = strip_ansi(str(exc)).replace("ERROR:", "").strip()
            raise DownloadError(message[:200], cause=exc) from exc

        produced = self._locate_output(stem, job.fmt)
        if produced is None:
            raise DownloadError("The download completed but no output file was found")
        if produced != destination and not destination.exists():
            try:
                produced.rename(destination)
                produced = destination
            except OSError:
                pass
        return produced

    def _format_selector(self, fmt: DownloadFormat) -> str:
        target = self._config.downloads.quality.target_abr
        if fmt is DownloadFormat.BEST:
            return "bestaudio/best"
        return f"bestaudio[abr<={target}]/bestaudio/best"

    def _postprocessors(self, fmt: DownloadFormat) -> list[dict[str, Any]]:
        settings = self._config.downloads
        processors: list[dict[str, Any]] = []
        if fmt is not DownloadFormat.BEST:
            processors.append(
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": fmt.value,
                    "preferredquality": str(settings.quality.target_abr),
                }
            )
        if settings.embed_metadata:
            processors.append({"key": "FFmpegMetadata", "add_metadata": True})
        if settings.embed_thumbnail:
            processors.append({"key": "EmbedThumbnail", "already_have_thumbnail": False})
        return processors

    @staticmethod
    def _locate_output(stem: Path, fmt: DownloadFormat) -> Path | None:
        exact = stem.with_suffix(fmt.extension)
        if exact.exists():
            return exact
        matches = sorted(
            (p for p in stem.parent.glob(f"{stem.name}.*") if p.suffix != ".part"),
            key=lambda p: p.stat().st_mtime if p.exists() else 0,
            reverse=True,
        )
        return matches[0] if matches else None

    # ------------------------------------------------------------ finishing --
    async def _finalise(self, job: DownloadJob, path: Path) -> Track | None:
        """Read the finished file back and hand it to the library."""
        try:
            track = await run_blocking(self._reader.read, path, pool="metadata")
        except Exception as exc:
            _log.debug("Could not re-read %s: %s", path, exc)
            return None

        if job.track is not None:
            track.title = job.track.title or track.title
            track.artist = job.track.artist or track.artist
            if job.track.album and job.track.album != "YouTube":
                track.album = job.track.album
            track.thumbnail_url = job.track.thumbnail_url
        track.source = TrackSource.LOCAL

        if self._config.downloads.add_to_library and self._on_complete is not None:
            try:
                await self._on_complete(track)
            except Exception:  # pragma: no cover
                _log.exception("Library import of %s failed", path)
        return track

    def _set_state(
        self, job: DownloadJob, state: DownloadState, message: str | None = None
    ) -> None:
        job.state = state
        self._bus.publish(
            DownloadStateChanged(download_id=job.id, state=state, message=message)
        )

    async def _persist(self, job: DownloadJob) -> None:
        if self._repo is None:
            return
        try:
            await self._repo.upsert(
                job.id,
                url=job.url,
                title=job.title,
                artist=job.artist,
                fmt=job.fmt.value,
                state=job.state,
                path=job.path,
                error=job.error,
                total_bytes=job.total_bytes,
            )
        except Exception:  # pragma: no cover
            _log.debug("Could not persist download %s", job.id)


def _ffmpeg_present() -> bool:
    from shutil import which

    return which("ffmpeg") is not None
