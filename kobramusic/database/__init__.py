"""SQLite persistence layer.

The database is accessed through *repositories* — one per aggregate — that
translate rows into domain models.  No SQL leaves this package.

All public repository methods are coroutines: the synchronous ``sqlite3`` calls
run in a dedicated single-worker thread pool, which both keeps the UI
responsive and gives us serialised access without sprinkling locks everywhere.
"""

from __future__ import annotations

from kobramusic.database.connection import Database
from kobramusic.database.repositories import (
    CacheRepository,
    HistoryRepository,
    PlaylistRepository,
    QueueRepository,
    StatsRepository,
    TrackRepository,
)

__all__ = [
    "CacheRepository",
    "Database",
    "HistoryRepository",
    "PlaylistRepository",
    "QueueRepository",
    "StatsRepository",
    "TrackRepository",
]
