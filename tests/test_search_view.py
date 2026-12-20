"""Regression tests for the search view's Enter-then-Space pump-cancellation bug."""

from __future__ import annotations

import asyncio

import pytest

from kobramusic.models.search import SearchResponse, SearchResult, SearchResultKind
from kobramusic.models.track import TrackSource
from kobramusic.services import Services
from kobramusic.ui.app import KobramusicApp
from kobramusic.utils.paths import make_paths


def _response(query: str) -> SearchResponse:
    return SearchResponse(
        query=query,
        results=[
            SearchResult(
                kind=SearchResultKind.TRACK,
                source=TrackSource.LOCAL,
                title=f"Result for {query}",
                identifier=f"id-{query}",
            )
        ],
    )


@pytest.mark.asyncio
async def test_enter_then_space_keeps_view_mounted(tmp_path):
    """Enter triggers an immediate search; space triggers a debounced one.

    Regression: awaiting ``_run_search`` directly from ``on_input_submitted``
    captured the widget's message-pump task as ``_inflight``; the next search
    then cancelled the pump, unmounting the view from the ContentSwitcher.
    """
    # Never touch the real user profile (config, database, audio device).
    services = await Services.create(paths=make_paths(tmp_path), backend="null")
    app = KobramusicApp(services)

    async def wait_for_rows(pilot, view, deadline=5.0):
        table = view.query_one("#search-results")
        until = asyncio.get_event_loop().time() + deadline
        while asyncio.get_event_loop().time() < until:
            if table.results:
                return
            await pilot.pause()
            await asyncio.sleep(0.02)
        pytest.fail("search results never appeared")

    async with app.run_test() as pilot:
        switcher = app.base_screen.query_one("#content")
        await app.show_view("search")
        view = app.view("search")
        box = view.query_one("#search-input")

        async def fake_search(query, **kw):
            await asyncio.sleep(0.02)
            return _response(query)

        view.services.search.search = fake_search

        box.focus()
        await pilot.pause()
        await pilot.press("h", "e", "l", "l", "o")
        await wait_for_rows(pilot, view)

        await pilot.press("enter")
        await wait_for_rows(pilot, view)
        await pilot.press("space")
        await wait_for_rows(pilot, view)

        assert view.is_attached, "view should stay mounted after Enter then Space"
        assert "view-search" in switcher._nodes._nodes_by_id
        assert view._running, "message pump must not have been cancelled"

        started = asyncio.Event()
        release = asyncio.Event()

        async def slow_search(query, **kw):
            started.set()
            await release.wait()
            return _response(query)

        view.services.search.search = slow_search
        box.value = "slow query"
        await pilot.pause()
        await pilot.press("enter")
        await asyncio.wait_for(started.wait(), timeout=2)
        box.value = ""
        await pilot.pause()
        release.set()
        await pilot.pause()
        assert not view.query_one("#search-results").results

    app.detach()
    await services.shutdown()
