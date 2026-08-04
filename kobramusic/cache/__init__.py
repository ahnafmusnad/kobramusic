"""Two-tier caching: an in-process LRU in front of the SQLite cache table.

The memory tier absorbs the read-heavy access patterns of the UI (thumbnail
lookups while scrolling), while the SQLite tier survives restarts so a cold
start still feels warm.
"""

from __future__ import annotations

from kobramusic.cache.manager import CacheManager, MemoryCache

__all__ = ["CacheManager", "MemoryCache"]
