"""String formatting and normalisation helpers.

These functions are used in tight rendering loops, so they avoid regular
expressions where a straightforward scan is faster and never allocate more
than necessary.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Final

from rich.cells import cell_len

_WHITESPACE_RE: Final = re.compile(r"\s+")
_NUMBER_CHUNK_RE: Final = re.compile(r"(\d+)")
_ILLEGAL_FILENAME_RE: Final = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_SLUG_RE: Final = re.compile(r"[^a-z0-9]+")
_ARTICLE_RE: Final = re.compile(r"^(the|a|an)\s+", re.IGNORECASE)
_BRACKET_RE: Final = re.compile(r"[\[\](){}<>]+")

_SIZE_UNITS: Final[tuple[str, ...]] = ("B", "KB", "MB", "GB", "TB", "PB")


def format_duration(seconds: float | int | None, *, always_hours: bool = False) -> str:
    """Format a duration as ``M:SS`` / ``H:MM:SS``.

    ``None`` and negative values render as ``--:--`` so that unknown lengths
    (live streams, unresolved YouTube items) never show a misleading ``0:00``.
    """
    if seconds is None:
        return "--:--"
    try:
        total = int(round(float(seconds)))
    except (TypeError, ValueError):
        return "--:--"
    if total < 0:
        return "--:--"
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours or always_hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def format_duration_long(seconds: float | int | None) -> str:
    """Format a duration verbosely, e.g. ``3 h 12 min`` or ``48 min``."""
    if not seconds or seconds < 0:
        return "0 min"
    total = int(seconds)
    days, remainder = divmod(total, 86_400)
    hours, remainder = divmod(remainder, 3600)
    minutes = remainder // 60
    parts: list[str] = []
    if days:
        parts.append(f"{days} d")
    if hours:
        parts.append(f"{hours} h")
    if minutes or not parts:
        parts.append(f"{minutes} min")
    return " ".join(parts)


def format_bytes(size: float | int | None, *, precision: int = 1) -> str:
    """Format a byte count using binary-ish decimal units (``12.4 MB``)."""
    if size is None:
        return "—"
    value = float(size)
    if value < 0:
        return "—"
    index = 0
    while value >= 1024 and index < len(_SIZE_UNITS) - 1:
        value /= 1024
        index += 1
    if index == 0:
        return f"{int(value)} {_SIZE_UNITS[index]}"
    return f"{value:.{precision}f} {_SIZE_UNITS[index]}"


def format_speed(bytes_per_second: float | None) -> str:
    """Format a transfer rate (``1.8 MB/s``)."""
    if not bytes_per_second or bytes_per_second <= 0:
        return "—"
    return f"{format_bytes(bytes_per_second)}/s"


def format_eta(seconds: float | None) -> str:
    """Format a remaining-time estimate for download rows."""
    if seconds is None or seconds < 0:
        return "—"
    if seconds > 86_400:
        return ">1 d"
    return format_duration(seconds)


def format_count(value: int | None) -> str:
    """Compact large integers for view counters (``1.2M``, ``874K``)."""
    if value is None:
        return "—"
    if value < 0:
        return "—"
    if value < 1_000:
        return str(value)
    for threshold, suffix in ((1_000_000_000, "B"), (1_000_000, "M"), (1_000, "K")):
        if value >= threshold:
            scaled = value / threshold
            if scaled >= 100:
                return f"{scaled:.0f}{suffix}"
            if scaled >= 10:
                return f"{scaled:.1f}{suffix}".replace(".0", "")
            return f"{scaled:.1f}{suffix}"
    return str(value)


def format_relative_time(moment: datetime | float | None, *, now: datetime | None = None) -> str:
    """Render a timestamp as ``just now`` / ``3 h ago`` / ``2 years ago``."""
    if moment is None:
        return "never"
    if isinstance(moment, (int, float)):
        moment = datetime.fromtimestamp(moment, tz=timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    reference = now or datetime.now(tz=timezone.utc)
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=timezone.utc)

    delta = reference - moment
    future = delta < timedelta(0)
    seconds = abs(delta.total_seconds())

    if seconds < 45:
        return "just now"
    steps: tuple[tuple[float, str], ...] = (
        (60, "minute"),
        (3600, "hour"),
        (86_400, "day"),
        (604_800, "week"),
        (2_629_800, "month"),
        (31_557_600, "year"),
    )
    unit_value, unit_name = 1.0, "second"
    for divisor, name in steps:
        if seconds >= divisor:
            unit_value, unit_name = float(divisor), name
    count = int(seconds // unit_value)
    label = f"{count} {unit_name}{'s' if count != 1 else ''}"
    return f"in {label}" if future else f"{label} ago"


def format_date(moment: datetime | None, *, fmt: str = "%Y-%m-%d") -> str:
    return moment.strftime(fmt) if moment else "—"


def ellipsize(text: str, width: int, *, placeholder: str = "…") -> str:
    """Truncate ``text`` to ``width`` terminal cells, appending ``placeholder``.

    Cell widths come from the same measurement the UI renderer uses
    (:func:`rich.cells.cell_len`), so Indic scripts (Bangla, Devanagari) and
    East-Asian wide characters are counted identically by both sides and the
    truncation never splits a vowel sign away from its consonant.
    """
    if width <= 0:
        return ""
    if display_width(text) <= width:
        return text
    if width <= len(placeholder):
        return placeholder[:width]
    budget = width - len(placeholder)
    out: list[str] = []
    used = 0
    for char in text:
        char_width = cell_len(char)
        if used + char_width > budget:
            break
        out.append(char)
        used += char_width
    return "".join(out) + placeholder


def display_width(text: str) -> int:
    """Return the number of terminal cells ``text`` occupies.

    Delegates to :func:`rich.cells.cell_len` so the app always agrees with the
    renderer — including zero-width combining marks and vowel signs in Indic
    scripts that a naive per-code-point count would over-estimate.
    """
    return cell_len(text)


def pad(text: str, width: int, *, align: str = "left") -> str:
    """Pad ``text`` to exactly ``width`` cells, truncating when necessary."""
    text = ellipsize(text, width)
    padding = max(0, width - display_width(text))
    if align == "right":
        return " " * padding + text
    if align == "center":
        left = padding // 2
        return " " * left + text + " " * (padding - left)
    return text + " " * padding


def normalize_whitespace(text: str) -> str:
    return _WHITESPACE_RE.sub(" ", text).strip()


def normalize_for_search(text: str) -> str:
    """Casefold and strip diacritics so ``Bjork`` matches ``Björk``."""
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return normalize_whitespace(stripped.casefold())


_SONG_NOISE_WORDS: Final[frozenset[str]] = frozenset(
    {
        "official", "music", "video", "lyrics", "lyric", "audio", "song",
        "slowed", "reverb", "sped", "up", "remix", "cover", "instrumental",
        "karaoke", "extended", "live", "hd", "4k", "feat", "ft",
    }
)

#: Variant words stripped by :func:`canonical_song_key` so that remixes, slowed
#: and lofi re-uploads, nightcore edits, live takes, etc. all map to the same
#: canonical song identity.  A superset of ``_SONG_NOISE_WORDS``.
_VARIANT_WORDS: Final[frozenset[str]] = frozenset(
    {
        *_SONG_NOISE_WORDS,
        "speed", "sped", "lofi", "lo", "fi", "nightcore", "acoustic",
        "remastered", "remaster", "mv", "mix", "tiktok", "viral", "dance",
    }
)


def song_title_key(title: str) -> str:
    """Fingerprint a YouTube title so upload variants of one song collide.

    Strips bracketed/parenthesised qualifiers (``[Official Video]``,
    ``(slowed + reverb)``) and common filler words, then normalises the rest.
    Two uploads of the same track — lyrics version, cover, remix — produce the
    same key, so suggestion lists do not fill up with one song.
    """
    text = title or ""
    text = _BRACKET_RE.sub(" ", text)
    text = normalize_for_search(text)
    text = _SLUG_RE.sub(" ", text)
    words = text.split()
    kept = [w for w in words if w not in _SONG_NOISE_WORDS]
    if not kept:
        kept = words
    return " ".join(kept)


def canonical_song_key(title: str) -> str:
    """Canonical identity of a song, collapsing every upload variant.

    Goes further than :func:`song_title_key`: it also strips the words that
    mark a *different version* of the same recording (``slowed``, ``speed up``,
    ``lofi``, ``nightcore``, ``remix``, ``reverb``, ``acoustic``, ``live``,
    ``instrumental``, ...) so a suggestion list never surfaces the same song
    twice in different costumes.
    """
    text = title or ""
    text = _BRACKET_RE.sub(" ", text)
    text = normalize_for_search(text)
    text = _SLUG_RE.sub(" ", text)
    words = text.split()
    kept = [w for w in words if w not in _VARIANT_WORDS]
    if not kept:
        kept = words
    return " ".join(kept)


def natural_key(text: str) -> tuple[object, ...]:
    """Sort key producing human ordering (``track2`` before ``track10``)."""
    parts = _NUMBER_CHUNK_RE.split(normalize_for_search(text))
    return tuple(int(part) if part.isdigit() else part for part in parts if part != "")


def sort_key_ignoring_articles(text: str) -> tuple[object, ...]:
    """Sort key that ignores a leading English article, like most music apps."""
    return natural_key(_ARTICLE_RE.sub("", text or ""))


def sanitize_filename(name: str, *, max_length: int = 180, replacement: str = "_") -> str:
    """Make ``name`` safe on every major filesystem."""
    cleaned = _ILLEGAL_FILENAME_RE.sub(replacement, normalize_whitespace(name))
    cleaned = cleaned.strip(" .")
    if not cleaned:
        cleaned = "untitled"
    reserved = {
        "CON", "PRN", "AUX", "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
    if cleaned.upper() in reserved:
        cleaned = f"{cleaned}{replacement}"
    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length].rstrip(" .")
    return cleaned


def slugify(text: str) -> str:
    """Lower-case ASCII slug used for cache keys and theme identifiers."""
    normalized = normalize_for_search(text)
    return _SLUG_RE.sub("-", normalized).strip("-") or "item"


def pluralize(count: int, singular: str, plural: str | None = None) -> str:
    return f"{count} {singular if count == 1 else (plural or singular + 's')}"


def truncate_middle(text: str, width: int, *, placeholder: str = "…") -> str:
    """Shorten from the middle, keeping both ends visible (useful for paths)."""
    if width <= 0:
        return ""
    if display_width(text) <= width:
        return text
    if width <= len(placeholder) + 2:
        return placeholder[:width]
    budget = width - len(placeholder)
    head = _prefix_cells(text, budget // 2)
    tail = _prefix_cells(text[::-1], budget - budget // 2)[::-1]
    return f"{head}{placeholder}{tail}"


def _prefix_cells(text: str, cells: int) -> str:
    """Return the longest leading run of ``text`` that fits in ``cells`` cells.

    Cell widths come from :func:`rich.cells.cell_len`, so zero-width marks fold
    into their base character and syllables are never split mid-cluster.
    """
    used = 0
    out: list[str] = []
    for char in text:
        char_width = cell_len(char)
        if used + char_width > cells:
            break
        out.append(char)
        used += char_width
    return "".join(out)


def parse_duration(value: str) -> float | None:
    """Parse ``1:23``, ``01:02:03`` or ``95`` into seconds."""
    value = value.strip()
    if not value:
        return None
    try:
        chunks = [float(part) for part in value.split(":")]
    except ValueError:
        return None
    total = 0.0
    for chunk in chunks:
        total = total * 60 + chunk
    return total


def bool_icon(flag: bool, *, on: str = "✔", off: str = "") -> str:
    return on if flag else off


def clamp_text_lines(text: str, max_lines: int) -> str:
    lines = text.splitlines()
    if len(lines) <= max_lines:
        return text
    return "\n".join(lines[:max_lines]) + "\n…"
