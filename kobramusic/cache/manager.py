"""Cache implementation."""

from __future__ import annotations

import hashlib
import time
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from kobramusic.config.schema import CacheConfig
from kobramusic.database.repositories import CacheRepository
from kobramusic.utils.async_utils import run_blocking
from kobramusic.utils.logging import get_logger

_log = get_logger("cache.manager")

NS_METADATA = "metadata"
NS_STREAM = "stream"
NS_SEARCH = "search"
NS_LYRICS = "lyrics"
NS_TRENDING = "trending"
NS_PLAYLIST = "playlist"


@dataclass(slots=True)
class _Entry:
    value: Any
    expires_at: float | None

    @property
    def expired(self) -> bool:
        return self.expires_at is not None and self.expires_at < time.monotonic()


class MemoryCache:
    """A small, thread-unsafe LRU cache (only touched from the event loop)."""

    def __init__(self, max_entries: int = 2048) -> None:
        self._entries: OrderedDict[str, _Entry] = OrderedDict()
        self._max = max_entries
        self.hits = 0
        self.misses = 0

    def get(self, key: str) -> Any | None:
        entry = self._entries.get(key)
        if entry is None:
            self.misses += 1
            return None
        if entry.expired:
            del self._entries[key]
            self.misses += 1
            return None
        self._entries.move_to_end(key)
        self.hits += 1
        return entry.value

    def set(self, key: str, value: Any, *, ttl: float | None = None) -> None:
        expires_at = time.monotonic() + ttl if ttl else None
        self._entries[key] = _Entry(value=value, expires_at=expires_at)
        self._entries.move_to_end(key)
        while len(self._entries) > self._max:
            self._entries.popitem(last=False)

    def delete(self, key: str) -> None:
        self._entries.pop(key, None)

    def clear(self, prefix: str | None = None) -> int:
        if prefix is None:
            count = len(self._entries)
            self._entries.clear()
            return count
        doomed = [k for k in self._entries if k.startswith(prefix)]
        for key in doomed:
            del self._entries[key]
        return len(doomed)

    @property
    def hit_rate(self) -> float:
        total = self.hits + self.misses
        return self.hits / total if total else 0.0

    def __len__(self) -> int:
        return len(self._entries)


class CacheManager:
    """Coordinates the memory and database tiers plus on-disk binary blobs."""

    def __init__(
        self,
        repository: CacheRepository,
        config: CacheConfig,
        *,
        thumbnail_dir: Path,
        artwork_dir: Path,
    ) -> None:
        self._repo = repository
        self._config = config
        self._memory = MemoryCache()
        self.thumbnail_dir = thumbnail_dir
        self.artwork_dir = artwork_dir
        thumbnail_dir.mkdir(parents=True, exist_ok=True)
        artwork_dir.mkdir(parents=True, exist_ok=True)

    # ---------------------------------------------------------------- values --
    async def get(self, namespace: str, key: str) -> Any | None:
        if not self._config.enabled:
            return None
        composite = f"{namespace}:{key}"
        cached = self._memory.get(composite)
        if cached is not None:
            return cached
        value = await self._repo.get(namespace, key)
        if value is not None:
            self._memory.set(composite, value, ttl=self._ttl_for(namespace))
        return value

    async def set(self, namespace: str, key: str, value: Any, *, ttl: float | None = None) -> None:
        if not self._config.enabled:
            return
        effective = ttl if ttl is not None else self._ttl_for(namespace)
        self._memory.set(f"{namespace}:{key}", value, ttl=effective)
        await self._repo.set(namespace, key, value, ttl=effective)

    async def delete(self, namespace: str, key: str) -> None:
        self._memory.delete(f"{namespace}:{key}")
        await self._repo.delete(namespace, key)

    async def clear(self, namespace: str | None = None) -> int:
        if namespace is None:
            self._memory.clear()
            removed = 0
            for ns in (NS_METADATA, NS_STREAM, NS_SEARCH, NS_LYRICS, NS_TRENDING, NS_PLAYLIST):
                removed += await self._repo.clear_namespace(ns)
            return removed
        self._memory.clear(prefix=f"{namespace}:")
        return await self._repo.clear_namespace(namespace)

    def _ttl_for(self, namespace: str) -> float | None:
        mapping = {
            NS_METADATA: self._config.metadata_ttl_hours * 3600.0,
            NS_STREAM: self._config.stream_url_ttl_minutes * 60.0,
            NS_SEARCH: self._config.search_ttl_minutes * 60.0,
            NS_LYRICS: 90 * 24 * 3600.0,
            NS_TRENDING: 3 * 3600.0,
            NS_PLAYLIST: self._config.metadata_ttl_hours * 3600.0,
        }
        return mapping.get(namespace, 3600.0)

    # ----------------------------------------------------------------- blobs --
    def blob_path(self, namespace: str, key: str, *, suffix: str = ".bin") -> Path:
        digest = hashlib.sha256(f"{namespace}:{key}".encode()).hexdigest()[:32]
        base = self.thumbnail_dir if namespace == "thumbnail" else self.artwork_dir
        return base / f"{digest}{suffix}"

    async def read_blob(self, namespace: str, key: str, *, suffix: str = ".bin") -> bytes | None:
        path = self.blob_path(namespace, key, suffix=suffix)

        def _read() -> bytes | None:
            try:
                return path.read_bytes()
            except OSError:
                return None

        return await run_blocking(_read)

    async def write_blob(
        self, namespace: str, key: str, data: bytes, *, suffix: str = ".bin"
    ) -> Path | None:
        if not self._config.enabled:
            return None
        path = self.blob_path(namespace, key, suffix=suffix)

        def _write() -> Path | None:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                temporary = path.with_suffix(path.suffix + ".tmp")
                temporary.write_bytes(data)
                temporary.replace(path)
                return path
            except OSError as exc:
                _log.debug("Could not write cache blob %s: %s", path, exc)
                return None

        return await run_blocking(_write)

    # ----------------------------------------------------------- maintenance --
    async def maintain(self) -> dict[str, int]:
        """Purge expired entries and enforce the size budget."""
        expired = await self._repo.purge_expired()
        evicted = await self._repo.enforce_size(self._config.max_size_mb * 1024 * 1024)
        trimmed = await run_blocking(self._trim_blobs)
        if expired or evicted or trimmed:
            _log.info(
                "Cache maintenance: %d expired, %d evicted, %d blobs removed",
                expired, evicted, trimmed,
            )
        return {"expired": expired, "evicted": evicted, "blobs": trimmed}

    def _trim_blobs(self) -> int:
        """Delete the oldest blobs when the on-disk cache exceeds its budget."""
        budget = self._config.max_size_mb * 1024 * 1024
        files: list[tuple[float, int, Path]] = []
        total = 0
        for directory in (self.thumbnail_dir, self.artwork_dir):
            for path in directory.glob("*"):
                try:
                    stat = path.stat()
                except OSError:
                    continue
                files.append((stat.st_atime, stat.st_size, path))
                total += stat.st_size
        if total <= budget:
            return 0
        files.sort()
        removed = 0
        for _atime, size, path in files:
            if total <= budget:
                break
            try:
                path.unlink()
                total -= size
                removed += 1
            except OSError:
                continue
        return removed

    async def statistics(self) -> dict[str, Any]:
        db_stats = await self._repo.statistics()
        return {
            **db_stats,
            "memory_entries": len(self._memory),
            "memory_hit_rate": round(self._memory.hit_rate, 3),
        }
