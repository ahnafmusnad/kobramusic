"""Queue manager behaviour."""

from __future__ import annotations

import random

import pytest

from kobramusic.models.enums import RepeatMode
from kobramusic.queue.manager import QueueManager
from tests.conftest import make_track


@pytest.fixture()
def queue(bus) -> QueueManager:
    return QueueManager(bus, rng=random.Random(1234))


@pytest.fixture()
def filled(queue) -> QueueManager:
    queue.set_tracks([make_track(i) for i in range(1, 6)])
    return queue


class TestBasics:
    def test_starts_empty(self, queue):
        assert queue.is_empty
        assert queue.current is None
        assert queue.index == -1

    def test_set_tracks(self, filled):
        assert len(filled) == 5
        assert filled.index == 0
        assert filled.current.title == "Track 1"

    def test_add_and_add_next(self, filled):
        filled.add(make_track(99))
        assert filled.tracks[-1].title == "Track 99"
        filled.add_next([make_track(50)])
        assert filled.tracks[1].title == "Track 50"

    def test_remove_adjusts_index(self, filled):
        filled.set_index(3)
        filled.remove_at(0)
        assert filled.index == 2
        assert filled.current.title == "Track 4"

    def test_move_keeps_current(self, filled):
        filled.set_index(0)
        filled.move(0, 3)
        assert filled.current.title == "Track 1"
        assert filled.index == 3

    def test_clear(self, filled):
        assert filled.clear() == 5
        assert filled.is_empty

    def test_deduplicate(self, queue):
        track = make_track(1)
        queue.set_tracks([track, track, make_track(2)])
        assert queue.deduplicate() == 1
        assert len(queue) == 2

    def test_total_duration(self, filled):
        assert filled.total_duration == pytest.approx(sum(180.0 + i for i in range(1, 6)))


class TestNavigation:
    def test_advance_stops_at_end(self, filled):
        filled.set_index(4)
        assert filled.advance() is None

    def test_repeat_all_wraps(self, filled):
        filled.set_repeat(RepeatMode.ALL)
        filled.set_index(4)
        assert filled.advance().title == "Track 1"

    def test_repeat_one_holds(self, filled):
        filled.set_repeat(RepeatMode.ONE)
        filled.set_index(2)
        assert filled.advance(manual=False).title == "Track 3"

    def test_manual_next_ignores_repeat_one(self, filled):
        filled.set_repeat(RepeatMode.ONE)
        filled.set_index(2)
        assert filled.advance(manual=True).title == "Track 4"

    def test_previous(self, filled):
        filled.set_index(2)
        assert filled.previous().title == "Track 2"

    def test_allow_radio_flag(self, filled):
        assert filled.allow_radio is True
        filled.set_tracks(list(filled.tracks), reason="activated", allow_radio=False)
        assert filled.allow_radio is False
        filled.set_tracks(list(filled.tracks), reason="replaced")
        assert filled.allow_radio is True

    def test_manual_add_reenables_radio(self, filled):
        filled.set_tracks(list(filled.tracks), reason="activated", allow_radio=False)
        assert filled.allow_radio is False
        filled.add(make_track(99))
        assert filled.allow_radio is True
        filled.set_tracks(list(filled.tracks), reason="activated", allow_radio=False)
        filled.add_next([make_track(100)])
        assert filled.allow_radio is True

    def test_stop_after_current(self, filled):
        filled.stop_after_current = True
        assert filled.advance(manual=False) is None
        assert filled.stop_after_current is False

    def test_peek_next(self, filled):
        filled.set_index(0)
        assert filled.peek_next().title == "Track 2"


class TestShuffle:
    def test_toggle_preserves_membership(self, filled):
        filled.set_shuffle(True)
        assert filled.shuffle is True
        titles = {t.title for t in filled.tracks}
        assert titles == {f"Track {i}" for i in range(1, 6)}

    def test_shuffle_visits_everything_once(self, filled):
        filled.set_index(0)
        filled.set_shuffle(True)
        seen = {filled.current.uid}
        while (track := filled.advance(manual=False)) is not None:
            seen.add(track.uid)
        assert len(seen) == 5

    def test_upcoming_respects_shuffle(self, filled):
        filled.set_shuffle(True)
        upcoming = filled.upcoming(2)
        assert len(upcoming) == 2


class TestUndo:
    def test_undo_restores(self, filled):
        filled.remove_at(0)
        assert len(filled) == 4
        filled.undo()
        assert len(filled) == 5

    def test_redo(self, filled):
        filled.remove_at(0)
        filled.undo()
        filled.redo()
        assert len(filled) == 4

    def test_flags(self, filled):
        assert filled.can_undo is True
        assert filled.can_redo is False


class TestSerialisation:
    def test_roundtrip(self, filled, bus):
        filled.set_index(2)
        payload = filled.to_dict()
        restored = QueueManager(bus)
        restored.load_dict(payload)
        assert len(restored) == 5
        assert restored.index == 2
        assert restored.current.title == "Track 3"
