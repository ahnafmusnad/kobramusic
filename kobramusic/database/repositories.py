"""Repositories translating between SQLite rows and domain models.

Every public method is a coroutine that dispatches its synchronous body to the
database worker thread.  The synchronous bodies are kept as private ``_sync``
methods so that migrations, tests and CLI tooling can call them directly.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Iterable, Sequence
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from kobramusic.database.connection import Database, parse_datetime, to_iso
from kobramusic.models.enums import DownloadState, SortDirection, SortField, TrackSource
from kobramusic.models.playlist import Playlist, PlaylistKind, SmartRuleSet
from kobramusic.models.stats import (
    AlbumStat,
    ArtistStat,
    DailyPoint,
    ListeningStats,
    PeriodStat,
    TrackStat,
)
from kobramusic.models.track import Album, Artist, Track, TrackMetadata
from kobramusic.utils.logging import get_logger
from kobramusic.utils.text import normalize_for_search

_log = get_logger("database.repositories")


def _now() -> datetime:
    return datetime.now(tz=timezone.utc)


# --------------------------------------------------------------------------- #
# Row mapping
# --------------------------------------------------------------------------- #
def row_to_track(row: sqlite3.Row) -> Track:
    """Build a :class:`Track` from a ``tracks`` row."""
    keys = row.keys()

    def get(name: str, default: Any = None) -> Any:
        return row[name] if name in keys else default

    return Track(
        id=get("id"),
        source=TrackSource(get("source", "local") or "local"),
        path=Path(get("path")) if get("path") else None,
        remote_id=get("remote_id"),
        url=get("url"),
        title=get("title") or "Unknown Title",
        artist=get("artist") or "Unknown Artist",
        album=get("album") or "Unknown Album",
        album_artist=get("album_artist"),
        genre=get("genre"),
        year=get("year"),
        track_number=get("track_number"),
        track_total=get("track_total"),
        disc_number=get("disc_number"),
        disc_total=get("disc_total"),
        composer=get("composer"),
        comment=get("comment"),
        duration=get("duration"),
        metadata=TrackMetadata(
            bitrate=get("bitrate"),
            sample_rate=get("sample_rate"),
            channels=get("channels"),
            codec=get("codec"),
            bit_depth=get("bit_depth"),
            file_size=get("file_size"),
            lossless=bool(get("lossless", 0)),
        ),
        uploader=get("uploader"),
        uploader_id=get("uploader_id"),
        upload_date=parse_datetime(get("upload_date")),
        view_count=get("view_count"),
        thumbnail_url=get("thumbnail_url"),
        is_live=bool(get("is_live", 0)),
        play_count=int(get("play_count", 0) or 0),
        skip_count=int(get("skip_count", 0) or 0),
        rating=int(get("rating", 0) or 0),
        favorite=bool(get("favorite", 0)),
        added_at=parse_datetime(get("added_at")),
        last_played_at=parse_datetime(get("last_played_at")),
        modified_at=parse_datetime(get("modified_at")),
        file_mtime=get("file_mtime"),
        artwork_path=Path(get("artwork_path")) if get("artwork_path") else None,
        has_embedded_artwork=bool(get("has_embedded_artwork", 0)),
        lyrics_path=Path(get("lyrics_path")) if get("lyrics_path") else None,
        bookmark=get("bookmark"),
    )


def track_to_params(track: Track) -> dict[str, Any]:
    """Flatten a :class:`Track` into bind parameters."""
    return {
        "uid": track.uid,
        "source": track.source.value,
        "path": str(track.path) if track.path else None,
        "remote_id": track.remote_id,
        "url": track.url,
        "title": track.title,
        "artist": track.artist,
        "album": track.album,
        "album_artist": track.album_artist,
        "genre": track.genre,
        "year": track.year,
        "track_number": track.track_number,
        "track_total": track.track_total,
        "disc_number": track.disc_number,
        "disc_total": track.disc_total,
        "composer": track.composer,
        "comment": track.comment,
        "duration": track.duration,
        "bitrate": track.metadata.bitrate,
        "sample_rate": track.metadata.sample_rate,
        "channels": track.metadata.channels,
        "codec": track.metadata.codec,
        "bit_depth": track.metadata.bit_depth,
        "file_size": track.metadata.file_size,
        "lossless": int(track.metadata.lossless),
        "uploader": track.uploader,
        "uploader_id": track.uploader_id,
        "upload_date": to_iso(track.upload_date),
        "view_count": track.view_count,
        "thumbnail_url": track.thumbnail_url,
        "is_live": int(track.is_live),
        "play_count": track.play_count,
        "skip_count": track.skip_count,
        "rating": track.rating,
        "favorite": int(track.favorite),
        "added_at": to_iso(track.added_at or _now()),
        "last_played_at": to_iso(track.last_played_at),
        "modified_at": to_iso(track.modified_at or _now()),
        "file_mtime": track.file_mtime,
        "artwork_path": str(track.artwork_path) if track.artwork_path else None,
        "has_embedded_artwork": int(track.has_embedded_artwork),
        "lyrics_path": str(track.lyrics_path) if track.lyrics_path else None,
        "bookmark": track.bookmark,
    }


_TRACK_COLUMNS = tuple(track_to_params(Track()).keys())
_UPSERT_SQL = (
    f"INSERT INTO tracks ({', '.join(_TRACK_COLUMNS)}) "
    f"VALUES ({', '.join(':' + c for c in _TRACK_COLUMNS)}) "
    "ON CONFLICT(uid) DO UPDATE SET "
    + ", ".join(
        f"{column} = excluded.{column}"
        for column in _TRACK_COLUMNS
        # Library state is owned by the app, not by the file on disk.
        if column not in {"uid", "added_at", "play_count", "skip_count", "rating", "favorite"}
    )
)


# --------------------------------------------------------------------------- #
# Tracks
# --------------------------------------------------------------------------- #
class TrackRepository:
    """CRUD and aggregate queries over the ``tracks`` table."""

    def __init__(self, database: Database) -> None:
        self._db = database

    # -------------------------------------------------------------- writing --
    def _upsert_sync(self, track: Track) -> int:
        cursor = self._db.execute(_UPSERT_SQL, track_to_params(track))
        if cursor.lastrowid:
            track.id = int(cursor.lastrowid)
        if track.id is None:
            row = self._db.query_one("SELECT id FROM tracks WHERE uid = ?", (track.uid,))
            track.id = int(row["id"]) if row else None
        return track.id or 0

    async def upsert(self, track: Track) -> int:
        return await self._db.run(self._upsert_sync, track)

    def _bulk_upsert_sync(self, tracks: Sequence[Track]) -> int:
        if not tracks:
            return 0
        with self._db.transaction() as connection:
            connection.executemany(_UPSERT_SQL, [track_to_params(t) for t in tracks])
        return len(tracks)

    async def bulk_upsert(self, tracks: Sequence[Track]) -> int:
        return await self._db.run(self._bulk_upsert_sync, list(tracks))

    async def delete(self, track_id: int) -> bool:
        def _run() -> bool:
            cursor = self._db.execute("DELETE FROM tracks WHERE id = ?", (track_id,))
            return cursor.rowcount > 0

        return await self._db.run(_run)

    async def delete_by_paths(self, paths: Sequence[Path]) -> int:
        if not paths:
            return 0

        def _run() -> int:
            total = 0
            with self._db.transaction() as connection:
                for chunk in _chunks([str(p) for p in paths], 400):
                    placeholders = ",".join("?" * len(chunk))
                    cursor = connection.execute(
                        f"DELETE FROM tracks WHERE path IN ({placeholders})", chunk
                    )
                    total += cursor.rowcount
            return total

        return await self._db.run(_run)

    # -------------------------------------------------------------- reading --
    async def get(self, track_id: int) -> Track | None:
        def _run() -> Track | None:
            row = self._db.query_one("SELECT * FROM tracks WHERE id = ?", (track_id,))
            return row_to_track(row) if row else None

        return await self._db.run(_run)

    async def get_by_uid(self, uid: str) -> Track | None:
        def _run() -> Track | None:
            row = self._db.query_one("SELECT * FROM tracks WHERE uid = ?", (uid,))
            return row_to_track(row) if row else None

        return await self._db.run(_run)

    async def get_by_path(self, path: Path) -> Track | None:
        def _run() -> Track | None:
            row = self._db.query_one("SELECT * FROM tracks WHERE path = ?", (str(path),))
            return row_to_track(row) if row else None

        return await self._db.run(_run)

    async def get_many(self, ids: Sequence[int]) -> list[Track]:
        if not ids:
            return []

        def _run() -> list[Track]:
            found: dict[int, Track] = {}
            for chunk in _chunks(list(ids), 400):
                placeholders = ",".join("?" * len(chunk))
                for row in self._db.query(
                    f"SELECT * FROM tracks WHERE id IN ({placeholders})", chunk
                ):
                    track = row_to_track(row)
                    if track.id is not None:
                        found[track.id] = track
            return [found[i] for i in ids if i in found]

        return await self._db.run(_run)

    async def all(
        self,
        *,
        sort_field: SortField = SortField.ARTIST,
        direction: SortDirection = SortDirection.ASCENDING,
        limit: int | None = None,
        offset: int = 0,
        source: TrackSource | None = None,
        favorites_only: bool = False,
    ) -> list[Track]:
        def _run() -> list[Track]:
            clauses: list[str] = []
            params: list[Any] = []
            if source is not None:
                clauses.append("source = ?")
                params.append(source.value)
            if favorites_only:
                clauses.append("favorite = 1")
            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            order = _order_clause(sort_field, direction)
            sql = f"SELECT * FROM tracks {where} ORDER BY {order}"
            if limit is not None:
                sql += " LIMIT ? OFFSET ?"
                params.extend([limit, offset])
            return [row_to_track(row) for row in self._db.query(sql, params)]

        return await self._db.run(_run)

    async def search(self, query: str, *, limit: int = 200) -> list[Track]:
        """Full-text search with a LIKE fallback for very short queries."""
        cleaned = query.strip()
        if not cleaned:
            return []

        def _run() -> list[Track]:
            if len(cleaned) >= 2:
                match = " ".join(f'"{token}"*' for token in cleaned.split() if token)
                try:
                    rows = self._db.query(
                        "SELECT t.* FROM tracks_fts f JOIN tracks t ON t.id = f.rowid "
                        "WHERE tracks_fts MATCH ? ORDER BY rank LIMIT ?",
                        (match, limit),
                    )
                    if rows:
                        return [row_to_track(row) for row in rows]
                except Exception:  # malformed FTS expression → fall through
                    _log.debug("FTS query failed for %r, falling back to LIKE", cleaned)
            pattern = f"%{cleaned}%"
            rows = self._db.query(
                "SELECT * FROM tracks WHERE title LIKE ? OR artist LIKE ? OR album LIKE ? "
                "ORDER BY artist COLLATE NOCASE, album COLLATE NOCASE LIMIT ?",
                (pattern, pattern, pattern, limit),
            )
            return [row_to_track(row) for row in rows]

        return await self._db.run(_run)

    async def count(self) -> int:
        return await self._db.run(
            lambda: int(self._db.scalar("SELECT COUNT(*) FROM tracks", default=0))
        )

    async def total_duration(self) -> float:
        return await self._db.run(
            lambda: float(self._db.scalar("SELECT COALESCE(SUM(duration),0) FROM tracks", default=0))
        )

    async def path_index(self) -> dict[str, float]:
        """Map of ``path -> mtime`` used for incremental scanning."""

        def _run() -> dict[str, float]:
            rows = self._db.query(
                "SELECT path, COALESCE(file_mtime, 0) AS mtime FROM tracks "
                "WHERE source = 'local' AND path IS NOT NULL"
            )
            return {row["path"]: float(row["mtime"]) for row in rows}

        return await self._db.run(_run)

    # ----------------------------------------------------------- aggregates --
    async def albums(self, *, artist: str | None = None) -> list[Album]:
        def _run() -> list[Album]:
            params: list[Any] = []
            where = ""
            if artist:
                where = "WHERE COALESCE(album_artist, artist) = ?"
                params.append(artist)
            rows = self._db.query(
                f"""
                SELECT album AS name,
                       COALESCE(album_artist, artist) AS artist,
                       MAX(year) AS year,
                       MAX(genre) AS genre,
                       COUNT(*) AS track_count,
                       COALESCE(SUM(duration), 0) AS total_duration,
                       MAX(artwork_path) AS artwork_path,
                       MAX(last_played_at) AS last_played_at
                FROM tracks {where}
                GROUP BY name COLLATE NOCASE, artist COLLATE NOCASE
                ORDER BY artist COLLATE NOCASE, year, name COLLATE NOCASE
                """,
                params,
            )
            return [
                Album(
                    name=row["name"],
                    artist=row["artist"],
                    year=row["year"],
                    genre=row["genre"],
                    track_count=int(row["track_count"]),
                    total_duration=float(row["total_duration"]),
                    artwork_path=Path(row["artwork_path"]) if row["artwork_path"] else None,
                    last_played_at=parse_datetime(row["last_played_at"]),
                )
                for row in rows
            ]

        return await self._db.run(_run)

    async def artists(self) -> list[Artist]:
        def _run() -> list[Artist]:
            rows = self._db.query(
                """
                SELECT COALESCE(album_artist, artist) AS name,
                       COUNT(DISTINCT album) AS album_count,
                       COUNT(*) AS track_count,
                       COALESCE(SUM(duration), 0) AS total_duration,
                       COALESCE(SUM(play_count), 0) AS play_count
                FROM tracks
                GROUP BY name COLLATE NOCASE
                ORDER BY name COLLATE NOCASE
                """
            )
            return [
                Artist(
                    name=row["name"],
                    album_count=int(row["album_count"]),
                    track_count=int(row["track_count"]),
                    total_duration=float(row["total_duration"]),
                    play_count=int(row["play_count"]),
                )
                for row in rows
            ]

        return await self._db.run(_run)

    async def genres(self) -> list[tuple[str, int]]:
        def _run() -> list[tuple[str, int]]:
            rows = self._db.query(
                "SELECT genre, COUNT(*) AS n FROM tracks WHERE genre IS NOT NULL AND genre <> '' "
                "GROUP BY genre COLLATE NOCASE ORDER BY n DESC"
            )
            return [(row["genre"], int(row["n"])) for row in rows]

        return await self._db.run(_run)

    async def tracks_for_album(self, album: str, artist: str) -> list[Track]:
        def _run() -> list[Track]:
            rows = self._db.query(
                "SELECT * FROM tracks WHERE album = ? AND COALESCE(album_artist, artist) = ? "
                "ORDER BY COALESCE(disc_number, 1), COALESCE(track_number, 0), title",
                (album, artist),
            )
            return [row_to_track(row) for row in rows]

        return await self._db.run(_run)

    async def tracks_for_artist(self, artist: str) -> list[Track]:
        def _run() -> list[Track]:
            rows = self._db.query(
                "SELECT * FROM tracks WHERE COALESCE(album_artist, artist) = ? "
                "ORDER BY year, album COLLATE NOCASE, COALESCE(disc_number,1), "
                "COALESCE(track_number,0)",
                (artist,),
            )
            return [row_to_track(row) for row in rows]

        return await self._db.run(_run)

    # ---------------------------------------------------------- track state --
    async def set_favorite(self, track_id: int, favorite: bool) -> None:
        await self._db.run(
            lambda: self._db.execute(
                "UPDATE tracks SET favorite = ?, modified_at = ? WHERE id = ?",
                (int(favorite), to_iso(_now()), track_id),
            )
        )

    async def set_rating(self, track_id: int, rating: int) -> None:
        clamped = max(0, min(5, rating))
        await self._db.run(
            lambda: self._db.execute(
                "UPDATE tracks SET rating = ?, modified_at = ? WHERE id = ?",
                (clamped, to_iso(_now()), track_id),
            )
        )

    async def set_bookmark(self, track_id: int, position: float | None) -> None:
        await self._db.run(
            lambda: self._db.execute(
                "UPDATE tracks SET bookmark = ? WHERE id = ?", (position, track_id)
            )
        )

    async def register_play(self, track_id: int, *, when: datetime | None = None) -> None:
        stamp = to_iso(when or _now())
        await self._db.run(
            lambda: self._db.execute(
                "UPDATE tracks SET play_count = play_count + 1, last_played_at = ? WHERE id = ?",
                (stamp, track_id),
            )
        )

    async def register_skip(self, track_id: int) -> None:
        await self._db.run(
            lambda: self._db.execute(
                "UPDATE tracks SET skip_count = skip_count + 1 WHERE id = ?", (track_id,)
            )
        )

    async def update_fields(self, track_id: int, fields: dict[str, Any]) -> bool:
        """Update an arbitrary subset of columns (metadata editor)."""
        allowed = {
            "title", "artist", "album", "album_artist", "genre", "year",
            "track_number", "track_total", "disc_number", "disc_total",
            "composer", "comment", "artwork_path", "lyrics_path",
        }
        payload = {k: v for k, v in fields.items() if k in allowed}
        if not payload:
            return False

        def _run() -> bool:
            assignments = ", ".join(f"{key} = ?" for key in payload)
            params = [*payload.values(), to_iso(_now()), track_id]
            cursor = self._db.execute(
                f"UPDATE tracks SET {assignments}, modified_at = ? WHERE id = ?", params
            )
            return cursor.rowcount > 0

        return await self._db.run(_run)

    async def recently_added(self, limit: int = 20) -> list[Track]:
        def _run() -> list[Track]:
            rows = self._db.query(
                "SELECT * FROM tracks ORDER BY added_at DESC LIMIT ?", (limit,)
            )
            return [row_to_track(row) for row in rows]

        return await self._db.run(_run)

    async def most_played(self, limit: int = 20) -> list[Track]:
        def _run() -> list[Track]:
            rows = self._db.query(
                "SELECT * FROM tracks WHERE play_count > 0 ORDER BY play_count DESC LIMIT ?",
                (limit,),
            )
            return [row_to_track(row) for row in rows]

        return await self._db.run(_run)

    async def favorites(self, limit: int = 500) -> list[Track]:
        def _run() -> list[Track]:
            rows = self._db.query(
                "SELECT * FROM tracks WHERE favorite = 1 "
                "ORDER BY artist COLLATE NOCASE, album COLLATE NOCASE LIMIT ?",
                (limit,),
            )
            return [row_to_track(row) for row in rows]

        return await self._db.run(_run)

    async def random(self, limit: int = 50) -> list[Track]:
        def _run() -> list[Track]:
            rows = self._db.query("SELECT * FROM tracks ORDER BY RANDOM() LIMIT ?", (limit,))
            return [row_to_track(row) for row in rows]

        return await self._db.run(_run)

    async def suggested(self, limit: int = 20) -> list[Track]:
        """Recommendations driven by what the user has searched for.

        Tokens from recent search queries are matched against the library;
        when there is no search history yet we fall back to play-history
        affinity (loved artists and genres).
        """

        def _run() -> list[Track]:
            tracks = [row_to_track(row) for row in self._db.query("SELECT * FROM tracks", ())]
            if not tracks:
                return []

            queries = [
                row["query"]
                for row in self._db.query(
                    "SELECT query FROM search_history "
                    "GROUP BY query COLLATE NOCASE "
                    "ORDER BY MAX(created_at) DESC, MAX(id) DESC LIMIT 100",
                )
            ]
            if queries:
                return _suggest_by_keywords(tracks, queries, limit=limit)
            return _suggest_by_affinity(self._db, tracks, limit=limit)

        return await self._db.run(_run)


def _order_clause(field: SortField, direction: SortDirection) -> str:
    column = field.column
    collate = " COLLATE NOCASE" if column in {
        "title", "artist", "album", "album_artist", "genre", "path"
    } else ""
    primary = f"{column}{collate} {direction.sql}"
    if field is SortField.ARTIST:
        return f"{primary}, album COLLATE NOCASE, COALESCE(disc_number,1), COALESCE(track_number,0)"
    if field is SortField.ALBUM:
        return f"{primary}, COALESCE(disc_number,1), COALESCE(track_number,0)"
    return f"{primary}, title COLLATE NOCASE"


def _chunks(items: list[Any], size: int) -> Iterable[list[Any]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


# --------------------------------------------------------------------------- #
# Suggestions
# --------------------------------------------------------------------------- #
#: Filler words that carry no musical signal, stripped from search queries.
_SEARCH_STOPWORDS = frozenset(
    {
        "a", "an", "and", "are", "at", "be", "by", "for", "from", "in", "into",
        "is", "it", "of", "on", "or", "the", "to", "with",
        "feat", "ft", "featuring", "official", "officialaudio", "audio",
        "lyrics", "video", "videoclip", "hd", "hq", "music", "song", "track",
        "remix", "cover", "live", "edit",
    }
)


def _query_keywords(queries: Sequence[str]) -> dict[str, float]:
    """Tokenise recent queries into keyword weights; newer queries weigh more."""
    weights: dict[str, float] = {}
    for rank, query in enumerate(queries):
        decay = 1.0 / (rank + 1)
        for token in _tokenize_query(query):
            weights[token] = weights.get(token, 0.0) + decay
    return weights


def _tokenize_query(query: str) -> list[str]:
    tokens: list[str] = []
    for part in query.casefold().split():
        for token in part.split("http", 1)[0].split("/"):
            cleaned = "".join(ch for ch in token if ch.isalnum())
            if len(cleaned) < 3 or cleaned in _SEARCH_STOPWORDS or cleaned.isdigit():
                continue
            tokens.append(cleaned)
    return tokens


def _suggest_by_keywords(tracks: Sequence[Track], queries: Sequence[str], *, limit: int) -> list[Track]:
    """Score library tracks against tokens from the user's search history."""
    keywords = _query_keywords(queries)
    if not keywords:
        return list(tracks[:limit])

    scored: list[tuple[float, Track]] = []
    for track in tracks:
        title = normalize_for_search(track.display_title)
        artist = normalize_for_search(track.display_artist)
        album = normalize_for_search(track.album)
        genre = normalize_for_search(track.genre or "")
        score = 0.0
        for keyword, weight in keywords.items():
            if keyword in title:
                score += weight * 3.0
            if keyword in artist:
                score += weight * 2.5
            if keyword in genre:
                score += weight * 2.0
            if keyword in album:
                score += weight * 1.5
        if score <= 0:
            continue
        if track.favorite:
            score += 1.5
        score += (track.rating or 0) * 0.5
        if track.last_played_at is not None:
            score -= 4.0
        scored.append((score, track))

    if not scored:
        return list(tracks[:limit])
    scored.sort(key=lambda item: (-item[0], item[1].display_title.casefold()))
    return [track for _, track in scored[:limit]]


def _suggest_by_affinity(db: Database, tracks: Sequence[Track], *, limit: int) -> list[Track]:
    """Fallback: rank by loved artists/genres from play history and favorites."""
    history = db.query(
        "SELECT t.artist AS artist, t.genre AS genre, "
        "t.play_count AS pc, t.rating AS rating, t.favorite AS fav "
        "FROM play_history h JOIN tracks t ON t.id = h.track_id",
    )
    artist_affinity: dict[str, float] = {}
    genre_affinity: dict[str, float] = {}
    for row in history:
        artist = (row["artist"] or "").strip().casefold()
        genre = (row["genre"] or "").strip().casefold()
        weight = 1.0 + min(row["pc"] or 0, 50) * 0.1 + (row["rating"] or 0) * 0.5
        if row["fav"]:
            weight += 2.0
        if artist:
            artist_affinity[artist] = artist_affinity.get(artist, 0.0) + weight
        if genre:
            genre_affinity[genre] = genre_affinity.get(genre, 0.0) + weight

    for track in tracks:
        if track.favorite:
            artist = (track.artist or "").strip().casefold()
            genre = (track.genre or "").strip().casefold()
            if artist:
                artist_affinity[artist] = artist_affinity.get(artist, 0.0) + 2.0
            if genre:
                genre_affinity[genre] = genre_affinity.get(genre, 0.0) + 2.0

    if not artist_affinity and not genre_affinity:
        return list(tracks[:limit])

    top_artists = {
        name for name, _ in sorted(artist_affinity.items(), key=lambda x: -x[1])[:8]
    }
    top_genres = {
        name for name, _ in sorted(genre_affinity.items(), key=lambda x: -x[1])[:5]
    }

    scored: list[tuple[float, Track]] = []
    for track in tracks:
        artist = (track.artist or "").strip().casefold()
        genre = (track.genre or "").strip().casefold()
        score = 0.0
        if artist in top_artists:
            score += artist_affinity.get(artist, 0.0)
        if genre in top_genres:
            score += genre_affinity.get(genre, 0.0)
        if track.favorite:
            score += 1.5
        score += (track.rating or 0) * 0.5
        if score <= 0:
            continue
        if track.last_played_at is not None:
            score -= 4.0
        if not track.play_count:
            score += 0.5
        scored.append((score, track))

    scored.sort(key=lambda item: (-item[0], item[1].display_title.casefold()))
    return [track for _, track in scored[:limit]]


# --------------------------------------------------------------------------- #
# Playlists
# --------------------------------------------------------------------------- #
class PlaylistRepository:
    """Playlist persistence, including membership ordering."""

    def __init__(self, database: Database, tracks: TrackRepository) -> None:
        self._db = database
        self._tracks = tracks

    def _row_to_playlist(self, row: sqlite3.Row) -> Playlist:
        rules_json = row["rules_json"]
        return Playlist(
            id=int(row["id"]),
            name=row["name"],
            kind=PlaylistKind(row["kind"]),
            description=row["description"],
            parent_id=row["parent_id"],
            rules=SmartRuleSet.from_dict(json.loads(rules_json)) if rules_json else None,
            favorite=bool(row["favorite"]),
            source_url=row["source_url"],
            artwork_path=Path(row["artwork_path"]) if row["artwork_path"] else None,
            created_at=parse_datetime(row["created_at"]),
            updated_at=parse_datetime(row["updated_at"]),
        )

    async def create(self, playlist: Playlist) -> int:
        def _run() -> int:
            now = to_iso(_now())
            cursor = self._db.execute(
                "INSERT INTO playlists(name, kind, description, parent_id, rules_json, "
                "favorite, source_url, artwork_path, created_at, updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    playlist.name,
                    playlist.kind.value,
                    playlist.description,
                    playlist.parent_id,
                    json.dumps(playlist.rules.to_dict()) if playlist.rules else None,
                    int(playlist.favorite),
                    playlist.source_url,
                    str(playlist.artwork_path) if playlist.artwork_path else None,
                    now,
                    now,
                ),
            )
            playlist.id = int(cursor.lastrowid or 0)
            if playlist.tracks:
                self._replace_tracks_sync(playlist.id, playlist.tracks)
            return playlist.id

        return await self._db.run(_run)

    async def rename(self, playlist_id: int, name: str) -> bool:
        def _run() -> bool:
            cursor = self._db.execute(
                "UPDATE playlists SET name = ?, updated_at = ? WHERE id = ?",
                (name, to_iso(_now()), playlist_id),
            )
            return cursor.rowcount > 0

        return await self._db.run(_run)

    async def delete(self, playlist_id: int) -> bool:
        def _run() -> bool:
            cursor = self._db.execute("DELETE FROM playlists WHERE id = ?", (playlist_id,))
            return cursor.rowcount > 0

        return await self._db.run(_run)

    async def update_rules(self, playlist_id: int, rules: SmartRuleSet) -> None:
        await self._db.run(
            lambda: self._db.execute(
                "UPDATE playlists SET rules_json = ?, updated_at = ? WHERE id = ?",
                (json.dumps(rules.to_dict()), to_iso(_now()), playlist_id),
            )
        )

    async def set_favorite(self, playlist_id: int, favorite: bool) -> None:
        await self._db.run(
            lambda: self._db.execute(
                "UPDATE playlists SET favorite = ? WHERE id = ?", (int(favorite), playlist_id)
            )
        )

    async def get(self, playlist_id: int, *, with_tracks: bool = True) -> Playlist | None:
        def _run() -> Playlist | None:
            row = self._db.query_one("SELECT * FROM playlists WHERE id = ?", (playlist_id,))
            if row is None:
                return None
            playlist = self._row_to_playlist(row)
            if with_tracks and playlist.kind is PlaylistKind.STATIC:
                playlist.tracks = self._tracks_sync(playlist_id)
            playlist.refresh_totals()
            return playlist

        return await self._db.run(_run)

    async def get_by_name(self, name: str) -> Playlist | None:
        def _run() -> Playlist | None:
            row = self._db.query_one(
                "SELECT * FROM playlists WHERE name = ? COLLATE NOCASE", (name,)
            )
            if row is None:
                return None
            playlist = self._row_to_playlist(row)
            playlist.tracks = self._tracks_sync(int(row["id"]))
            playlist.refresh_totals()
            return playlist

        return await self._db.run(_run)

    async def all(self) -> list[Playlist]:
        """All playlists with denormalised counts, without loading tracks."""

        def _run() -> list[Playlist]:
            rows = self._db.query(
                """
                SELECT p.*,
                       (SELECT COUNT(*) FROM playlist_tracks pt WHERE pt.playlist_id = p.id)
                           AS track_count,
                       (SELECT COALESCE(SUM(t.duration), 0) FROM playlist_tracks pt
                            JOIN tracks t ON t.id = pt.track_id
                            WHERE pt.playlist_id = p.id) AS total_duration
                FROM playlists p
                ORDER BY p.kind, p.name COLLATE NOCASE
                """
            )
            playlists: list[Playlist] = []
            for row in rows:
                playlist = self._row_to_playlist(row)
                playlist.track_count = int(row["track_count"] or 0)
                playlist.total_duration = float(row["total_duration"] or 0.0)
                playlists.append(playlist)
            return playlists

        return await self._db.run(_run)

    def _tracks_sync(self, playlist_id: int) -> list[Track]:
        rows = self._db.query(
            "SELECT t.* FROM playlist_tracks pt JOIN tracks t ON t.id = pt.track_id "
            "WHERE pt.playlist_id = ? ORDER BY pt.position",
            (playlist_id,),
        )
        return [row_to_track(row) for row in rows]

    async def tracks(self, playlist_id: int) -> list[Track]:
        return await self._db.run(self._tracks_sync, playlist_id)

    def _replace_tracks_sync(self, playlist_id: int, tracks: Sequence[Track]) -> None:
        now = to_iso(_now())
        with self._db.transaction() as connection:
            connection.execute("DELETE FROM playlist_tracks WHERE playlist_id = ?", (playlist_id,))
            rows = []
            for position, track in enumerate(tracks):
                if track.id is None:
                    cursor = connection.execute(_UPSERT_SQL, track_to_params(track))
                    track.id = int(cursor.lastrowid or 0) or self._lookup_id(connection, track.uid)
                if track.id:
                    rows.append((playlist_id, track.id, position, now))
            if rows:
                connection.executemany(
                    "INSERT OR REPLACE INTO playlist_tracks"
                    "(playlist_id, track_id, position, added_at) VALUES(?,?,?,?)",
                    rows,
                )
            connection.execute(
                "UPDATE playlists SET updated_at = ? WHERE id = ?", (now, playlist_id)
            )

    @staticmethod
    def _lookup_id(connection: sqlite3.Connection, uid: str) -> int:
        row = connection.execute("SELECT id FROM tracks WHERE uid = ?", (uid,)).fetchone()
        return int(row[0]) if row else 0

    async def replace_tracks(self, playlist_id: int, tracks: Sequence[Track]) -> None:
        await self._db.run(self._replace_tracks_sync, playlist_id, list(tracks))

    async def add_tracks(self, playlist_id: int, tracks: Sequence[Track]) -> int:
        def _run() -> int:
            existing = self._tracks_sync(playlist_id)
            combined = [*existing, *tracks]
            self._replace_tracks_sync(playlist_id, combined)
            return len(tracks)

        return await self._db.run(_run)

    async def remove_track_at(self, playlist_id: int, position: int) -> bool:
        def _run() -> bool:
            tracks = self._tracks_sync(playlist_id)
            if not 0 <= position < len(tracks):
                return False
            del tracks[position]
            self._replace_tracks_sync(playlist_id, tracks)
            return True

        return await self._db.run(_run)

    async def duplicate(self, playlist_id: int, new_name: str) -> int | None:
        def _run() -> int | None:
            row = self._db.query_one("SELECT * FROM playlists WHERE id = ?", (playlist_id,))
            if row is None:
                return None
            now = to_iso(_now())
            cursor = self._db.execute(
                "INSERT INTO playlists(name, kind, description, parent_id, rules_json, "
                "favorite, source_url, artwork_path, created_at, updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    new_name,
                    row["kind"],
                    row["description"],
                    row["parent_id"],
                    row["rules_json"],
                    0,
                    row["source_url"],
                    row["artwork_path"],
                    now,
                    now,
                ),
            )
            new_id = int(cursor.lastrowid or 0)
            self._db.execute(
                "INSERT INTO playlist_tracks(playlist_id, track_id, position, added_at) "
                "SELECT ?, track_id, position, ? FROM playlist_tracks WHERE playlist_id = ?",
                (new_id, now, playlist_id),
            )
            return new_id

        return await self._db.run(_run)

    async def exists(self, name: str) -> bool:
        return await self._db.run(
            lambda: self._db.query_one(
                "SELECT 1 FROM playlists WHERE name = ? COLLATE NOCASE", (name,)
            )
            is not None
        )


# --------------------------------------------------------------------------- #
# Queue
# --------------------------------------------------------------------------- #
class QueueRepository:
    """Persists the playback queue between sessions."""

    STATE_KEY = "queue"

    def __init__(self, database: Database) -> None:
        self._db = database

    async def save(
        self,
        tracks: Sequence[Track],
        current_index: int,
        *,
        position: float = 0.0,
        shuffle_order: Sequence[int] | None = None,
    ) -> None:
        payload = {
            "tracks": [track.to_dict() for track in tracks],
            "current_index": current_index,
            "position": position,
            "shuffle_order": list(shuffle_order) if shuffle_order else None,
            "saved_at": to_iso(_now()),
        }
        await self._db.run(self._db.set_state, self.STATE_KEY, payload)

    async def load(self) -> tuple[list[Track], int, float, list[int] | None]:
        def _run() -> tuple[list[Track], int, float, list[int] | None]:
            payload = self._db.get_state(self.STATE_KEY) or {}
            raw_tracks = payload.get("tracks") or []
            tracks: list[Track] = []
            for item in raw_tracks:
                try:
                    tracks.append(Track.from_dict(item))
                except Exception:  # a single bad entry must not kill the restore
                    _log.debug("Skipping malformed queue entry")
            return (
                tracks,
                int(payload.get("current_index", -1)),
                float(payload.get("position", 0.0) or 0.0),
                payload.get("shuffle_order"),
            )

        return await self._db.run(_run)

    async def clear(self) -> None:
        await self._db.run(self._db.delete_state, self.STATE_KEY)


# --------------------------------------------------------------------------- #
# History & statistics
# --------------------------------------------------------------------------- #
class HistoryRepository:
    """Append-only log of listening events."""

    def __init__(self, database: Database) -> None:
        self._db = database

    async def record(
        self, track: Track, *, seconds: float, completed: bool, when: datetime | None = None
    ) -> None:
        stamp = to_iso(when or _now())

        def _run() -> None:
            self._db.execute(
                "INSERT INTO play_history"
                "(track_id, track_uid, title, artist, album, played_at, seconds, completed, source)"
                " VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    track.id,
                    track.uid,
                    track.display_title,
                    track.display_artist,
                    track.album,
                    stamp,
                    max(0.0, seconds),
                    int(completed),
                    track.source.value,
                ),
            )

        await self._db.run(_run)

    async def recent(self, limit: int = 50) -> list[Track]:
        """Recently played tracks, de-duplicated, newest first."""

        def _run() -> list[Track]:
            rows = self._db.query(
                """
                SELECT t.* FROM tracks t
                JOIN (
                    SELECT track_id, MAX(played_at) AS last
                    FROM play_history WHERE track_id IS NOT NULL
                    GROUP BY track_id
                ) h ON h.track_id = t.id
                ORDER BY h.last DESC LIMIT ?
                """,
                (limit,),
            )
            return [row_to_track(row) for row in rows]

        return await self._db.run(_run)

    async def events(self, limit: int = 400) -> list[dict[str, Any]]:
        """Raw recent listening events, newest first.

        Unlike :meth:`recent`, every play is returned — including remote
        (YouTube) plays that have no ``tracks`` row — so the recommendation
        engine can read the user's taste without a local library.
        """

        def _run() -> list[dict[str, Any]]:
            rows = self._db.query(
                "SELECT id, track_id, track_uid, title, artist, album, played_at,"
                " seconds, completed, source FROM play_history"
                " ORDER BY played_at DESC, id DESC LIMIT ?",
                (limit,),
            )
            return [dict(row) for row in rows]

        return await self._db.run(_run)

    async def prune(self, keep: int = 10_000) -> int:
        def _run() -> int:
            cursor = self._db.execute(
                "DELETE FROM play_history WHERE id NOT IN "
                "(SELECT id FROM play_history ORDER BY played_at DESC LIMIT ?)",
                (keep,),
            )
            return cursor.rowcount

        return await self._db.run(_run)

    async def clear(self) -> None:
        await self._db.run(lambda: self._db.execute("DELETE FROM play_history"))


class SearchHistoryRepository:
    """Append-only log of completed search queries."""

    #: Keep only this many rows; the newest win.
    MAX_ROWS = 300

    def __init__(self, database: Database) -> None:
        self._db = database

    async def record(self, query: str, *, scope: str = "all") -> None:
        cleaned = (query or "").strip()
        if not cleaned:
            return

        def _run() -> None:
            self._db.execute(
                "INSERT INTO search_history(query, scope, created_at) VALUES(?, ?, ?)",
                (cleaned, scope, to_iso(_now())),
            )
            self._db.execute(
                "DELETE FROM search_history WHERE id NOT IN "
                "(SELECT id FROM search_history ORDER BY created_at DESC, id DESC LIMIT ?)",
                (self.MAX_ROWS,),
            )

        await self._db.run(_run)

    async def recent_queries(self, limit: int = 100) -> list[str]:
        """Most recent distinct queries, newest first."""
        if limit <= 0:
            return []

        def _run() -> list[str]:
            rows = self._db.query(
                "SELECT query FROM search_history "
                "GROUP BY query COLLATE NOCASE ORDER BY MAX(created_at) DESC, MAX(id) DESC "
                "LIMIT ?",
                (limit,),
            )
            return [row["query"] for row in rows]

        return await self._db.run(_run)

    async def clear(self) -> None:
        await self._db.run(lambda: self._db.execute("DELETE FROM search_history"))


class StatsRepository:
    """Aggregations over :class:`HistoryRepository` data."""

    def __init__(self, database: Database) -> None:
        self._db = database

    async def compute(self, *, top: int = 10, activity_days: int = 60) -> ListeningStats:
        return await self._db.run(self._compute_sync, top, activity_days)

    def _compute_sync(self, top: int, activity_days: int) -> ListeningStats:
        totals = self._db.query_one(
            "SELECT COUNT(*) AS plays, COALESCE(SUM(seconds),0) AS seconds, "
            "COUNT(DISTINCT track_uid) AS tracks, COUNT(DISTINCT artist) AS artists, "
            "COUNT(DISTINCT album) AS albums, MIN(played_at) AS first, MAX(played_at) AS last "
            "FROM play_history"
        )
        stats = ListeningStats()
        if totals is not None:
            stats.total_plays = int(totals["plays"] or 0)
            stats.total_seconds = float(totals["seconds"] or 0.0)
            stats.unique_tracks = int(totals["tracks"] or 0)
            stats.unique_artists = int(totals["artists"] or 0)
            stats.unique_albums = int(totals["albums"] or 0)
            stats.first_play_at = parse_datetime(totals["first"])
            stats.last_play_at = parse_datetime(totals["last"])

        stats.top_tracks = [
            TrackStat(
                track_id=row["track_id"],
                title=row["title"],
                artist=row["artist"],
                album=row["album"],
                play_count=int(row["plays"]),
                total_seconds=float(row["seconds"] or 0.0),
                last_played_at=parse_datetime(row["last"]),
            )
            for row in self._db.query(
                "SELECT track_id, title, artist, album, COUNT(*) AS plays, "
                "SUM(seconds) AS seconds, MAX(played_at) AS last FROM play_history "
                "GROUP BY track_uid ORDER BY plays DESC, seconds DESC LIMIT ?",
                (top,),
            )
        ]

        stats.top_artists = [
            ArtistStat(
                name=row["artist"],
                play_count=int(row["plays"]),
                total_seconds=float(row["seconds"] or 0.0),
                track_count=int(row["tracks"]),
            )
            for row in self._db.query(
                "SELECT artist, COUNT(*) AS plays, SUM(seconds) AS seconds, "
                "COUNT(DISTINCT track_uid) AS tracks FROM play_history "
                "GROUP BY artist COLLATE NOCASE ORDER BY seconds DESC LIMIT ?",
                (top,),
            )
        ]

        stats.top_albums = [
            AlbumStat(
                name=row["album"],
                artist=row["artist"],
                play_count=int(row["plays"]),
                total_seconds=float(row["seconds"] or 0.0),
            )
            for row in self._db.query(
                "SELECT album, artist, COUNT(*) AS plays, SUM(seconds) AS seconds "
                "FROM play_history GROUP BY album COLLATE NOCASE, artist COLLATE NOCASE "
                "ORDER BY seconds DESC LIMIT ?",
                (top,),
            )
        ]

        today = _now().date()
        stats.today = self._period("Today", today, today)
        stats.week = self._period("This week", today - timedelta(days=today.weekday()), today)
        stats.month = self._period("This month", today.replace(day=1), today)
        stats.year = self._period("This year", today.replace(month=1, day=1), today)
        stats.daily_activity = self._daily(activity_days)
        return stats

    def _period(self, label: str, start: date, end: date) -> PeriodStat:
        row = self._db.query_one(
            "SELECT COUNT(*) AS plays, COALESCE(SUM(seconds),0) AS seconds, "
            "COUNT(DISTINCT track_uid) AS tracks, COUNT(DISTINCT artist) AS artists "
            "FROM play_history WHERE date(played_at) BETWEEN ? AND ?",
            (start.isoformat(), end.isoformat()),
        )
        return PeriodStat(
            label=label,
            start=start,
            end=end,
            play_count=int(row["plays"]) if row else 0,
            total_seconds=float(row["seconds"]) if row else 0.0,
            unique_tracks=int(row["tracks"]) if row else 0,
            unique_artists=int(row["artists"]) if row else 0,
        )

    def _daily(self, days: int) -> list[DailyPoint]:
        start = (_now() - timedelta(days=days)).date().isoformat()
        rows = self._db.query(
            "SELECT date(played_at) AS day, COALESCE(SUM(seconds),0) AS seconds, "
            "COUNT(*) AS plays FROM play_history WHERE date(played_at) >= ? "
            "GROUP BY day ORDER BY day",
            (start,),
        )
        points: list[DailyPoint] = []
        for row in rows:
            try:
                day = date.fromisoformat(row["day"])
            except (TypeError, ValueError):
                continue
            points.append(DailyPoint(day=day, seconds=float(row["seconds"]), plays=int(row["plays"])))
        return points


# --------------------------------------------------------------------------- #
# Cache
# --------------------------------------------------------------------------- #
class CacheRepository:
    """Key/value cache with TTLs, stored in SQLite for durability."""

    def __init__(self, database: Database) -> None:
        self._db = database

    async def get(self, namespace: str, key: str) -> Any | None:
        def _run() -> Any | None:
            full_key = f"{namespace}:{key}"
            row = self._db.query_one(
                "SELECT value, expires_at FROM cache WHERE key = ?", (full_key,)
            )
            if row is None:
                return None
            expires_at = row["expires_at"]
            if expires_at is not None and expires_at < _timestamp():
                self._db.execute("DELETE FROM cache WHERE key = ?", (full_key,))
                return None
            self._db.execute("UPDATE cache SET hits = hits + 1 WHERE key = ?", (full_key,))
            try:
                return json.loads(row["value"])
            except (TypeError, ValueError):
                return None

        return await self._db.run(_run)

    async def set(self, namespace: str, key: str, value: Any, *, ttl: float | None) -> None:
        def _run() -> None:
            payload = json.dumps(value, ensure_ascii=False, default=str)
            now = _timestamp()
            self._db.execute(
                "INSERT INTO cache(key, namespace, value, created_at, expires_at, hits, size) "
                "VALUES(?,?,?,?,?,0,?) ON CONFLICT(key) DO UPDATE SET "
                "value = excluded.value, created_at = excluded.created_at, "
                "expires_at = excluded.expires_at, size = excluded.size",
                (
                    f"{namespace}:{key}",
                    namespace,
                    payload,
                    now,
                    now + ttl if ttl else None,
                    len(payload),
                ),
            )

        await self._db.run(_run)

    async def delete(self, namespace: str, key: str) -> None:
        await self._db.run(
            lambda: self._db.execute("DELETE FROM cache WHERE key = ?", (f"{namespace}:{key}",))
        )

    async def clear_namespace(self, namespace: str) -> int:
        def _run() -> int:
            cursor = self._db.execute("DELETE FROM cache WHERE namespace = ?", (namespace,))
            return cursor.rowcount

        return await self._db.run(_run)

    async def purge_expired(self) -> int:
        def _run() -> int:
            cursor = self._db.execute(
                "DELETE FROM cache WHERE expires_at IS NOT NULL AND expires_at < ?",
                (_timestamp(),),
            )
            return cursor.rowcount

        return await self._db.run(_run)

    async def enforce_size(self, max_bytes: int) -> int:
        """Evict least-recently-useful entries until under ``max_bytes``."""

        def _run() -> int:
            total = int(self._db.scalar("SELECT COALESCE(SUM(size),0) FROM cache", default=0))
            if total <= max_bytes:
                return 0
            removed = 0
            rows = self._db.query(
                "SELECT key, size FROM cache ORDER BY hits ASC, created_at ASC"
            )
            for row in rows:
                if total <= max_bytes:
                    break
                self._db.execute("DELETE FROM cache WHERE key = ?", (row["key"],))
                total -= int(row["size"] or 0)
                removed += 1
            return removed

        return await self._db.run(_run)

    async def statistics(self) -> dict[str, Any]:
        def _run() -> dict[str, Any]:
            row = self._db.query_one(
                "SELECT COUNT(*) AS entries, COALESCE(SUM(size),0) AS bytes, "
                "COALESCE(SUM(hits),0) AS hits FROM cache"
            )
            return {
                "entries": int(row["entries"]) if row else 0,
                "bytes": int(row["bytes"]) if row else 0,
                "hits": int(row["hits"]) if row else 0,
            }

        return await self._db.run(_run)


class DownloadRepository:
    """Download history, so completed jobs survive a restart."""

    def __init__(self, database: Database) -> None:
        self._db = database

    async def upsert(
        self,
        download_id: str,
        *,
        url: str,
        title: str,
        artist: str | None,
        fmt: str,
        state: DownloadState,
        path: Path | None = None,
        error: str | None = None,
        total_bytes: int | None = None,
    ) -> None:
        def _run() -> None:
            now = to_iso(_now())
            self._db.execute(
                "INSERT INTO downloads(id, url, title, artist, format, state, path, error, "
                "total_bytes, created_at, finished_at) VALUES(?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET state = excluded.state, path = excluded.path, "
                "error = excluded.error, total_bytes = excluded.total_bytes, "
                "finished_at = excluded.finished_at",
                (
                    download_id,
                    url,
                    title,
                    artist,
                    fmt,
                    state.value,
                    str(path) if path else None,
                    error,
                    total_bytes,
                    now,
                    now if state.is_terminal else None,
                ),
            )

        await self._db.run(_run)

    async def history(self, limit: int = 100) -> list[dict[str, Any]]:
        def _run() -> list[dict[str, Any]]:
            rows = self._db.query(
                "SELECT * FROM downloads ORDER BY created_at DESC LIMIT ?", (limit,)
            )
            return [dict(row) for row in rows]

        return await self._db.run(_run)

    async def clear_completed(self) -> int:
        def _run() -> int:
            cursor = self._db.execute(
                "DELETE FROM downloads WHERE state IN ('completed','cancelled','failed')"
            )
            return cursor.rowcount

        return await self._db.run(_run)


def new_download_id() -> str:
    return uuid.uuid4().hex[:12]


def _timestamp() -> float:
    return _now().timestamp()


def normalized(value: str) -> str:
    """Exposed for repositories in plugins that need identical normalisation."""
    return normalize_for_search(value)
