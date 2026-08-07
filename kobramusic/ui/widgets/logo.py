"""Cobra logo art, rendered as ``rich`` Text for the startup splash screen."""

from __future__ import annotations

from rich.text import Text

from kobramusic.utils.text import display_width

# Violet → magenta gradient used to colour the accent art.
_GRADIENT = (
    "#caa6f7",  # soft violet
    "#bb8cf3",  # violet
    "#b480f0",  # strong violet
    "#e5c2f7",  # light lavender-magenta
    "#f5c2e7",  # accent pink
)

_BLOCK_GLYPHS: dict[str, tuple[str, str, str, str, str]] = {
    "K": ("█   █", "█  █ ", "███  ", "█  █ ", "█   █"),
    "O": (" ███ ", "█   █", "█   █", "█   █", " ███ "),
    "B": ("████ ", "█   █", "████ ", "█   █", "████ "),
    "R": ("████ ", "█   █", "███  ", "█  █ ", "█   █"),
    "A": (" ███ ", "█   █", "█████", "█   █", "█   █"),
    "M": ("█   █", "██ ██", "█ █ █", "█   █", "█   █"),
    "U": ("█   █", "█   █", "█   █", "█   █", " ███ "),
    "S": (" ████", "█    ", " ████", "    █", "████ "),
    "I": ("███  ", " █   ", " █   ", " █   ", "███  "),
    "C": (" ███ ", "█    ", "█    ", "█    ", " ███ "),
    " ": ("     ", "     ", "     ", "     ", "     "),
}

_BLANK = ("     ",) * 5


def _block_rows(word: str) -> list[str]:
    """Five rows of a single block-letter ``word``."""
    rows = [""] * 5
    for char in word:
        glyph = _BLOCK_GLYPHS.get(char, _BLANK)
        for i in range(5):
            rows[i] += glyph[i]
    return rows


def _wide_art() -> list[str]:
    """Full banner: cobra head over stacked KOBRA / M-US-IC block letters."""
    kobra = _block_rows("KOBRA")
    music = _block_rows("MUSIC")
    lines = [
        "      ╭─────╮",
        "   ╭──┤ ◉ ◉ ├──╮",
        "  ╱   ╰──┬──╯   ╲",  # noqa: RUF001
        " ▕    ╺━┷━╸    ▏",
    ]
    for i in range(5):
        lines.append(kobra[i] + "  " + music[i])
    lines.append("   ╲▁▁▁▁▁▁▁▁▁▁╱")  # noqa: RUF001
    return lines


def _centre(rows: list[str], target: int) -> list[str]:
    """Centre every row to a shared ``target`` cell width."""
    centred = []
    for row in rows:
        width = display_width(row)
        left = max(0, (target - width) // 2)
        centred.append(" " * left + row)
    return centred


def _as_text(art: list[str]) -> Text:
    target = max(display_width(line) for line in art)
    text = Text()
    for index, line in enumerate(_centre(art, target)):
        text.append(line, style=_GRADIENT[index % len(_GRADIENT)])
        if index < len(art) - 1:
            text.append("\n")
    return text


def render_logo_text() -> Text:
    """Return the full cobra banner as a ``rich`` Text (used by the splash)."""
    return _as_text(_wide_art())