"""Unified search view with debounced input."""

from __future__ import annotations

import asyncio

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.widgets import Input, Static

from kobramusic.constants import SEARCH_DEBOUNCE_SECONDS
from kobramusic.models.enums import SearchScope
from kobramusic.services import Services
from kobramusic.ui.widgets.tables import ResultTable
from kobramusic.utils.async_utils import Debouncer
from kobramusic.utils.logging import get_logger

_log = get_logger("ui.search")

_SCOPE_CYCLE: tuple[SearchScope, ...] = (
    SearchScope.ALL,
    SearchScope.YOUTUBE,
    SearchScope.YOUTUBE_MUSIC,
    SearchScope.PLAYLISTS,
)


class SearchView(Vertical):
    """Search box plus a unified result table."""

    def __init__(self, services: Services) -> None:
        super().__init__(id="view-search")
        self.services = services
        self.scope: SearchScope = SearchScope.ALL
        self._debouncer = Debouncer(
            SEARCH_DEBOUNCE_SECONDS, self._run_search, name="search-debounce"
        )
        self._inflight: asyncio.Task[None] | None = None

    def compose(self) -> ComposeResult:
        yield Static(Text("Search", style="bold"), classes="view-title")
        yield Input(
            placeholder="Search your library, YouTube, or paste a URL…",
            id="search-input",
        )
        yield Static("", id="search-status", classes="subtle")
        yield ResultTable(
            id="search-results",
            unicode_icons=self.services.config.ui.unicode_icons,
        )

    async def load(self, *, force: bool = False) -> None:
        self.focus_input()

    def on_unmount(self) -> None:
        self._cancel_search()

    def _cancel_search(self) -> None:
        self._debouncer.cancel()
        if self._inflight is not None and not self._inflight.done():
            self._inflight.cancel()

    def focus_input(self) -> None:
        try:
            self.query_one("#search-input", Input).focus()
        except Exception:  # pragma: no cover
            pass

    def set_query(self, query: str) -> None:
        try:
            box = self.query_one("#search-input", Input)
        except Exception:  # pragma: no cover
            return
        box.value = query
        box.cursor_position = len(query)

    def cycle_scope(self) -> SearchScope:
        index = _SCOPE_CYCLE.index(self.scope) if self.scope in _SCOPE_CYCLE else 0
        self.scope = _SCOPE_CYCLE[(index + 1) % len(_SCOPE_CYCLE)]
        self._status(f"Scope: {self.scope.label}")
        try:
            query = self.query_one("#search-input", Input).value.strip()
        except Exception:  # pragma: no cover
            return self.scope
        self._cancel_search()
        if query:
            self._debouncer.trigger(query)
        return self.scope

    # ------------------------------------------------------------- events --
    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id != "search-input":
            return
        self._cancel_search()
        value = event.value.strip()
        self.query_one("#search-results", ResultTable).set_results([])
        if not value:
            self._status("")
            return
        self._status(f"Searching {self.scope.label.lower()}…")
        self._debouncer.trigger(value)

    async def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id != "search-input":
            return
        self._debouncer.cancel()
        self._spawn_search(event.value.strip())

    # ------------------------------------------------------------ internals --
    def _spawn_search(self, query: str) -> None:
        """Run a search on a task we own.

        ``_run_search`` must never be awaited directly from an event handler:
        ``asyncio.current_task()`` would then be the widget's message pump, and
        cancelling that later (as the next search does) unmounts the view.
        """
        if self._inflight is not None and not self._inflight.done():
            self._inflight.cancel()
        self._inflight = asyncio.create_task(self._run_search(query))

    async def _run_search(self, query: str) -> None:
        if not query:
            return
        try:
            response = await self.services.search.search(
                query, scope=self.scope, limit=80
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # pragma: no cover
            _log.warning("Search failed: %s", exc)
            self._status(f"Search failed: {exc}")
            return

        if not self.is_attached:  # pragma: no cover - widget detached mid-search
            _log.warning(
                "Search finished after the view was detached; dropping %d results",
                len(response.results),
            )
            return
        try:
            table = self.query_one("#search-results", ResultTable)
        except Exception:  # pragma: no cover - widget torn down mid-search
            return
        table.set_results(response.results)
        pieces = [f"{len(response.results)} results in {response.elapsed:.2f}s"]
        if response.truncated:
            pieces.append("truncated")
        if response.errors:
            pieces.append(f"({'; '.join(response.errors[:2])})")
        self._status(" · ".join(pieces))

    def _status(self, message: str) -> None:
        try:
            self.query_one("#search-status", Static).update(Text(message, style="dim"))
        except Exception:  # pragma: no cover
            pass
