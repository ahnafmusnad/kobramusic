"""Terminal audio visualiser.

A note on honesty: libmpv does not expose decoded PCM to the client without an
audio filter graph writing to a side channel, which is not portable.  The
analyser therefore drives its bands from the backend's amplitude readings
(``peak``/``rms``) shaped by a fixed psychoacoustic-ish response curve, with
per-band smoothing, decay and peak-hold.  The result is a responsive,
music-reactive display rather than a scientifically accurate FFT — and it costs
almost nothing in CPU, which matters in a terminal redraw loop.
"""

from __future__ import annotations

import math
import random
import time

from rich.style import Style
from rich.text import Text

from kobramusic.config.schema import VisualizerConfig
from kobramusic.models.enums import VisualizerStyle

_BAR_GLYPHS = " ▁▂▃▄▅▆▇█"
_ASCII_GLYPHS = " .:-=+*#%"


class SpectrumAnalyzer:
    """Produces a smoothed band array from amplitude samples."""

    def __init__(self, config: VisualizerConfig, *, seed: int | None = None) -> None:
        self._config = config
        self._bands = [0.0] * config.bands
        self._peaks = [0.0] * config.bands
        self._peak_age = [0.0] * config.bands
        self._rng = random.Random(seed if seed is not None else 0xC0FFEE)
        self._phase = 0.0
        self._last = time.monotonic()
        #: Bass bands respond harder; treble decays faster.  Precomputed once.
        self._response = [
            0.35 + 0.65 * math.exp(-3.2 * (index / max(1, config.bands - 1)))
            for index in range(config.bands)
        ]

    def resize(self, bands: int) -> None:
        if bands == len(self._bands):
            return
        self._config.bands = bands
        self._bands = [0.0] * bands
        self._peaks = [0.0] * bands
        self._peak_age = [0.0] * bands
        self._response = [
            0.35 + 0.65 * math.exp(-3.2 * (i / max(1, bands - 1))) for i in range(bands)
        ]

    def update(self, peak: float, rms: float, *, playing: bool = True) -> list[float]:
        """Advance the analyser one frame and return the band values (0..1)."""
        now = time.monotonic()
        delta = min(0.25, now - self._last)
        self._last = now
        self._phase += delta * (1.6 + 2.4 * rms)

        smoothing = self._config.smoothing
        decay = self._config.decay
        energy = max(peak, rms * 1.35) if playing else 0.0

        for index in range(len(self._bands)):
            if energy <= 0.0:
                target = 0.0
            else:
                # Deterministic pseudo-noise keeps bands lively but stable.
                wobble = 0.5 + 0.5 * math.sin(
                    self._phase * (1.0 + index * 0.17) + index * 1.31
                )
                jitter = self._rng.uniform(0.85, 1.15)
                target = energy * self._response[index] * (0.55 + 0.45 * wobble) * jitter
                target = max(0.0, min(1.0, target))

            current = self._bands[index]
            if target > current:
                current += (target - current) * (1.0 - smoothing)
            else:
                current = max(target, current - decay)
            self._bands[index] = max(0.0, min(1.0, current))

            if self._bands[index] >= self._peaks[index]:
                self._peaks[index] = self._bands[index]
                self._peak_age[index] = 0.0
            else:
                self._peak_age[index] += delta
                if self._peak_age[index] > 0.35:
                    self._peaks[index] = max(0.0, self._peaks[index] - decay * 1.6)

        return list(self._bands)

    @property
    def bands(self) -> list[float]:
        return list(self._bands)

    @property
    def peaks(self) -> list[float]:
        return list(self._peaks)

    def reset(self) -> None:
        self._bands = [0.0] * len(self._bands)
        self._peaks = [0.0] * len(self._peaks)


def render_visualizer(
    analyzer: SpectrumAnalyzer,
    config: VisualizerConfig,
    *,
    width: int,
    height: int,
    unicode_icons: bool = True,
) -> Text:
    """Render the analyser state for the given cell dimensions."""
    style = config.style
    if style is VisualizerStyle.OFF or width < 4 or height < 1:
        return Text("")

    bands = analyzer.bands
    peaks = analyzer.peaks
    if not bands:
        return Text("")

    if style in {VisualizerStyle.SPECTRUM, VisualizerStyle.BARS}:
        return _render_bars(bands, peaks, config, width, height, unicode_icons)
    if style is VisualizerStyle.WAVEFORM:
        return _render_waveform(bands, width, height, config)
    if style is VisualizerStyle.OSCILLOSCOPE:
        return _render_oscilloscope(bands, width, height, config)
    return _render_particles(bands, width, height, config)


def _resample(values: list[float], count: int) -> list[float]:
    if count <= 0:
        return []
    if len(values) == count:
        return values
    step = len(values) / count
    return [values[min(len(values) - 1, int(i * step))] for i in range(count)]


def _colour(fraction: float, gradient: bool) -> Style:
    if not gradient:
        return Style(color="cyan")
    if fraction < 0.45:
        return Style(color="green")
    if fraction < 0.75:
        return Style(color="yellow")
    return Style(color="red")


def _render_bars(
    bands: list[float],
    peaks: list[float],
    config: VisualizerConfig,
    width: int,
    height: int,
    unicode_icons: bool,
) -> Text:
    columns = max(1, min(width, len(bands)))
    values = _resample(bands, columns)
    peak_values = _resample(peaks, columns)
    glyphs = _BAR_GLYPHS if unicode_icons else _ASCII_GLYPHS
    levels = len(glyphs) - 1

    text = Text()
    for row in range(height, 0, -1):
        upper = row / height
        lower = (row - 1) / height
        for column in range(columns):
            value = values[column]
            if value >= upper:
                text.append(glyphs[-1], _colour(upper, config.gradient))
            elif value > lower:
                partial = int(((value - lower) / (upper - lower)) * levels)
                text.append(glyphs[max(0, partial)], _colour(upper, config.gradient))
            elif config.peak_hold and lower < peak_values[column] <= upper:
                text.append("─" if unicode_icons else "-", Style(color="white", dim=True))
            else:
                text.append(" ")
        if row > 1:
            text.append("\n")
    return text


def _render_waveform(
    bands: list[float], width: int, height: int, config: VisualizerConfig
) -> Text:
    columns = max(1, width)
    values = _resample(bands, columns)
    centre = height // 2
    text = Text()
    for row in range(height):
        distance = abs(row - centre) / max(1, centre)
        for column in range(columns):
            amplitude = values[column]
            text.append("█" if amplitude >= distance else " ",
                        _colour(1.0 - distance, config.gradient))
        if row < height - 1:
            text.append("\n")
    return text


def _render_oscilloscope(
    bands: list[float], width: int, height: int, config: VisualizerConfig
) -> Text:
    columns = max(1, width)
    values = _resample(bands, columns)
    grid = [[" "] * columns for _ in range(height)]
    centre = (height - 1) / 2
    for column, value in enumerate(values):
        offset = (value - 0.5) * 2 * centre
        row = int(round(centre - offset))
        grid[max(0, min(height - 1, row))][column] = "•"
    text = Text()
    for index, row_cells in enumerate(grid):
        text.append("".join(row_cells), _colour(0.6, config.gradient))
        if index < height - 1:
            text.append("\n")
    return text


def _render_particles(
    bands: list[float], width: int, height: int, config: VisualizerConfig
) -> Text:
    columns = max(1, width)
    values = _resample(bands, columns)
    text = Text()
    for row in range(height, 0, -1):
        threshold = row / height
        for column in range(columns):
            value = values[column]
            if value >= threshold:
                glyph = "✦" if value - threshold > 0.25 else "·"
                text.append(glyph, _colour(threshold, config.gradient))
            else:
                text.append(" ")
        if row > 1:
            text.append("\n")
    return text
