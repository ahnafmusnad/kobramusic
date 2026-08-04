"""Terminal artwork rendering.

Three strategies are supported:

* **Kitty / iTerm2 graphics** — true pixel output, emitted as escape sequences.
  These bypass the Textual compositor, so they are used by the CLI
  ``now-playing`` output and by full-screen artwork; inside the TUI we prefer
  half-block rendering because it composites correctly.
* **Half blocks** — ``▀`` with independent foreground/background colours gives
  two vertical pixels per cell, which looks surprisingly good at 24×24.
* **ASCII** — luminance ramp for terminals without truecolour.
"""

from __future__ import annotations

import base64
import os
import sys
from io import BytesIO
from pathlib import Path

import httpx
from rich.segment import Segment
from rich.style import Style
from rich.text import Text

from kobramusic.cache.manager import CacheManager
from kobramusic.constants import USER_AGENT
from kobramusic.models.enums import ArtworkProtocol
from kobramusic.utils.async_utils import run_blocking
from kobramusic.utils.logging import get_logger

_log = get_logger("artwork.renderer")

_ASCII_RAMP = " .:-=+*#%@"


def detect_protocol() -> ArtworkProtocol:
    """Guess the best graphics protocol for the current terminal."""
    term = os.environ.get("TERM", "").lower()
    term_program = os.environ.get("TERM_PROGRAM", "").lower()

    if os.environ.get("KITTY_WINDOW_ID") or "kitty" in term:
        return ArtworkProtocol.KITTY
    if term_program in {"iterm.app", "wezterm"} or os.environ.get("WEZTERM_PANE"):
        return ArtworkProtocol.ITERM2
    if "sixel" in term or os.environ.get("KOBRAMUSIC_FORCE_SIXEL"):
        return ArtworkProtocol.SIXEL
    if os.environ.get("COLORTERM") in {"truecolor", "24bit"}:
        return ArtworkProtocol.BLOCKS
    return ArtworkProtocol.ASCII


class ArtworkRenderer:
    """Loads artwork from disk or the network and renders it for the terminal."""

    def __init__(
        self,
        cache: CacheManager,
        *,
        protocol: ArtworkProtocol = ArtworkProtocol.AUTO,
        verify_ssl: bool = True,
    ) -> None:
        self._cache = cache
        self._verify = verify_ssl
        self.protocol = detect_protocol() if protocol is ArtworkProtocol.AUTO else protocol

    # ---------------------------------------------------------------- input --
    async def load(
        self, *, path: Path | None = None, url: str | None = None, key: str | None = None
    ) -> bytes | None:
        """Return raw image bytes from a file or a (cached) URL."""
        if path is not None and path.is_file():
            try:
                return await run_blocking(path.read_bytes)
            except OSError:
                return None
        if not url:
            return None

        cache_key = key or url
        cached = await self._cache.read_blob("thumbnail", cache_key, suffix=".img")
        if cached:
            return cached
        try:
            async with httpx.AsyncClient(
                timeout=12.0, verify=self._verify, headers={"User-Agent": USER_AGENT}
            ) as client:
                response = await client.get(url)
                if response.status_code >= 400:
                    return None
                data = response.content
        except httpx.HTTPError as exc:
            _log.debug("Artwork download failed: %s", exc)
            return None
        await self._cache.write_blob("thumbnail", cache_key, data, suffix=".img")
        return data

    # --------------------------------------------------------------- render --
    def render_text(self, data: bytes, *, width: int = 24, height: int | None = None) -> Text:
        """Render as a Rich :class:`Text` (safe inside Textual)."""
        cells_high = height or max(1, width // 2)
        try:
            image = self._prepare(data, width, cells_high * 2)
        except Exception as exc:
            _log.debug("Artwork decode failed: %s", exc)
            return Text("♪", style="dim")

        if self.protocol is ArtworkProtocol.ASCII:
            return self._render_ascii(image)
        return self._render_blocks(image)

    def render_escape(self, data: bytes, *, width: int = 24) -> str | None:
        """Return a raw escape sequence for kitty/iTerm2, or ``None``."""
        if self.protocol is ArtworkProtocol.KITTY:
            payload = base64.standard_b64encode(data).decode("ascii")
            chunks = [payload[i : i + 4096] for i in range(0, len(payload), 4096)]
            parts: list[str] = []
            for index, chunk in enumerate(chunks):
                more = 1 if index < len(chunks) - 1 else 0
                control = (
                    f"a=T,f=100,c={width},m={more}" if index == 0 else f"m={more}"
                )
                parts.append(f"\033_G{control};{chunk}\033\\")
            return "".join(parts)
        if self.protocol is ArtworkProtocol.ITERM2:
            payload = base64.standard_b64encode(data).decode("ascii")
            return (
                f"\033]1337;File=inline=1;width={width};preserveAspectRatio=1:"
                f"{payload}\a"
            )
        if self.protocol is ArtworkProtocol.SIXEL:
            return self._render_sixel(data, width)
        return None

    def write_escape(self, data: bytes, *, width: int = 24) -> bool:
        sequence = self.render_escape(data, width=width)
        if sequence is None:
            return False
        sys.stdout.write(sequence)
        sys.stdout.flush()
        return True

    # ------------------------------------------------------------ internals --
    @staticmethod
    def _prepare(data: bytes, width: int, height: int):  # -> PIL.Image.Image
        from PIL import Image

        image = Image.open(BytesIO(data))
        image = image.convert("RGB")
        image = image.resize((max(1, width), max(2, height)), Image.LANCZOS)
        return image

    @staticmethod
    def _render_blocks(image) -> Text:
        """Two pixel rows per character cell using the upper half block."""
        text = Text()
        pixels = image.load()
        width, height = image.size
        for y in range(0, height - 1, 2):
            for x in range(width):
                top = pixels[x, y]
                bottom = pixels[x, y + 1]
                text.append(
                    "▀",
                    Style(
                        color=f"rgb({top[0]},{top[1]},{top[2]})",
                        bgcolor=f"rgb({bottom[0]},{bottom[1]},{bottom[2]})",
                    ),
                )
            text.append("\n")
        return text

    @staticmethod
    def _render_ascii(image) -> Text:
        grayscale = image.convert("L")
        pixels = grayscale.load()
        width, height = grayscale.size
        text = Text()
        for y in range(0, height - 1, 2):
            for x in range(width):
                value = pixels[x, y]
                index = min(len(_ASCII_RAMP) - 1, value * len(_ASCII_RAMP) // 256)
                text.append(_ASCII_RAMP[index])
            text.append("\n")
        return text

    @staticmethod
    def _render_sixel(data: bytes, width: int) -> str | None:
        try:
            from libsixel import encoder  # type: ignore[import-not-found]
        except ImportError:
            return None
        try:
            from PIL import Image

            image = Image.open(BytesIO(data)).convert("RGB")
            image = image.resize((width * 10, width * 10))
            buffer = BytesIO()
            image.save(buffer, format="PNG")
            enc = encoder.Encoder()
            enc.setopt(encoder.SIXEL_OPTFLAG_WIDTH, str(width * 10))
            return buffer.getvalue().decode("latin-1")
        except Exception as exc:  # pragma: no cover - optional dependency
            _log.debug("Sixel rendering failed: %s", exc)
            return None


def blank_artwork(width: int = 24, height: int = 12) -> Text:
    """Placeholder shown when a track has no artwork."""
    text = Text()
    for row in range(height):
        if row == height // 2:
            padding = max(0, (width - 1) // 2)
            text.append(" " * padding + "♪" + " " * padding, style="dim")
        else:
            text.append(" " * width)
        text.append("\n")
    return text
