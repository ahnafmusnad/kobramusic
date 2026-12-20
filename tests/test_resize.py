"""Regression tests for zero-width layout probes crashing text folding.

Textual measures ``get_content_height`` at width 0 during the initial
arrangement and on reflow (even for widgets that end up wider).  Rich's fold
path then calls ``range(0, len(text), 0)`` and raises ``ValueError``.  The
compat shim in :mod:`kobramusic.compat` guards against this; these tests mount
the whole app at tiny sizes and flip between small and large terminals to
exercise the crash path.

Note: ``Services.shutdown()`` permanently closes the process-wide executor
pool, so a single ``Services`` instance is reused across all app mounts in
this module.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator

import pytest

from kobramusic.services import Services
from kobramusic.ui.app import KobramusicApp
from kobramusic.utils.paths import make_paths


@pytest.fixture(scope="module")
async def services(tmp_path_factory: pytest.TempPathFactory) -> AsyncGenerator[Services, None]:
    # Never touch the real user profile (config, database, audio device).
    paths = make_paths(tmp_path_factory.mktemp("kobramusic"))
    services = await Services.create(paths=paths, backend="null")
    yield services
    await services.shutdown()


@pytest.mark.asyncio
async def test_mount_at_narrow_width_does_not_crash(services: Services) -> None:
    """The app must mount even when the terminal is far too narrow for the
    fixed sidebar + right-dock columns (26 + 38) to fit."""
    sizes = [(95, 24), (64, 24), (60, 20), (40, 10), (30, 8)]
    for width, height in sizes:
        app = KobramusicApp(services)
        async with app.run_test(size=(width, height)) as pilot:
            await pilot.pause()
            await pilot.pause()


@pytest.mark.asyncio
async def test_resize_small_then_large_does_not_crash(services: Services) -> None:
    """Growing the terminal after it has been made small must not crash."""
    app = KobramusicApp(services)
    async with app.run_test(size=(160, 40)) as pilot:
        await pilot.pause()
        for width, height in ((64, 20), (40, 10), (160, 40), (220, 60)):
            await pilot.resize_terminal(width, height)
            await pilot.pause()
            await pilot.pause()
