"""Schema definition and forward-only migrations.

Each migration is an ``(version, statements)`` pair applied inside a single
transaction.  ``user_version`` in the SQLite header records progress, so
upgrades are idempotent and crash-safe.
"""

from __future__ import annotations

from typing import Final

SCHEMA_VERSION: Final[int] = 4

_V1: Final[tuple[str, ...]] = (
    """
    CREATE TABLE IF NOT EXISTS tracks (
        id                  INTEGER PRIMARY KEY AUTOINCREMENT,
        uid                 TEXT    NOT NULL UNIQUE,
        source              TEXT    NOT NULL DEFAULT 'local',
        path                TEXT    UNIQUE,
        remote_id           TEXT,
        url                 TEXT,
        title               TEXT    NOT NULL DEFAULT 'Unknown Title',
        artist              TEXT    NOT NULL DEFAULT 'Unknown Artist',
        album               TEXT    NOT NULL DEFAULT 'Unknown Album',
        album_artist        TEXT,
        genre               TEXT,
        year                INTEGER,
        track_number        INTEGER,
        track_total         INTEGER,
        disc_number         INTEGER,
        disc_total          INTEGER,
        composer            TEXT,
        comment             TEXT,
        duration            REAL,
        bitrate             INTEGER,
        sample_rate         INTEGER,
        channels            INTEGER,
        codec               TEXT,
        bit_depth           INTEGER,
        file_size           INTEGER,
        lossless            INTEGER NOT NULL DEFAULT 0,
        uploader            TEXT,
        uploader_id         TEXT,
        upload_date         TEXT,
        view_count          INTEGER,
        thumbnail_url       TEXT,
        is_live             INTEGER NOT NULL DEFAULT 0,
        play_count          INTEGER NOT NULL DEFAULT 0,
        skip_count          INTEGER NOT NULL DEFAULT 0,
        rating              INTEGER NOT NULL DEFAULT 0,
        favorite            INTEGER NOT NULL DEFAULT 0,
        added_at            TEXT,
        last_played_at      TEXT,
        modified_at         TEXT,
        file_mtime          REAL,
        artwork_path        TEXT,
        has_embedded_artwork INTEGER NOT NULL DEFAULT 0,
        lyrics_path         TEXT,
        bookmark            REAL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_tracks_artist ON tracks(artist COLLATE NOCASE)",
    "CREATE INDEX IF NOT EXISTS idx_tracks_album ON tracks(album COLLATE NOCASE)",
    "CREATE INDEX IF NOT EXISTS idx_tracks_title ON tracks(title COLLATE NOCASE)",
    "CREATE INDEX IF NOT EXISTS idx_tracks_favorite ON tracks(favorite)",
    "CREATE INDEX IF NOT EXISTS idx_tracks_added ON tracks(added_at)",
    "CREATE INDEX IF NOT EXISTS idx_tracks_played ON tracks(last_played_at)",
    "CREATE INDEX IF NOT EXISTS idx_tracks_source ON tracks(source)",
    """
    CREATE TABLE IF NOT EXISTS playlists (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        name           TEXT    NOT NULL,
        kind           TEXT    NOT NULL DEFAULT 'static',
        description    TEXT,
        parent_id      INTEGER REFERENCES playlists(id) ON DELETE SET NULL,
        rules_json     TEXT,
        favorite       INTEGER NOT NULL DEFAULT 0,
        source_url     TEXT,
        artwork_path   TEXT,
        created_at     TEXT,
        updated_at     TEXT,
        UNIQUE(name, parent_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS playlist_tracks (
        playlist_id INTEGER NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
        track_id    INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,
        position    INTEGER NOT NULL,
        added_at    TEXT,
        PRIMARY KEY (playlist_id, position)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_pl_tracks_track ON playlist_tracks(track_id)",
    """
    CREATE TABLE IF NOT EXISTS play_history (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        track_id      INTEGER REFERENCES tracks(id) ON DELETE SET NULL,
        track_uid     TEXT    NOT NULL,
        title         TEXT    NOT NULL,
        artist        TEXT    NOT NULL,
        album         TEXT    NOT NULL,
        played_at     TEXT    NOT NULL,
        seconds       REAL    NOT NULL DEFAULT 0,
        completed     INTEGER NOT NULL DEFAULT 0,
        source        TEXT    NOT NULL DEFAULT 'local'
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_history_played ON play_history(played_at)",
    "CREATE INDEX IF NOT EXISTS idx_history_track ON play_history(track_id)",
    "CREATE INDEX IF NOT EXISTS idx_history_artist ON play_history(artist COLLATE NOCASE)",
    """
    CREATE TABLE IF NOT EXISTS app_state (
        key        TEXT PRIMARY KEY,
        value      TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS cache (
        key        TEXT PRIMARY KEY,
        namespace  TEXT NOT NULL,
        value      TEXT NOT NULL,
        created_at REAL NOT NULL,
        expires_at REAL,
        hits       INTEGER NOT NULL DEFAULT 0,
        size       INTEGER NOT NULL DEFAULT 0
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_cache_ns ON cache(namespace)",
    "CREATE INDEX IF NOT EXISTS idx_cache_expiry ON cache(expires_at)",
    """
    CREATE TABLE IF NOT EXISTS downloads (
        id           TEXT PRIMARY KEY,
        url          TEXT NOT NULL,
        title        TEXT NOT NULL,
        artist       TEXT,
        format       TEXT NOT NULL,
        state        TEXT NOT NULL,
        path         TEXT,
        error        TEXT,
        total_bytes  INTEGER,
        created_at   TEXT NOT NULL,
        finished_at  TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_downloads_state ON downloads(state)",
)

_V2: Final[tuple[str, ...]] = (
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS tracks_fts USING fts5(
        title, artist, album, album_artist, genre, uploader,
        content='tracks',
        content_rowid='id',
        tokenize='unicode61 remove_diacritics 2'
    )
    """,
    """
    CREATE TRIGGER IF NOT EXISTS tracks_fts_insert AFTER INSERT ON tracks BEGIN
        INSERT INTO tracks_fts(rowid, title, artist, album, album_artist, genre, uploader)
        VALUES (new.id, new.title, new.artist, new.album,
                COALESCE(new.album_artist, ''), COALESCE(new.genre, ''),
                COALESCE(new.uploader, ''));
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS tracks_fts_delete AFTER DELETE ON tracks BEGIN
        INSERT INTO tracks_fts(tracks_fts, rowid, title, artist, album, album_artist, genre, uploader)
        VALUES ('delete', old.id, old.title, old.artist, old.album,
                COALESCE(old.album_artist, ''), COALESCE(old.genre, ''),
                COALESCE(old.uploader, ''));
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS tracks_fts_update AFTER UPDATE ON tracks BEGIN
        INSERT INTO tracks_fts(tracks_fts, rowid, title, artist, album, album_artist, genre, uploader)
        VALUES ('delete', old.id, old.title, old.artist, old.album,
                COALESCE(old.album_artist, ''), COALESCE(old.genre, ''),
                COALESCE(old.uploader, ''));
        INSERT INTO tracks_fts(rowid, title, artist, album, album_artist, genre, uploader)
        VALUES (new.id, new.title, new.artist, new.album,
                COALESCE(new.album_artist, ''), COALESCE(new.genre, ''),
                COALESCE(new.uploader, ''));
    END
    """,
)

_V3: Final[tuple[str, ...]] = (
    """
    CREATE TABLE IF NOT EXISTS favorites (
        kind       TEXT NOT NULL,
        value      TEXT NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY (kind, value)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS bookmarks (
        track_uid  TEXT NOT NULL,
        position   REAL NOT NULL,
        label      TEXT,
        created_at TEXT NOT NULL,
        PRIMARY KEY (track_uid, position)
    )
    """,
)

_V4: Final[tuple[str, ...]] = (
    """
    CREATE TABLE IF NOT EXISTS search_history (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        query      TEXT NOT NULL,
        scope      TEXT NOT NULL DEFAULT 'all',
        created_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_search_history_created ON search_history(created_at)",
)

MIGRATIONS: Final[tuple[tuple[int, tuple[str, ...]], ...]] = (
    (1, _V1),
    (2, _V2),
    (3, _V3),
    (4, _V4),
)

PRAGMAS: Final[tuple[str, ...]] = (
    "PRAGMA journal_mode = WAL",
    "PRAGMA synchronous = NORMAL",
    "PRAGMA foreign_keys = ON",
    "PRAGMA temp_store = MEMORY",
    "PRAGMA cache_size = -32000",
    "PRAGMA busy_timeout = 5000",
    "PRAGMA mmap_size = 268435456",
)
