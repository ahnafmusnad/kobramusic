"""Fuzzy subsequence matching used by search boxes and the command palette.

The algorithm is a compact re-implementation of the scoring model popularised
by ``fzf``: a candidate matches when the query characters appear in order, and
the score rewards consecutive runs, matches at word boundaries and matches near
the beginning of the candidate.  It returns match positions so the UI can
highlight them.

Complexity is ``O(len(query) * len(candidate))`` in the worst case but the
implementation bails out early on the (overwhelmingly common) non-match path,
which keeps 100k-row libraries responsive.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import TypeVar

from kobramusic.utils.text import normalize_for_search

T = TypeVar("T")

# Scoring weights - tuned so that exact prefix matches always outrank
# scattered subsequence matches of the same length.
_SCORE_MATCH = 16
_SCORE_GAP_START = -3
_SCORE_GAP_EXTENSION = -1
_BONUS_BOUNDARY = 8
_BONUS_CAMEL = 7
_BONUS_CONSECUTIVE = 10
_BONUS_FIRST_CHAR = 12
_BONUS_EXACT_PREFIX = 40
_BONUS_EXACT_SUBSTRING = 24
_BONUS_FULL_EQUAL = 80

_BOUNDARY_CHARS = frozenset(" \t-_/\\.,()[]{}:;'\"|")


@dataclass(slots=True)
class FuzzyMatch:
    """Result of scoring one candidate against a query."""

    score: int
    positions: tuple[int, ...] = field(default_factory=tuple)

    def __bool__(self) -> bool:  # pragma: no cover - trivial
        return self.score > 0


_NO_MATCH = FuzzyMatch(score=0, positions=())


def fuzzy_score(query: str, candidate: str, *, normalize: bool = True) -> FuzzyMatch:
    """Score ``candidate`` against ``query``.

    An empty query matches everything with a neutral score of ``1`` so callers
    can use the same code path for "no filter applied".
    """
    if not query:
        return FuzzyMatch(score=1, positions=())
    if not candidate:
        return _NO_MATCH

    haystack = normalize_for_search(candidate) if normalize else candidate.casefold()
    needle = normalize_for_search(query) if normalize else query.casefold()
    if not needle:
        return FuzzyMatch(score=1, positions=())
    if len(needle) > len(haystack):
        return _NO_MATCH

    positions = _greedy_positions(needle, haystack)
    if positions is None:
        return _NO_MATCH

    score = _score_positions(needle, haystack, positions)

    # Whole-string bonuses dominate so that literal matches sort first.
    if haystack == needle:
        score += _BONUS_FULL_EQUAL
    elif haystack.startswith(needle):
        score += _BONUS_EXACT_PREFIX
    elif needle in haystack:
        score += _BONUS_EXACT_SUBSTRING

    # Slightly favour shorter candidates: "Adele" beats "Adele Live at ..." .
    score -= min(len(haystack) // 12, 12)
    return FuzzyMatch(score=max(score, 1), positions=tuple(positions))


def _greedy_positions(needle: str, haystack: str) -> list[int] | None:
    """Find match positions with a forward pass, then tighten with a backward pass.

    The backward pass moves each matched character as far right as possible
    while preserving order, which favours consecutive runs at the end of the
    candidate and matches fzf's perceived behaviour closely at a fraction of
    the cost of full dynamic programming.
    """
    positions: list[int] = []
    index = 0
    for char in needle:
        found = haystack.find(char, index)
        if found < 0:
            return None
        positions.append(found)
        index = found + 1

    for i in range(len(positions) - 2, -1, -1):
        limit = positions[i + 1] - 1
        char = needle[i]
        cursor = limit
        while cursor > positions[i]:
            if haystack[cursor] == char:
                positions[i] = cursor
                break
            cursor -= 1
    return positions


def _score_positions(needle: str, haystack: str, positions: Sequence[int]) -> int:
    score = 0
    previous = -1
    for order, position in enumerate(positions):
        score += _SCORE_MATCH
        if position == 0:
            score += _BONUS_FIRST_CHAR
        else:
            previous_char = haystack[position - 1]
            current_char = haystack[position]
            if previous_char in _BOUNDARY_CHARS:
                score += _BONUS_BOUNDARY
            elif previous_char.isdigit() != current_char.isdigit():
                score += _BONUS_CAMEL
        if previous >= 0:
            gap = position - previous - 1
            if gap == 0:
                score += _BONUS_CONSECUTIVE
            else:
                score += _SCORE_GAP_START + _SCORE_GAP_EXTENSION * min(gap - 1, 8)
        # Earlier matches are worth marginally more.
        score -= min(position, 40) // 8
        previous = position
        _ = order
    _ = needle
    return score


def fuzzy_filter(
    query: str,
    items: Iterable[T],
    *,
    key: Callable[[T], str],
    limit: int | None = None,
    min_score: int = 1,
    secondary_key: Callable[[T], str] | None = None,
) -> list[tuple[T, FuzzyMatch]]:
    """Filter and rank ``items``.

    ``secondary_key`` provides an additional haystack (for example the artist
    name when the primary key is the track title).  Its score is weighted down
    so that primary matches always win.
    """
    scored: list[tuple[T, FuzzyMatch]] = []
    for item in items:
        match = fuzzy_score(query, key(item))
        if match.score < min_score and secondary_key is not None:
            secondary = fuzzy_score(query, secondary_key(item))
            if secondary.score >= min_score:
                match = FuzzyMatch(score=max(1, secondary.score * 2 // 3), positions=())
        if match.score >= min_score:
            scored.append((item, match))

    scored.sort(key=lambda pair: (-pair[1].score, key(pair[0]).casefold()))
    if limit is not None:
        del scored[limit:]
    return scored


def highlight_positions(text: str, positions: Sequence[int], *, style: str = "bold") -> str:
    """Wrap matched characters in Rich markup for inline highlighting."""
    if not positions:
        return text
    marked = set(positions)
    out: list[str] = []
    inside = False
    for index, char in enumerate(text):
        should_mark = index in marked
        if should_mark and not inside:
            out.append(f"[{style}]")
            inside = True
        elif not should_mark and inside:
            out.append(f"[/{style}]")
            inside = False
        out.append(char.replace("[", r"\["))
    if inside:
        out.append(f"[/{style}]")
    return "".join(out)


def best_match(query: str, candidates: Iterable[str]) -> tuple[str, int] | None:
    """Return the highest scoring candidate and its score, or ``None``."""
    best: tuple[str, int] | None = None
    for candidate in candidates:
        score = fuzzy_score(query, candidate).score
        if score > 0 and (best is None or score > best[1]):
            best = (candidate, score)
    return best
