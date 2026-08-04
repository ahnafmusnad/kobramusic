"""The playback queue.

Responsibilities
----------------
* Ordered list of tracks plus the current index.
* Shuffle implemented as a *permutation* rather than by reordering the list, so
  toggling shuffle off restores the original order and the visible queue never
  jumps around under the user's cursor.
* Repeat semantics (off / one / all).
* Undo/redo of structural changes.
* Persistence hooks.
"""

from __future__ import annotations

import random
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from kobramusic.constants import QUEUE_UNDO_DEPTH
from kobramusic.events.bus import EventBus
from kobramusic.events.types import QueueChanged, QueueIndexChanged
from kobramusic.models.enums import RepeatMode
from kobramusic.models.track import Track
from kobramusic.utils.logging import get_logger

_log = get_logger("queue.manager")


@dataclass(slots=True)
class QueueSnapshot:
    """Immutable capture used for undo/redo."""

    tracks: tuple[Track, ...]
    index: int
    order: tuple[int, ...]
    label: str = "change"


class QueueManager:
    """Owns the ordered set of tracks scheduled for playback."""

    def __init__(
        self,
        event_bus: EventBus,
        *,
        repeat: RepeatMode = RepeatMode.OFF,
        shuffle: bool = False,
        rng: random.Random | None = None,
    ) -> None:
        self._bus = event_bus
        self._tracks: list[Track] = []
        self._index: int = -1
        self._repeat = repeat
        self._shuffle = shuffle
        self._order: list[int] = []
        self._rng = rng or random.Random()
        self._undo: list[QueueSnapshot] = []
        self._redo: list[QueueSnapshot] = []
        self._history: list[str] = []
        self.stop_after_current = False
        self._allow_radio = True

    # ------------------------------------------------------------ properties --
    @property
    def tracks(self) -> tuple[Track, ...]:
        return tuple(self._tracks)

    @property
    def index(self) -> int:
        return self._index

    @property
    def current(self) -> Track | None:
        if 0 <= self._index < len(self._tracks):
            return self._tracks[self._index]
        return None

    @property
    def allow_radio(self) -> bool:
        return self._allow_radio

    @property
    def repeat(self) -> RepeatMode:
        return self._repeat

    @property
    def shuffle(self) -> bool:
        return self._shuffle

    @property
    def is_empty(self) -> bool:
        return not self._tracks

    @property
    def total_duration(self) -> float:
        return sum(track.duration or 0.0 for track in self._tracks)

    @property
    def remaining_duration(self) -> float:
        start = max(self._index, 0)
        return sum(track.duration or 0.0 for track in self._tracks[start:])

    def __len__(self) -> int:
        return len(self._tracks)

    def __iter__(self) -> Any:
        return iter(self._tracks)

    def __getitem__(self, position: int) -> Track:
        return self._tracks[position]

    # ------------------------------------------------------------- mutation --
    def set_tracks(
        self,
        tracks: Iterable[Track],
        *,
        start_index: int = 0,
        reason: str = "replaced",
        allow_radio: bool = True,
    ) -> None:
        """Replace the whole queue (used when playing an album or playlist)."""
        self._capture(reason)
        self._tracks = list(tracks)
        self._allow_radio = allow_radio
        self._index = start_index if 0 <= start_index < len(self._tracks) else (
            0 if self._tracks else -1
        )
        self._rebuild_order(anchor=self._index)
        self._emit(reason)

    def add(self, track: Track, *, reason: str = "added") -> int:
        return self.add_many([track], reason=reason)

    def add_many(self, tracks: Sequence[Track], *, reason: str = "added") -> int:
        if not tracks:
            return 0
        self._capture(reason)
        self._allow_radio = True
        first = len(self._tracks)
        self._tracks.extend(tracks)
        if self._index < 0 and self._tracks:
            self._index = 0
        self._rebuild_order(anchor=self._index, preserve=True)
        self._emit(reason)
        return first

    def add_next(self, tracks: Sequence[Track]) -> int:
        """Insert immediately after the current track."""
        if not tracks:
            return -1
        self._capture("add_next")
        self._allow_radio = True
        insert_at = self._index + 1 if self._index >= 0 else 0
        self._tracks[insert_at:insert_at] = list(tracks)
        if self._index < 0:
            self._index = 0
        self._rebuild_order(anchor=self._index, preserve=True)
        self._emit("add_next")
        return insert_at

    def remove_at(self, position: int) -> Track | None:
        if not 0 <= position < len(self._tracks):
            return None
        self._capture("removed")
        removed = self._tracks.pop(position)
        if position < self._index:
            self._index -= 1
        elif position == self._index:
            self._index = min(self._index, len(self._tracks) - 1)
        # preserve=False: a preserved permutation holds indices into the *old*
        # list, which would silently corrupt the upcoming order (and drop
        # tracks) once rows shift.  Rebuild anchored on the current track.
        self._rebuild_order(anchor=self._index)
        self._emit("removed")
        return removed

    def remove_many(self, positions: Sequence[int]) -> int:
        targets = sorted({p for p in positions if 0 <= p < len(self._tracks)}, reverse=True)
        if not targets:
            return 0
        self._capture("removed")
        current_uid = self.current.uid if self.current else None
        for position in targets:
            del self._tracks[position]
        self._index = self._find_uid(current_uid) if current_uid else min(
            self._index, len(self._tracks) - 1
        )
        self._rebuild_order(anchor=self._index)
        self._emit("removed")
        return len(targets)

    def move(self, source: int, destination: int) -> bool:
        if not 0 <= source < len(self._tracks):
            return False
        destination = max(0, min(destination, len(self._tracks) - 1))
        if source == destination:
            return False
        self._capture("moved")
        current_uid = self.current.uid if self.current else None
        track = self._tracks.pop(source)
        self._tracks.insert(destination, track)
        if current_uid:
            self._index = self._find_uid(current_uid)
        self._rebuild_order(anchor=self._index)
        self._emit("moved")
        return True

    def move_up(self, position: int) -> bool:
        return self.move(position, position - 1) if position > 0 else False

    def move_down(self, position: int) -> bool:
        return self.move(position, position + 1) if position < len(self._tracks) - 1 else False

    def clear(self) -> int:
        count = len(self._tracks)
        if not count:
            return 0
        self._capture("cleared")
        self._tracks.clear()
        self._index = -1
        self._order.clear()
        self._emit("cleared")
        return count

    def randomize(self) -> None:
        """Physically shuffle the queue (distinct from shuffle *playback*)."""
        if len(self._tracks) < 2:
            return
        self._capture("randomized")
        current = self.current
        self._rng.shuffle(self._tracks)
        if current is not None:
            self._index = self._find_uid(current.uid)
        self._rebuild_order(anchor=self._index)
        self._emit("randomized")

    def deduplicate(self) -> int:
        seen: set[str] = set()
        unique: list[Track] = []
        current_uid = self.current.uid if self.current else None
        for track in self._tracks:
            if track.uid in seen:
                continue
            seen.add(track.uid)
            unique.append(track)
        removed = len(self._tracks) - len(unique)
        if not removed:
            return 0
        self._capture("deduplicated")
        self._tracks = unique
        self._index = self._find_uid(current_uid) if current_uid else -1
        self._rebuild_order(anchor=self._index)
        self._emit("deduplicated")
        return removed

    def remove_missing(self) -> int:
        """Drop local tracks whose files have disappeared."""
        survivors = [t for t in self._tracks if t.exists]
        removed = len(self._tracks) - len(survivors)
        if not removed:
            return 0
        current_uid = self.current.uid if self.current else None
        self._capture("pruned")
        self._tracks = survivors
        self._index = self._find_uid(current_uid) if current_uid else min(
            self._index, len(self._tracks) - 1
        )
        self._rebuild_order(anchor=self._index)
        self._emit("pruned")
        return removed

    # ------------------------------------------------------------ navigation --
    def set_index(self, position: int, *, rebuild: bool = True) -> Track | None:
        if not 0 <= position < len(self._tracks):
            return None
        previous = self._index
        self._index = position
        if self._shuffle and rebuild:
            self._rebuild_order(anchor=position, preserve=False)
        if previous != position:
            self._bus.publish(QueueIndexChanged(index=position, previous=previous))
        return self.current

    def peek_next(self) -> Track | None:
        """The track that :meth:`advance` would select, without moving."""
        position = self._next_index(honour_repeat_one=False)
        return self._tracks[position] if position is not None else None

    def advance(self, *, manual: bool = False) -> Track | None:
        """Move to the next track.

        ``manual`` distinguishes a user pressing *next* (which ignores
        ``repeat one``) from a track ending naturally.
        """
        if self.stop_after_current and not manual:
            self.stop_after_current = False
            return None
        position = self._next_index(honour_repeat_one=not manual)
        if position is None:
            return None
        return self.set_index(position, rebuild=False)

    def previous(self) -> Track | None:
        if not self._tracks:
            return None
        if self._shuffle:
            slot = self._order_slot()
            if slot is None:
                return self.set_index(self._index)
            target = slot - 1
            if target < 0:
                if self._repeat is not RepeatMode.ALL:
                    return self.set_index(self._index)
                target = len(self._order) - 1
            return self.set_index(self._order[target])
        target = self._index - 1
        if target < 0:
            if self._repeat is not RepeatMode.ALL:
                return self.set_index(0) if self._tracks else None
            target = len(self._tracks) - 1
        return self.set_index(target)

    def _next_index(self, *, honour_repeat_one: bool) -> int | None:
        if not self._tracks:
            return None
        if honour_repeat_one and self._repeat is RepeatMode.ONE and self._index >= 0:
            return self._index
        if self._shuffle:
            slot = self._order_slot()
            if slot is None:
                return self._order[0] if self._order else None
            target = slot + 1
            if target >= len(self._order):
                if self._repeat is not RepeatMode.ALL:
                    return None
                self._rebuild_order(anchor=None)
                return self._order[0] if self._order else None
            return self._order[target]
        target = self._index + 1
        if target >= len(self._tracks):
            return 0 if self._repeat is RepeatMode.ALL else None
        return target

    def _order_slot(self) -> int | None:
        try:
            return self._order.index(self._index)
        except ValueError:
            return None

    # -------------------------------------------------------------- modes --
    def set_repeat(self, mode: RepeatMode) -> None:
        self._repeat = mode

    def cycle_repeat(self) -> RepeatMode:
        self._repeat = self._repeat.next()
        return self._repeat

    def set_shuffle(self, enabled: bool) -> None:
        if enabled == self._shuffle:
            return
        self._shuffle = enabled
        self._rebuild_order(anchor=self._index)
        self._emit("shuffle")

    def toggle_shuffle(self) -> bool:
        self.set_shuffle(not self._shuffle)
        return self._shuffle

    def _rebuild_order(self, *, anchor: int | None, preserve: bool = False) -> None:
        """Recompute the shuffle permutation.

        ``preserve`` keeps the already-decided upcoming order intact when new
        tracks are appended, so enqueuing something does not reshuffle what the
        listener was about to hear.
        """
        if not self._shuffle:
            self._order = list(range(len(self._tracks)))
            return
        if preserve and self._order:
            known = set(self._order)
            fresh = [i for i in range(len(self._tracks)) if i not in known]
            self._rng.shuffle(fresh)
            self._order = [i for i in self._order if i < len(self._tracks)] + fresh
            return
        indices = list(range(len(self._tracks)))
        self._rng.shuffle(indices)
        if anchor is not None and 0 <= anchor < len(self._tracks):
            indices.remove(anchor)
            indices.insert(0, anchor)
        self._order = indices

    # ---------------------------------------------------------- undo / redo --
    def _capture(self, label: str) -> None:
        snapshot = QueueSnapshot(
            tracks=tuple(self._tracks),
            index=self._index,
            order=tuple(self._order),
            label=label,
        )
        self._undo.append(snapshot)
        if len(self._undo) > QUEUE_UNDO_DEPTH:
            self._undo.pop(0)
        self._redo.clear()
        self._history.append(label)

    def _restore(self, snapshot: QueueSnapshot) -> None:
        self._tracks = list(snapshot.tracks)
        self._index = snapshot.index
        self._order = list(snapshot.order)

    def undo(self) -> str | None:
        if not self._undo:
            return None
        current = QueueSnapshot(
            tracks=tuple(self._tracks), index=self._index,
            order=tuple(self._order), label="redo",
        )
        snapshot = self._undo.pop()
        self._redo.append(current)
        self._restore(snapshot)
        self._emit("undo")
        return snapshot.label

    def redo(self) -> str | None:
        if not self._redo:
            return None
        current = QueueSnapshot(
            tracks=tuple(self._tracks), index=self._index,
            order=tuple(self._order), label="undo",
        )
        snapshot = self._redo.pop()
        self._undo.append(current)
        self._restore(snapshot)
        self._emit("redo")
        return snapshot.label

    @property
    def can_undo(self) -> bool:
        return bool(self._undo)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo)

    # ------------------------------------------------------------- helpers --
    def _find_uid(self, uid: str | None) -> int:
        if uid is None:
            return -1
        for position, track in enumerate(self._tracks):
            if track.uid == uid:
                return position
        return min(self._index, len(self._tracks) - 1)

    def index_of(self, uid: str) -> int:
        for position, track in enumerate(self._tracks):
            if track.uid == uid:
                return position
        return -1

    def upcoming(self, count: int = 10) -> list[Track]:
        """The next ``count`` tracks in *play* order (respects shuffle)."""
        if not self._tracks:
            return []
        if not self._shuffle:
            return self._tracks[self._index + 1 : self._index + 1 + count]
        slot = self._order_slot()
        if slot is None:
            return []
        return [self._tracks[i] for i in self._order[slot + 1 : slot + 1 + count]]

    def replace_track(self, position: int, track: Track) -> bool:
        """Swap a track in place (used after metadata edits / URL refresh)."""
        if not 0 <= position < len(self._tracks):
            return False
        self._tracks[position] = track
        self._emit("updated")
        return True

    def _emit(self, reason: str) -> None:
        self._bus.publish(
            QueueChanged(tracks=tuple(self._tracks), current_index=self._index, reason=reason)
        )

    # ------------------------------------------------------- serialisation --
    def to_dict(self) -> dict[str, Any]:
        return {
            "tracks": [track.to_dict() for track in self._tracks],
            "index": self._index,
            "order": list(self._order),
            "repeat": self._repeat.value,
            "shuffle": self._shuffle,
        }

    def load_dict(self, data: dict[str, Any]) -> None:
        self._tracks = [Track.from_dict(item) for item in data.get("tracks", [])]
        self._index = int(data.get("index", -1))
        order = data.get("order") or []
        self._repeat = RepeatMode(data.get("repeat", RepeatMode.OFF.value))
        self._shuffle = bool(data.get("shuffle", False))
        self._order = [i for i in order if 0 <= i < len(self._tracks)] or list(
            range(len(self._tracks))
        )
        self._undo.clear()
        self._redo.clear()
        self._emit("restored")

    def __repr__(self) -> str:  # pragma: no cover
        return (
            f"<QueueManager {len(self._tracks)} tracks index={self._index} "
            f"repeat={self._repeat.value} shuffle={self._shuffle}>"
        )
