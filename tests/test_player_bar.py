"""Radio indicator rendering on the transport bar."""

from __future__ import annotations

import pytest
from textual.app import App, ComposeResult
from textual.widgets import Static

from kobramusic.models.enums import PlaybackState
from kobramusic.ui.widgets.player import PlayerBar


class _BarApp(App[None]):
    def __init__(self, *, unicode_icons: bool = False) -> None:
        super().__init__()
        self._unicode_icons = unicode_icons

    def compose(self) -> ComposeResult:
        yield PlayerBar(unicode_icons=self._unicode_icons, bar_style="ascii")


def _transport_text(bar: PlayerBar) -> str:
    return str(bar.query_one("#transport", Static).render())


@pytest.mark.asyncio
async def test_radio_indicator_hidden_by_default() -> None:
    app = _BarApp()
    async with app.run_test() as pilot:
        bar = app.query_one(PlayerBar)
        bar.state = PlaybackState.PLAYING
        await pilot.pause()
        assert "rad" not in _transport_text(bar)


@pytest.mark.asyncio
async def test_radio_indicator_shows_when_enabled() -> None:
    app = _BarApp()
    async with app.run_test() as pilot:
        bar = app.query_one(PlayerBar)
        bar.state = PlaybackState.PLAYING
        bar.radio = True
        await pilot.pause()
        assert "rad" in _transport_text(bar)


@pytest.mark.asyncio
async def test_radio_indicator_hides_when_disabled() -> None:
    app = _BarApp()
    async with app.run_test() as pilot:
        bar = app.query_one(PlayerBar)
        bar.state = PlaybackState.PLAYING
        bar.radio = True
        await pilot.pause()
        assert "rad" in _transport_text(bar)

        bar.radio = False
        await pilot.pause()
        assert "rad" not in _transport_text(bar)


@pytest.mark.asyncio
async def test_radio_indicator_unicode_icon() -> None:
    app = _BarApp(unicode_icons=True)
    async with app.run_test() as pilot:
        bar = app.query_one(PlayerBar)
        bar.state = PlaybackState.PLAYING
        bar.radio = True
        await pilot.pause()
        assert "📻" in _transport_text(bar)
