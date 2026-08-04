"""Playlist models, including smart-playlist rule evaluation.

A playlist is either *static* (an ordered list of track ids) or *smart* (a rule
set evaluated against the library on demand).  Both are exposed through the
same interface so the UI can treat them interchangeably.
"""

from __future__ import annotations

import operator
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import StrEnum, unique
from typing import Any

from kobramusic.models.enums import SortDirection, SortField
from kobramusic.models.track import Track
from kobramusic.utils.text import format_duration_long, normalize_for_search


@unique
class PlaylistKind(StrEnum):
    STATIC = "static"
    SMART = "smart"
    FOLDER = "folder"

    @property
    def icon(self) -> str:
        return {"static": "≡", "smart": "✦", "folder": "🗀"}[self.value]


@unique
class RuleField(StrEnum):
    TITLE = "title"
    ARTIST = "artist"
    ALBUM = "album"
    ALBUM_ARTIST = "album_artist"
    GENRE = "genre"
    YEAR = "year"
    DURATION = "duration"
    PLAY_COUNT = "play_count"
    RATING = "rating"
    FAVORITE = "favorite"
    SOURCE = "source"
    ADDED_AT = "added_at"
    LAST_PLAYED_AT = "last_played_at"
    BITRATE = "bitrate"
    PATH = "path"

    @property
    def is_numeric(self) -> bool:
        return self in {
            RuleField.YEAR,
            RuleField.DURATION,
            RuleField.PLAY_COUNT,
            RuleField.RATING,
            RuleField.BITRATE,
        }

    @property
    def is_temporal(self) -> bool:
        return self in {RuleField.ADDED_AT, RuleField.LAST_PLAYED_AT}

    @property
    def is_boolean(self) -> bool:
        return self is RuleField.FAVORITE


@unique
class RuleOperator(StrEnum):
    EQUALS = "equals"
    NOT_EQUALS = "not_equals"
    CONTAINS = "contains"
    NOT_CONTAINS = "not_contains"
    STARTS_WITH = "starts_with"
    ENDS_WITH = "ends_with"
    GREATER_THAN = "greater_than"
    LESS_THAN = "less_than"
    BETWEEN = "between"
    IN_LAST_DAYS = "in_last_days"
    NOT_IN_LAST_DAYS = "not_in_last_days"
    IS_TRUE = "is_true"
    IS_FALSE = "is_false"

    @property
    def label(self) -> str:
        return self.value.replace("_", " ")


@dataclass(slots=True)
class SmartRule:
    """A single predicate evaluated against a :class:`Track`."""

    field: RuleField
    operator: RuleOperator
    value: Any = None
    value2: Any = None  # upper bound for BETWEEN

    def matches(self, track: Track, *, now: datetime | None = None) -> bool:
        actual = self._extract(track)
        reference = now or datetime.now(tz=timezone.utc)

        match self.operator:
            case RuleOperator.IS_TRUE:
                return bool(actual)
            case RuleOperator.IS_FALSE:
                return not bool(actual)
            case RuleOperator.IN_LAST_DAYS | RuleOperator.NOT_IN_LAST_DAYS:
                inside = self._within_days(actual, reference)
                return inside if self.operator is RuleOperator.IN_LAST_DAYS else not inside

        if self.field.is_numeric:
            return self._compare_numeric(actual)
        return self._compare_text(actual)

    # ------------------------------------------------------------ internals --
    def _extract(self, track: Track) -> Any:
        match self.field:
            case RuleField.BITRATE:
                return track.metadata.bitrate
            case RuleField.ALBUM_ARTIST:
                return track.effective_album_artist
            case RuleField.SOURCE:
                return track.source.value
            case RuleField.PATH:
                return str(track.path or track.url or "")
            case _:
                return getattr(track, self.field.value, None)

    def _within_days(self, actual: Any, reference: datetime) -> bool:
        if not isinstance(actual, datetime):
            return False
        try:
            days = float(self.value)
        except (TypeError, ValueError):
            return False
        moment = actual if actual.tzinfo else actual.replace(tzinfo=timezone.utc)
        return moment >= reference - timedelta(days=days)

    def _compare_numeric(self, actual: Any) -> bool:
        try:
            left = float(actual) if actual is not None else None
        except (TypeError, ValueError):
            return False
        if left is None:
            return self.operator is RuleOperator.NOT_EQUALS
        try:
            right = float(self.value)
        except (TypeError, ValueError):
            return False

        comparators: dict[RuleOperator, Callable[[float, float], bool]] = {
            RuleOperator.EQUALS: operator.eq,
            RuleOperator.NOT_EQUALS: operator.ne,
            RuleOperator.GREATER_THAN: operator.gt,
            RuleOperator.LESS_THAN: operator.lt,
        }
        if self.operator is RuleOperator.BETWEEN:
            try:
                upper = float(self.value2)
            except (TypeError, ValueError):
                return False
            low, high = sorted((right, upper))
            return low <= left <= high
        comparator = comparators.get(self.operator)
        return comparator(left, right) if comparator else False

    def _compare_text(self, actual: Any) -> bool:
        left = normalize_for_search(str(actual or ""))
        right = normalize_for_search(str(self.value or ""))
        match self.operator:
            case RuleOperator.EQUALS:
                return left == right
            case RuleOperator.NOT_EQUALS:
                return left != right
            case RuleOperator.CONTAINS:
                return right in left
            case RuleOperator.NOT_CONTAINS:
                return right not in left
            case RuleOperator.STARTS_WITH:
                return left.startswith(right)
            case RuleOperator.ENDS_WITH:
                return left.endswith(right)
            case _:
                return False

    def describe(self) -> str:
        base = f"{self.field.value.replace('_', ' ')} {self.operator.label}"
        if self.operator in {RuleOperator.IS_TRUE, RuleOperator.IS_FALSE}:
            return base
        if self.operator is RuleOperator.BETWEEN:
            return f"{base} {self.value} and {self.value2}"
        return f"{base} {self.value!r}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "field": self.field.value,
            "operator": self.operator.value,
            "value": self.value,
            "value2": self.value2,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SmartRule:
        return cls(
            field=RuleField(data["field"]),
            operator=RuleOperator(data["operator"]),
            value=data.get("value"),
            value2=data.get("value2"),
        )


@dataclass(slots=True)
class SmartRuleSet:
    """A conjunction/disjunction of rules plus ordering and a size limit."""

    rules: list[SmartRule] = field(default_factory=list)
    match_all: bool = True
    limit: int | None = None
    sort_field: SortField = SortField.DATE_ADDED
    sort_direction: SortDirection = SortDirection.DESCENDING

    def matches(self, track: Track, *, now: datetime | None = None) -> bool:
        if not self.rules:
            return True
        results = (rule.matches(track, now=now) for rule in self.rules)
        return all(results) if self.match_all else any(results)

    def apply(self, tracks: Iterable[Track], *, now: datetime | None = None) -> list[Track]:
        """Filter, sort and truncate ``tracks`` according to this rule set."""
        selected = [t for t in tracks if self.matches(t, now=now)]
        selected.sort(
            key=lambda t: t.sort_key(self.sort_field.value),
            reverse=self.sort_direction is SortDirection.DESCENDING,
        )
        if self.limit is not None:
            del selected[self.limit :]
        return selected

    def describe(self) -> str:
        if not self.rules:
            return "All tracks"
        joiner = " AND " if self.match_all else " OR "
        text = joiner.join(rule.describe() for rule in self.rules)
        if self.limit:
            text += f" (top {self.limit})"
        return text

    def to_dict(self) -> dict[str, Any]:
        return {
            "rules": [rule.to_dict() for rule in self.rules],
            "match_all": self.match_all,
            "limit": self.limit,
            "sort_field": self.sort_field.value,
            "sort_direction": self.sort_direction.value,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SmartRuleSet:
        return cls(
            rules=[SmartRule.from_dict(item) for item in data.get("rules", [])],
            match_all=bool(data.get("match_all", True)),
            limit=data.get("limit"),
            sort_field=SortField(data.get("sort_field", SortField.DATE_ADDED.value)),
            sort_direction=SortDirection(
                data.get("sort_direction", SortDirection.DESCENDING.value)
            ),
        )


@dataclass(slots=True)
class Playlist:
    """A named collection of tracks.

    ``tracks`` is populated lazily by the repository; ``track_count`` and
    ``total_duration`` are denormalised so playlist lists render instantly for
    collections with tens of thousands of entries.
    """

    id: int | None = None
    name: str = "Untitled playlist"
    kind: PlaylistKind = PlaylistKind.STATIC
    description: str | None = None
    parent_id: int | None = None
    tracks: list[Track] = field(default_factory=list)
    rules: SmartRuleSet | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    favorite: bool = False
    artwork_path: Any = None
    track_count: int = 0
    total_duration: float = 0.0
    source_url: str | None = None

    def __post_init__(self) -> None:
        if self.tracks and not self.track_count:
            self.refresh_totals()

    # ------------------------------------------------------------ properties --
    @property
    def is_smart(self) -> bool:
        return self.kind is PlaylistKind.SMART

    @property
    def is_folder(self) -> bool:
        return self.kind is PlaylistKind.FOLDER

    @property
    def duration_text(self) -> str:
        return format_duration_long(self.total_duration)

    @property
    def subtitle(self) -> str:
        if self.is_folder:
            return "Folder"
        return f"{self.track_count} tracks · {self.duration_text}"

    @property
    def has_remote_tracks(self) -> bool:
        return any(track.is_remote for track in self.tracks)

    # ------------------------------------------------------------- mutation --
    def refresh_totals(self) -> None:
        self.track_count = len(self.tracks)
        self.total_duration = sum(t.duration or 0.0 for t in self.tracks)

    def add(self, track: Track, *, position: int | None = None, allow_duplicates: bool = True) -> bool:
        """Insert ``track``; returns ``False`` when skipped as a duplicate."""
        if not allow_duplicates and any(existing.uid == track.uid for existing in self.tracks):
            return False
        if position is None or position >= len(self.tracks):
            self.tracks.append(track)
        else:
            self.tracks.insert(max(0, position), track)
        self.refresh_totals()
        self.updated_at = datetime.now(tz=timezone.utc)
        return True

    def extend(self, tracks: Iterable[Track], *, allow_duplicates: bool = True) -> int:
        added = 0
        for track in tracks:
            if self.add(track, allow_duplicates=allow_duplicates):
                added += 1
        return added

    def remove_at(self, index: int) -> Track | None:
        if not 0 <= index < len(self.tracks):
            return None
        removed = self.tracks.pop(index)
        self.refresh_totals()
        self.updated_at = datetime.now(tz=timezone.utc)
        return removed

    def remove_uid(self, uid: str) -> int:
        before = len(self.tracks)
        self.tracks = [t for t in self.tracks if t.uid != uid]
        self.refresh_totals()
        return before - len(self.tracks)

    def move(self, source: int, destination: int) -> bool:
        if not (0 <= source < len(self.tracks)):
            return False
        destination = max(0, min(destination, len(self.tracks) - 1))
        if source == destination:
            return False
        track = self.tracks.pop(source)
        self.tracks.insert(destination, track)
        self.updated_at = datetime.now(tz=timezone.utc)
        return True

    def deduplicate(self) -> int:
        seen: set[str] = set()
        unique: list[Track] = []
        for track in self.tracks:
            if track.uid in seen:
                continue
            seen.add(track.uid)
            unique.append(track)
        removed = len(self.tracks) - len(unique)
        self.tracks = unique
        self.refresh_totals()
        return removed

    def sort(self, field_name: str, *, reverse: bool = False) -> None:
        self.tracks.sort(key=lambda t: t.sort_key(field_name), reverse=reverse)
        self.updated_at = datetime.now(tz=timezone.utc)

    def resolve(self, library_tracks: Sequence[Track]) -> list[Track]:
        """Return the effective track list (evaluating rules for smart playlists)."""
        if self.is_smart and self.rules is not None:
            return self.rules.apply(library_tracks)
        return list(self.tracks)

    # ---------------------------------------------------------- serialisation --
    def to_m3u(self, *, extended: bool = True, relative_to: Any = None) -> str:
        """Render as an M3U/M3U8 document."""
        lines: list[str] = []
        if extended:
            lines.append("#EXTM3U")
            lines.append(f"#PLAYLIST:{self.name}")
        for track in self.tracks:
            if extended:
                duration = int(track.duration) if track.duration else -1
                lines.append(f"#EXTINF:{duration},{track.display_artist} - {track.display_title}")
            if track.is_local and track.path is not None:
                target = track.path
                if relative_to is not None:
                    try:
                        target = track.path.relative_to(relative_to)
                    except ValueError:
                        target = track.path
                lines.append(str(target))
            else:
                lines.append(track.playback_uri)
        return "\n".join(lines) + "\n"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "kind": self.kind.value,
            "description": self.description,
            "parent_id": self.parent_id,
            "rules": self.rules.to_dict() if self.rules else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "favorite": self.favorite,
            "track_count": self.track_count,
            "total_duration": self.total_duration,
            "source_url": self.source_url,
            "tracks": [track.to_dict() for track in self.tracks],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Playlist:
        def _dt(key: str) -> datetime | None:
            raw = data.get(key)
            if not raw:
                return None
            try:
                return datetime.fromisoformat(raw)
            except (TypeError, ValueError):
                return None

        rules_data = data.get("rules")
        playlist = cls(
            id=data.get("id"),
            name=data.get("name", "Untitled playlist"),
            kind=PlaylistKind(data.get("kind", PlaylistKind.STATIC.value)),
            description=data.get("description"),
            parent_id=data.get("parent_id"),
            rules=SmartRuleSet.from_dict(rules_data) if rules_data else None,
            created_at=_dt("created_at"),
            updated_at=_dt("updated_at"),
            favorite=bool(data.get("favorite", False)),
            track_count=int(data.get("track_count", 0) or 0),
            total_duration=float(data.get("total_duration", 0.0) or 0.0),
            source_url=data.get("source_url"),
            tracks=[Track.from_dict(item) for item in data.get("tracks", [])],
        )
        playlist.refresh_totals()
        return playlist
