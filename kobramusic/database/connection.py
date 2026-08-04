"""Connection management, migrations and the async execution bridge."""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Callable, Iterable, Sequence
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TypeVar

from kobramusic.database.schema import MIGRATIONS, PRAGMAS, SCHEMA_VERSION
from kobramusic.errors import DatabaseError, MigrationError
from kobramusic.utils.async_utils import executor_pool, run_blocking
from kobramusic.utils.logging import get_logger

_log = get_logger("database.connection")

T = TypeVar("T")

#: A dedicated single-worker pool serialises all writes and removes the need
#: for application-level locking around the connection.
DB_POOL = "database"


class Database:
    """A thin, well-behaved wrapper around a single SQLite connection."""

    def __init__(self, path: Path | str, *, in_memory: bool = False) -> None:
        self.path = Path(path)
        self.in_memory = in_memory
        self._connection: sqlite3.Connection | None = None
        self._lock = threading.RLock()
        executor_pool().configure(DB_POOL, 1)

    # ------------------------------------------------------------ lifecycle --
    def connect(self) -> sqlite3.Connection:
        with self._lock:
            if self._connection is not None:
                return self._connection
            target = ":memory:" if self.in_memory else str(self.path)
            if not self.in_memory:
                self.path.parent.mkdir(parents=True, exist_ok=True)
            try:
                connection = sqlite3.connect(
                    target,
                    check_same_thread=False,
                    isolation_level=None,  # explicit transaction control
                    timeout=10.0,
                )
            except sqlite3.Error as exc:
                raise DatabaseError(
                    f"Could not open database at {target}",
                    hint="Check disk space and permissions on the data directory.",
                    cause=exc,
                ) from exc

            connection.row_factory = sqlite3.Row
            connection.create_function("normalize", 1, _sql_normalize, deterministic=True)
            for pragma in PRAGMAS:
                try:
                    connection.execute(pragma)
                except sqlite3.Error:
                    _log.debug("Pragma rejected: %s", pragma)
            self._connection = connection
            _log.info("Database opened: %s", target)
            return connection

    def close(self) -> None:
        with self._lock:
            if self._connection is None:
                return
            try:
                self._connection.execute("PRAGMA optimize")
                self._connection.close()
            except sqlite3.Error as exc:  # pragma: no cover
                _log.warning("Error while closing database: %s", exc)
            finally:
                self._connection = None
                _log.info("Database closed")

    @property
    def connection(self) -> sqlite3.Connection:
        return self._connection or self.connect()

    # ------------------------------------------------------------ migrations --
    def migrate(self) -> int:
        """Apply outstanding migrations; returns the resulting schema version."""
        connection = self.connect()
        with self._lock:
            current = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if current > SCHEMA_VERSION:
                raise MigrationError(
                    f"Database schema v{current} is newer than this build supports "
                    f"(v{SCHEMA_VERSION})",
                    hint="Upgrade Kobramusic, or move the database file aside.",
                )
            for version, statements in MIGRATIONS:
                if version <= current:
                    continue
                _log.info("Applying database migration v%d", version)
                try:
                    connection.execute("BEGIN")
                    for statement in statements:
                        connection.execute(statement)
                    connection.execute(f"PRAGMA user_version = {version}")
                    connection.execute("COMMIT")
                except sqlite3.Error as exc:
                    connection.execute("ROLLBACK")
                    raise MigrationError(
                        f"Migration to v{version} failed", cause=exc
                    ) from exc
                current = version
            return current

    async def migrate_async(self) -> int:
        return await run_blocking(self.migrate, pool=DB_POOL)

    def rebuild_fts(self) -> None:
        """Rebuild the full-text index (after bulk imports or corruption)."""
        with self.transaction() as connection:
            connection.execute("INSERT INTO tracks_fts(tracks_fts) VALUES('rebuild')")

    # ---------------------------------------------------------- transactions --
    @contextmanager
    def transaction(self) -> Any:
        """Run a block inside ``BEGIN IMMEDIATE`` … ``COMMIT``."""
        connection = self.connect()
        with self._lock:
            try:
                connection.execute("BEGIN IMMEDIATE")
                yield connection
                connection.execute("COMMIT")
            except Exception:
                try:
                    connection.execute("ROLLBACK")
                except sqlite3.Error:  # pragma: no cover
                    pass
                raise

    # -------------------------------------------------------------- querying --
    def execute(self, sql: str, params: Sequence[Any] | dict[str, Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            try:
                return self.connection.execute(sql, params)
            except sqlite3.Error as exc:
                raise DatabaseError(_describe_sql_error(sql, exc), cause=exc) from exc

    def executemany(self, sql: str, rows: Iterable[Sequence[Any]]) -> int:
        with self._lock:
            try:
                cursor = self.connection.executemany(sql, rows)
                return cursor.rowcount
            except sqlite3.Error as exc:
                raise DatabaseError(_describe_sql_error(sql, exc), cause=exc) from exc

    def query(self, sql: str, params: Sequence[Any] | dict[str, Any] = ()) -> list[sqlite3.Row]:
        return self.execute(sql, params).fetchall()

    def query_one(
        self, sql: str, params: Sequence[Any] | dict[str, Any] = ()
    ) -> sqlite3.Row | None:
        return self.execute(sql, params).fetchone()

    def scalar(self, sql: str, params: Sequence[Any] | dict[str, Any] = (), default: Any = None) -> Any:
        row = self.query_one(sql, params)
        if row is None:
            return default
        value = row[0]
        return default if value is None else value

    # ----------------------------------------------------------------- async --
    async def run(self, func: Callable[..., T], *args: Any, **kwargs: Any) -> T:
        """Execute ``func`` on the database worker thread."""
        return await run_blocking(func, *args, pool=DB_POOL, **kwargs)

    # ------------------------------------------------------------ app state --
    def set_state(self, key: str, value: Any) -> None:
        payload = json.dumps(value, ensure_ascii=False, default=str)
        self.execute(
            "INSERT INTO app_state(key, value, updated_at) VALUES(?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
            "updated_at = excluded.updated_at",
            (key, payload, _now_iso()),
        )

    def get_state(self, key: str, default: Any = None) -> Any:
        row = self.query_one("SELECT value FROM app_state WHERE key = ?", (key,))
        if row is None:
            return default
        try:
            return json.loads(row["value"])
        except (TypeError, ValueError):
            return default

    def delete_state(self, key: str) -> None:
        self.execute("DELETE FROM app_state WHERE key = ?", (key,))

    # ------------------------------------------------------------ maintenance --
    def vacuum(self) -> None:
        with self._lock:
            self.connection.execute("VACUUM")

    def analyze(self) -> None:
        with self._lock:
            self.connection.execute("ANALYZE")

    def size_bytes(self) -> int:
        if self.in_memory:
            return 0
        try:
            return self.path.stat().st_size
        except OSError:
            return 0

    def statistics(self) -> dict[str, int]:
        """Row counts per table, shown on the settings screen."""
        tables = (
            "tracks",
            "playlists",
            "playlist_tracks",
            "play_history",
            "search_history",
            "cache",
            "downloads",
        )
        stats: dict[str, int] = {}
        for table in tables:
            try:
                stats[table] = int(self.scalar(f"SELECT COUNT(*) FROM {table}", default=0))
            except DatabaseError:
                stats[table] = 0
        stats["size_bytes"] = self.size_bytes()
        return stats

    def __enter__(self) -> Database:
        self.connect()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Database {self.path if not self.in_memory else ':memory:'}>"


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _sql_normalize(value: str | None) -> str:
    """SQL function mirroring :func:`kobramusic.utils.text.normalize_for_search`."""
    from kobramusic.utils.text import normalize_for_search

    return normalize_for_search(value or "")


def _describe_sql_error(sql: str, exc: sqlite3.Error) -> str:
    first_line = sql.strip().splitlines()[0][:120]
    return f"SQL failed ({exc}): {first_line}"


def _now_iso() -> str:
    return datetime.now(tz=timezone.utc).isoformat()


def parse_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def to_iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None
