"""Recursive library scanning.

The scanner is incremental: it compares each file's mtime against the value
stored in the database and only re-reads metadata when the file actually
changed.  A full rescan of an unchanged 100k-file library therefore costs one
``os.scandir`` walk and one indexed query, not 100k tag reads.
"""

from __future__ import annotations

import fnmatch
import os
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from kobramusic.config.schema import LibraryConfig
from kobramusic.constants import (
    AUDIO_EXTENSIONS,
    COVER_BASENAMES,
    SCAN_BATCH_SIZE,
    SCAN_IGNORED_DIRS,
)
from kobramusic.database.repositories import TrackRepository
from kobramusic.errors import MetadataError
from kobramusic.events.bus import EventBus
from kobramusic.events.types import (
    LibraryScanFinished,
    LibraryScanProgress,
    LibraryScanStarted,
    LibraryUpdated,
)
from kobramusic.library.metadata import MetadataReader, extract_artwork
from kobramusic.models.track import Track
from kobramusic.utils.async_utils import CancellationToken, run_blocking
from kobramusic.utils.logging import get_logger

_log = get_logger("library.scanner")


@dataclass(slots=True)
class ScanResult:
    """Outcome of a single scan run."""

    added: int = 0
    updated: int = 0
    removed: int = 0
    failed: int = 0
    skipped: int = 0
    elapsed: float = 0.0
    cancelled: bool = False
    errors: list[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(self.added or self.updated or self.removed)

    def summary(self) -> str:
        if self.cancelled:
            return "Scan cancelled"
        if not self.changed:
            return f"Library up to date ({self.skipped} files checked in {self.elapsed:.1f}s)"
        return (
            f"{self.added} added · {self.updated} updated · {self.removed} removed "
            f"in {self.elapsed:.1f}s"
        )


class LibraryScanner:
    """Walks configured roots and synchronises them with the database."""

    def __init__(
        self,
        repository: TrackRepository,
        config: LibraryConfig,
        event_bus: EventBus,
        *,
        artwork_dir: Path | None = None,
    ) -> None:
        self._repo = repository
        self._config = config
        self._bus = event_bus
        self._reader = MetadataReader()
        self._artwork_dir = artwork_dir
        self._token = CancellationToken()

    # ------------------------------------------------------------------ api --
    def cancel(self) -> None:
        self._token.cancel("Scan cancelled by user")

    async def scan(
        self,
        roots: Sequence[Path] | None = None,
        *,
        full: bool = False,
    ) -> ScanResult:
        """Scan ``roots`` (defaults to the configured library paths)."""
        targets = [Path(p) for p in (roots or self._config.paths) if Path(p).is_dir()]
        result = ScanResult()
        if not targets:
            _log.info("No library paths configured; nothing to scan")
            self._bus.publish(LibraryScanFinished(elapsed=0.0))
            return result

        self._token = CancellationToken()
        started = time.monotonic()
        self._bus.publish(LibraryScanStarted(roots=tuple(targets), full_rescan=full))

        known = {} if full else await self._repo.path_index()
        discovered = await run_blocking(self._walk_all, targets, pool="io")
        total = len(discovered)
        _log.info("Discovered %d audio files across %d roots", total, len(targets))

        batch: list[Track] = []
        processed = 0

        for path in discovered:
            if self._token.cancelled:
                result.cancelled = True
                break
            processed += 1
            key = str(path)
            try:
                mtime = path.stat().st_mtime
            except OSError:
                result.failed += 1
                continue

            previous = known.pop(key, None)
            if previous is not None and abs(previous - mtime) < 1.0:
                result.skipped += 1
                if processed % 200 == 0:
                    self._emit_progress(processed, total, path, result)
                continue

            try:
                track = await run_blocking(self._read_one, path, pool="metadata")
            except MetadataError as exc:
                result.failed += 1
                result.errors.append(f"{path.name}: {exc.message}")
                continue

            if track is None:
                result.skipped += 1
                continue

            if previous is None:
                result.added += 1
            else:
                result.updated += 1
            batch.append(track)

            if len(batch) >= SCAN_BATCH_SIZE:
                await self._repo.bulk_upsert(batch)
                batch.clear()
                self._emit_progress(processed, total, path, result)

        if batch:
            await self._repo.bulk_upsert(batch)

        # Anything still in ``known`` was not seen on disk this run.
        if self._config.remove_missing_on_scan and not result.cancelled and known:
            removed = await self._repo.delete_by_paths([Path(p) for p in known])
            result.removed = removed

        result.elapsed = time.monotonic() - started
        self._bus.publish(
            LibraryScanFinished(
                added=result.added,
                updated=result.updated,
                removed=result.removed,
                failed=result.failed,
                elapsed=result.elapsed,
                cancelled=result.cancelled,
            )
        )
        if result.changed:
            self._bus.publish(LibraryUpdated(reason="scan"))
        _log.info("Scan finished: %s", result.summary())
        return result

    # ------------------------------------------------------------- internals --
    def _emit_progress(
        self, processed: int, total: int, path: Path, result: ScanResult
    ) -> None:
        self._bus.publish(
            LibraryScanProgress(
                processed=processed,
                total=total,
                current_path=path,
                added=result.added,
                updated=result.updated,
                removed=result.removed,
            )
        )

    def _read_one(self, path: Path) -> Track | None:
        track = self._reader.read(path)
        if track.duration is not None and track.duration < self._config.minimum_duration:
            return None
        if self._config.read_embedded_artwork and self._config.extract_artwork_to_cache:
            self._cache_artwork(track)
        if track.artwork_path is None:
            folder_art = self._folder_artwork(path.parent)
            if folder_art is not None:
                track.artwork_path = folder_art
        return track

    def _cache_artwork(self, track: Track) -> None:
        if not track.has_embedded_artwork or self._artwork_dir is None or track.path is None:
            return
        try:
            blob = extract_artwork(track.path)
            if blob is None:
                return
            import hashlib

            digest = hashlib.sha1(str(track.path).encode()).hexdigest()[:24]
            destination = self._artwork_dir / f"{digest}{blob.suffix}"
            if not destination.exists():
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(blob.data)
            track.artwork_path = destination
        except OSError as exc:
            _log.debug("Artwork extraction failed for %s: %s", track.path, exc)

    @staticmethod
    def _folder_artwork(directory: Path) -> Path | None:
        try:
            entries = {p.stem.lower(): p for p in directory.iterdir() if p.is_file()}
        except OSError:
            return None
        for base in COVER_BASENAMES:
            candidate = entries.get(base)
            if candidate is not None and candidate.suffix.lower() in {
                ".jpg", ".jpeg", ".png", ".webp",
            }:
                return candidate
        return None

    # ------------------------------------------------------------ filesystem --
    def _walk_all(self, roots: Sequence[Path]) -> list[Path]:
        seen: set[Path] = set()
        out: list[Path] = []
        for root in roots:
            for path in self._walk(root):
                resolved = path
                if resolved in seen:
                    continue
                seen.add(resolved)
                out.append(resolved)
        out.sort()
        return out

    def _walk(self, root: Path) -> Iterator[Path]:
        stack: list[Path] = [root]
        visited: set[str] = set()
        while stack:
            if self._token.cancelled:
                return
            directory = stack.pop()
            try:
                real = os.path.realpath(directory)
                if real in visited:
                    continue
                visited.add(real)
                with os.scandir(directory) as entries:
                    for entry in entries:
                        if self._token.cancelled:
                            return
                        name = entry.name
                        try:
                            if entry.is_dir(follow_symlinks=self._config.follow_symlinks):
                                if name in SCAN_IGNORED_DIRS or name.startswith("."):
                                    continue
                                stack.append(Path(entry.path))
                                continue
                            if not entry.is_file(follow_symlinks=self._config.follow_symlinks):
                                continue
                        except OSError:
                            continue
                        suffix = Path(name).suffix.lower()
                        if suffix not in AUDIO_EXTENSIONS:
                            continue
                        if self._ignored(name):
                            continue
                        yield Path(entry.path)
            except (OSError, PermissionError) as exc:
                _log.debug("Skipping %s: %s", directory, exc)

    def _ignored(self, name: str) -> bool:
        return any(fnmatch.fnmatch(name, pattern) for pattern in self._config.ignore_patterns)
