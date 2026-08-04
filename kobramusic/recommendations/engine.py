"""Taste-based "Suggested for you" engine.

Turns the user's listening habits into a diverse list of YouTube results.
Unlike the old heuristic (echo the top genre / artist), it mixes five
weighted signals and applies playlist-style constraints so the section
feels curated rather than repetitive:

* listening history  45%
* favourites         25%
* recently played    15%
* search history     10%
* trending            5%

A single canonical song identity collapses upload variants of the same
track (slowed, speed up, lofi, nightcore, remix, reverb, acoustic, ...),
a per-artist cap stops one artist from filling the section, and a cooldown
keeps recently-shown songs from repeating on the next refresh.  Songs the
user has already played are pushed out of the "familiar" half, leaving
room for discovery.
"""

from __future__ import annotations

import asyncio
import math
import time
from collections import defaultdict
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from kobramusic.config.schema import Config
from kobramusic.database.connection import parse_datetime
from kobramusic.library.service import LibraryService
from kobramusic.models.enums import SearchScope
from kobramusic.models.search import SearchResult
from kobramusic.models.track import Track
from kobramusic.utils.logging import get_logger
from kobramusic.utils.text import canonical_song_key
from kobramusic.youtube.client import YouTubeClient

if TYPE_CHECKING:
    from kobramusic.database.connection import Database
    from kobramusic.database.repositories import HistoryRepository, SearchHistoryRepository

_log = get_logger("recommendations.engine")

_MAX_EVENTS: int = 400
_RECENCY_HALF_LIFE_DAYS: float = 21.0
_ARTIST_CAP: int = 2
_DISCOVERY_SHARE: float = 0.3
_COOLDOWN_KEY: str = "recommendations:cooldown"
_COOLDOWN_SECONDS: float = 3600.0
_MAX_SHOWN_KEYS: int = 24
_RECENT_HEARD: int = 30

#: Weights for each signal, from the product spec.
_LISTENING_WEIGHT: float = 0.45
_FAVOURITE_WEIGHT: float = 0.25
_RECENT_WEIGHT: float = 0.15
_SEARCH_WEIGHT: float = 0.10
_TRENDING_WEIGHT: float = 0.05

_FAVOURITE_BOOST: float = 2.5

_SEED_STOPWORDS: frozenset[str] = frozenset(
    {
        "the", "a", "an", "and", "or", "of", "for", "to", "in", "on", "with",
        "me", "my", "you", "your", "we", "us", "it", "is", "are", "be", "at",
        "feat", "ft", "mix", "part", "vol", "version",
    }
)


@dataclass(slots=True)
class _Seed:
    """One YouTube query plus the signal weight that produced it."""

    query: str
    kind: str  # "familiar" or "discovery"
    weight: float


@dataclass(slots=True)
class _Affinities:
    """Aggregated taste derived from every available signal."""

    artists: dict[str, float] = field(default_factory=dict)
    genres: dict[str, float] = field(default_factory=dict)
    tokens: dict[str, float] = field(default_factory=dict)
    recent_keys: list[str] = field(default_factory=list)
    heard_keys: set[str] = field(default_factory=set)
    favorite_keys: set[str] = field(default_factory=set)
    favorite_artists: set[str] = field(default_factory=set)
    recent_artists: set[str] = field(default_factory=set)
    song_artist: dict[str, str] = field(default_factory=dict)


class RecommendationEngine:
    """Computes the "Suggested for you" list from weighted signals."""

    def __init__(
        self,
        *,
        library: LibraryService,
        youtube: YouTubeClient,
        play_history: HistoryRepository | None,
        search_history: SearchHistoryRepository | None,
        config: Config,
        database: Database | None = None,
    ) -> None:
        self._library = library
        self._youtube = youtube
        self._play_history = play_history
        self._search_history = search_history
        self._config = config
        self._database = database
        self._shown: list[tuple[str, float]] = []
        self._shown_keys: set[str] = set()
        self._loaded = False

    # ------------------------------------------------------------------ api --
    async def suggest(self, *, limit: int = 8) -> list[SearchResult]:
        """Internet recommendations driven by the user's listening taste."""
        if limit <= 0 or not self._config.youtube.enabled:
            return []
        await self._load_cooldown()

        events = await self._events()
        favorites = await self._favorites()
        most_played, recent_local = await self._local_signals()
        affinities = self._build_affinities(events, favorites, most_played, recent_local)

        queries = await self._recent_queries()
        seeds = self._seed_specs(affinities)
        if seeds and queries:
            seeds.extend(_Seed(q, "discovery", _SEARCH_WEIGHT) for q in queries[:2])
        if not seeds and queries:
            seeds = [_Seed(q, "discovery", _SEARCH_WEIGHT) for q in queries[:3]]
        if not seeds:
            return []

        per_seed = max(2, min(6, limit))
        buckets: list[tuple[float, str, list[SearchResult]]] = []
        outcomes = await asyncio.gather(
            *(self._search_seed(seed.query, per_seed) for seed in seeds),
            return_exceptions=True,
        )
        for seed, outcome in zip(seeds, outcomes, strict=False):
            if isinstance(outcome, BaseException):
                continue
            if outcome:
                buckets.append((seed.weight, seed.kind, outcome))

        with suppress(Exception):  # pragma: no cover - network hiccup
            if hasattr(self._youtube, "trending"):
                trending = await self._youtube.trending(limit=limit)
                if trending:
                    buckets.append((_TRENDING_WEIGHT, "discovery", trending))

        results = self._assemble(buckets, limit, affinities)
        await self._remember_shown(results)
        return results

    # ------------------------------------------------------------- signals --
    async def _events(self) -> list[dict[str, Any]]:
        if self._play_history is None:
            return []
        with suppress(Exception):  # pragma: no cover - database hiccup
            return await self._play_history.events(limit=_MAX_EVENTS)
        return []

    async def _favorites(self) -> list[Track]:
        with suppress(Exception):  # pragma: no cover - library hiccup
            return await self._library.favorites()
        return []

    async def _local_signals(self) -> tuple[list[Track], list[Track]]:
        most: list[Track] = []
        recent: list[Track] = []
        with suppress(Exception):  # pragma: no cover - library hiccup
            most = await self._library.most_played(limit=50)
        with suppress(Exception):  # pragma: no cover - library hiccup
            recent = await self._library.recently_played(limit=50)
        return most, recent

    async def _recent_queries(self) -> list[str]:
        if self._search_history is None:
            return []
        with suppress(Exception):  # pragma: no cover - database hiccup
            return await self._search_history.recent_queries(limit=10)
        return []

    # ---------------------------------------------------------- affinities --
    def _build_affinities(
        self,
        events: list[dict[str, Any]],
        favorites: list[Track],
        most_played: list[Track],
        recent_local: list[Track],
    ) -> _Affinities:
        artists: defaultdict[str, float] = defaultdict(float)
        genres: defaultdict[str, float] = defaultdict(float)
        tokens: defaultdict[str, float] = defaultdict(float)
        song_artist: dict[str, str] = {}
        heard_keys: set[str] = set()
        recent_keys: list[str] = []
        seen_recent: set[str] = set()
        favorite_keys: set[str] = set()
        favorite_artists: set[str] = set()

        def add_tokens(key: str, weight: float) -> None:
            for token in key.split():
                if len(token) >= 3 and token not in _SEED_STOPWORDS:
                    tokens[token] += weight

        for event in events:
            title = (event.get("title") or "").strip()
            artist = (event.get("artist") or "").strip() or "Unknown Artist"
            key = canonical_song_key(title)
            if not key:
                continue
            weight = self._event_weight(event)
            if artist.casefold() != "unknown artist":
                artists[artist] += weight
            add_tokens(key, weight)
            song_artist.setdefault(key, artist)
            heard_keys.add(key)
            if key not in seen_recent:
                seen_recent.add(key)
                recent_keys.append(key)

        for track in favorites:
            artist = (track.artist or "").strip()
            genre = (track.genre or "").strip()
            key = canonical_song_key(track.display_title or track.title)
            if artist:
                favorite_artists.add(artist)
                if artist.casefold() != "unknown artist":
                    artists[artist] += _FAVOURITE_BOOST
            if genre:
                genres[genre] += _FAVOURITE_BOOST
            if key:
                favorite_keys.add(key)
                song_artist.setdefault(key, artist)
                add_tokens(key, 0.5)

        for track in most_played:
            weight = 1.0 + min(track.play_count or 0, 50) * 0.1
            self._accumulate_track(track, weight, artists, genres, tokens, song_artist)

        for track in recent_local:
            weight = 0.75
            self._accumulate_track(track, weight, artists, genres, tokens, song_artist)
            key = canonical_song_key(track.display_title or track.title)
            if key and key not in seen_recent:
                seen_recent.add(key)
                recent_keys.append(key)

        recent_keys = recent_keys[:_RECENT_HEARD]
        for key in recent_keys:
            heard_keys.add(key)

        recent_artists = {
            song_artist[key].casefold()
            for key in recent_keys
            if song_artist.get(key)
        }

        return _Affinities(
            artists=dict(artists),
            genres=dict(genres),
            tokens=dict(tokens),
            recent_keys=recent_keys,
            heard_keys=heard_keys,
            favorite_keys=favorite_keys,
            favorite_artists=favorite_artists,
            recent_artists=recent_artists,
            song_artist=song_artist,
        )

    @staticmethod
    def _accumulate_track(
        track: Track,
        weight: float,
        artists: defaultdict[str, float],
        genres: defaultdict[str, float],
        tokens: defaultdict[str, float],
        song_artist: dict[str, str],
    ) -> None:
        artist = (track.artist or "").strip()
        genre = (track.genre or "").strip()
        key = canonical_song_key(track.display_title or track.title)
        if artist and artist.casefold() != "unknown artist":
            artists[artist] += weight
        if genre:
            genres[genre] += weight
        if key:
            song_artist.setdefault(key, artist)
            for token in key.split():
                if len(token) >= 3 and token not in _SEED_STOPWORDS:
                    tokens[token] += weight

    @staticmethod
    def _event_weight(event: dict[str, Any]) -> float:
        completed = bool(event.get("completed"))
        age_days = 0.0
        stamp = parse_datetime(event.get("played_at"))
        if stamp is not None:
            try:
                age_days = (datetime.now(UTC) - stamp).total_seconds() / 86_400.0
            except TypeError:  # pragma: no cover - naive/aware mix
                age_days = 0.0
        recency = math.exp(-max(0.0, age_days) / _RECENCY_HALF_LIFE_DAYS)
        return recency * (2.0 if completed else 1.0)

    # ---------------------------------------------------------------- seeds --
    def _seed_specs(self, aff: _Affinities) -> list[_Seed]:
        artists = sorted(aff.artists, key=lambda a: -aff.artists[a])
        genres = sorted(aff.genres, key=lambda g: -aff.genres[g])
        tokens = sorted(
            (t for t in aff.tokens if len(t) >= 3),
            key=lambda t: -aff.tokens[t],
        )[:4]

        seeds: list[_Seed] = []
        seen: set[str] = set()

        def add(name: str, kind: str, weight: float) -> None:
            lowered = name.casefold()
            if not name or lowered in seen:
                return
            seen.add(lowered)
            seeds.append(_Seed(name, kind, weight))

        for index in range(max(len(genres), len(artists))):
            if index < len(genres):
                add(genres[index], "familiar", _LISTENING_WEIGHT * aff.genres[genres[index]])
            if index < len(artists):
                add(artists[index], "familiar", self._artist_seed_weight(aff, artists[index]))
        for token in tokens:
            add(token, "familiar", _LISTENING_WEIGHT * aff.tokens[token])
        return seeds[:6]

    def _artist_seed_weight(self, aff: _Affinities, artist: str) -> float:
        weight = _LISTENING_WEIGHT * aff.artists.get(artist, 0.0)
        if artist in aff.favorite_artists:
            weight += _FAVOURITE_WEIGHT
        if artist.casefold() in aff.recent_artists:
            weight += _RECENT_WEIGHT
        return weight

    async def _search_seed(self, query: str, per_seed: int) -> list[SearchResult]:
        try:
            return await self._youtube.search(
                query, limit=per_seed, scope=SearchScope.YOUTUBE
            )
        except Exception as exc:  # pragma: no cover - network hiccup
            _log.debug("Suggestion seed %r failed: %s", query, exc)
            return []

    # ------------------------------------------------------------ assemble --
    def _assemble(
        self,
        buckets: list[tuple[float, str, list[SearchResult]]],
        limit: int,
        aff: _Affinities,
    ) -> list[SearchResult]:
        buckets = [b for b in buckets if b[2]]
        if not buckets:
            return []
        buckets.sort(key=lambda b: -b[0])

        has_discovery = any(kind == "discovery" for _, kind, _ in buckets)
        discovery_quota = (
            max(1, round(limit * _DISCOVERY_SHARE)) if has_discovery else 0
        )
        quotas = {
            "familiar": max(0, limit - discovery_quota),
            "discovery": discovery_quota,
        }
        used = {"familiar": 0, "discovery": 0}
        pointers = [0] * len(buckets)

        seen_ids: set[str] = set()
        seen_keys: set[str] = set()
        artist_counts: defaultdict[str, int] = defaultdict(int)
        results: list[SearchResult] = []

        def accept(result: SearchResult, *, relaxed: bool) -> bool:
            if result.identifier in seen_ids:
                return False
            key = canonical_song_key(result.title)
            if key and key in seen_keys:
                return False
            if not relaxed and key and (key in aff.heard_keys or key in self._shown_keys):
                return False
            uploader = (result.uploader or "").strip()
            return not uploader or artist_counts[uploader] < _ARTIST_CAP

        def commit(result: SearchResult) -> None:
            seen_ids.add(result.identifier)
            key = canonical_song_key(result.title)
            if key:
                seen_keys.add(key)
            uploader = (result.uploader or "").strip()
            if uploader:
                artist_counts[uploader] += 1

        # First pass respects cooldown and the heard set; the second relaxes
        # both so a sparse library never leaves the section empty.
        cursor = 0
        for relaxed in (False, True):
            while len(results) < limit:
                chosen = self._next_bucket(buckets, pointers, used, quotas, cursor)
                if chosen < 0:
                    break
                cursor = (chosen + 1) % len(buckets)
                _weight, kind, bucket = buckets[chosen]
                result = bucket[pointers[chosen]]
                pointers[chosen] += 1
                if not accept(result, relaxed=relaxed):
                    continue
                commit(result)
                results.append(result)
                used[kind] += 1

        return results

    @staticmethod
    def _next_bucket(
        buckets: list[tuple[float, str, list[SearchResult]]],
        pointers: list[int],
        used: dict[str, int],
        quotas: dict[str, int],
        cursor: int,
    ) -> int:
        total = len(buckets)
        for step in range(total):
            index = (cursor + step) % total
            _weight, kind, bucket = buckets[index]
            if pointers[index] < len(bucket) and used[kind] < quotas[kind]:
                return index
        for step in range(total):
            index = (cursor + step) % total
            if pointers[index] < len(buckets[index][2]):
                return index
        return -1

    # ------------------------------------------------------------- cooldown --
    async def _load_cooldown(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        if self._database is None:
            return
        try:
            payload = await self._database.run(self._database.get_state, _COOLDOWN_KEY) or {}
        except Exception:  # pragma: no cover - database hiccup
            return
        now = time.time()
        fresh: list[tuple[str, float]] = []
        for item in payload.get("shown") or []:
            stamp = item.get("t")
            key = item.get("key", "")
            if isinstance(stamp, (int, float)) and now - stamp < _COOLDOWN_SECONDS:
                fresh.append((key, float(stamp)))
        self._shown = fresh[-_MAX_SHOWN_KEYS:]
        self._shown_keys = {key for key, _ in self._shown}

    async def _remember_shown(self, results: list[SearchResult]) -> None:
        now = time.time()
        for result in results:
            key = canonical_song_key(result.title)
            if key:
                self._shown.append((key, now))
        self._shown = self._shown[-_MAX_SHOWN_KEYS:]
        self._shown_keys = {key for key, _ in self._shown}
        if self._database is None:
            return
        payload = {"shown": [{"key": key, "t": stamp} for key, stamp in self._shown]}
        with suppress(Exception):  # pragma: no cover - database hiccup
            await self._database.run(self._database.set_state, _COOLDOWN_KEY, payload)
