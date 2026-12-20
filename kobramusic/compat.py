"""Small compatibility shims applied at import time.

Two things in the lower layers need a nudge before the UI is imported:

1. ``Widget.Message`` — several widgets in :mod:`kobramusic.ui.widgets` declare
   their custom messages as ``class Foo(Widget.Message)``.  Textual exposes the
   base class as :class:`textual.message.Message`; aliasing it onto ``Widget``
   keeps those declarations working across Textual versions that do (and do
   not) provide the alias themselves.

2. (removed) ``MpvBackend`` now reads the equaliser band frequencies from
   the config instance itself, so the old ``set_equalizer`` override -- which
   also wiped the visualiser's ``astats`` filter -- is no longer needed.

Importing this module is idempotent and cheap; it never imports libmpv.
"""

from __future__ import annotations

from typing import Any

# --------------------------------------------------------------------------- #
# 1. Textual: Widget.Message alias
# --------------------------------------------------------------------------- #
try:  # pragma: no cover - textual is a hard dependency of the UI only
    from textual.message import Message as _Message
    from textual.widget import Widget as _Widget

    if not hasattr(_Widget, "Message"):
        _Widget.Message = _Message  # type: ignore[attr-defined]
except Exception:  # pragma: no cover - headless installs without textual
    pass


# --------------------------------------------------------------------------- #
# 3. Rich: guard text folding against a zero-width layout probe
# --------------------------------------------------------------------------- #
try:  # pragma: no cover - rich is a hard dependency of the UI only
    from rich import _wrap as _rich_wrap
    from rich import cells as _rich_cells

    _orig_chop_cells = _rich_cells.chop_cells

    def _chop_cells_safe(
        text: str, width: int, unicode_version: str = "auto"
    ) -> list[str]:
        """Never fold at a non-positive width.

        Textual probes ``get_content_height`` with ``width=0`` during the
        initial arrangement (and again after any reflow), even for widgets
        that will end up wider.  Rich's fold path then calls
        ``range(0, len(text), 0)`` and raises ``ValueError``; treat the probe
        like a clipped renderable instead.
        """
        if width <= 0:
            return [text]
        return _orig_chop_cells(text, width, unicode_version)

    _rich_cells.chop_cells = _chop_cells_safe
    _rich_wrap.chop_cells = _chop_cells_safe  # type: ignore[attr-defined]
except Exception:  # pragma: no cover - headless installs without rich
    pass


# --------------------------------------------------------------------------- #
# 4. Diagnostic: log unexpected detachments of the main content views
# --------------------------------------------------------------------------- #
try:  # pragma: no cover - textual is a hard dependency of the UI only
    from textual.widget import Widget as _Widget

    _orig_message_loop_exit = _Widget._message_loop_exit

    async def _patched_message_loop_exit(self: Any) -> None:
        """Log when a main-content view is torn down while the app is alive.

        Views only leave the DOM when the app is shutting down, so any other
        teardown points at the race that has intermittently left
        ``#view-*`` missing from the ``ContentSwitcher``.
        """
        try:
            widget_id = getattr(self, "id", None)
            app_exit = getattr(getattr(self, "app", None), "_exit", True)
            if (
                widget_id in {"view-home", "view-library", "view-playlists", "view-queue",
                              "view-search", "view-downloads", "view-statistics",
                              "view-settings", "content"}
                and not app_exit
            ):
                from kobramusic.utils.logging import get_logger

                get_logger("ui.dom").warning(
                    "Unexpected teardown of %s (id=%r) while the app is running",
                    type(self).__name__,
                    widget_id,
                )
        except Exception:  # pragma: no cover - never break teardown
            pass
        return await _orig_message_loop_exit(self)

    _Widget._message_loop_exit = _patched_message_loop_exit  # type: ignore[method-assign]
except Exception:  # pragma: no cover - headless installs without textual
    pass


def apply() -> None:
    """No-op hook so callers can be explicit about applying the shims."""
    return None
