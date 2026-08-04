"""Home screen: recommendations and trending music."""

from __future__ import annotations

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.widgets import Static

from kobramusic.services import Services
from kobramusic.ui.widgets.tables import ResultTable
from kobramusic.utils.logging import get_logger

_log = get_logger("ui.home")


class HomeView(VerticalScroll):
    """Aggregated dashboard shown at startup."""

    def __init__(self, services: Services) -> None:
        super().__init__(id="view-home")
        self.services = services
        self._loaded = False

    def compose(self) -> ComposeResult:
        yield Static(Text("Home", style="bold"), classes="view-title")

        yield Static("Suggested for you", id="home-suggested-header", classes="section-header")
        yield ResultTable(
            id="home-suggested",
            unicode_icons=self.services.config.ui.unicode_icons,
        )

        yield Static("Trending on YouTube", id="home-trending-header", classes="section-header")
        yield ResultTable(
            id="home-trending",
            unicode_icons=self.services.config.ui.unicode_icons,
        )

    async def load(self, *, force: bool = False) -> None:
        """Populate every section; cheap enough to re-run on library changes."""
        if self._loaded and not force:
            return
        self._loaded = True
        await self._load_suggested()
        await self._load_trending(force=force)

    async def _load_suggested(self) -> None:
        try:
            suggested = await self.services.search.suggest(limit=8)
        except Exception as exc:  # pragma: no cover - network hiccup
            _log.warning("Home view could not load suggestions: %s", exc)
            suggested = []
        header = self.query_one("#home-suggested-header", Static)
        table = self.query_one("#home-suggested", ResultTable)
        if not suggested:
            header.display = False
            table.display = False
            return
        header.display = True
        table.display = True
        table.set_results(suggested)

    async def _load_trending(self, *, force: bool = False) -> None:
        table = self.query_one("#home-trending", ResultTable)
        if not self.services.config.youtube.enabled:
            table.display = False
            return
        try:
            results = await self.services.youtube.trending(limit=12, force=force)
        except Exception as exc:
            _log.debug("Trending unavailable: %s", exc)
            results = []
        table.set_results(results)
