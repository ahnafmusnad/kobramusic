"""Full-screen cobra splash, shown while startup content loads."""

from __future__ import annotations

import contextlib

from textual.app import ComposeResult
from textual.containers import Vertical
from textual.screen import Screen
from textual.widgets import Static

from kobramusic.ui.widgets.logo import render_logo_text


class SplashScreen(Screen[None]):
    """Full-window loading overlay: the cobra logo centred on both axes.

    The base app is composed underneath but this screen is pushed on top so
    nothing of the player UI is visible until the splash is dismissed by the
    app once startup content (e.g. Home suggestions / trending) has loaded.
    """

    DEFAULT_CSS = """
    SplashScreen {
        background: $tm-background;
        align: center middle;
    }
    .splash-wrap {
        width: 100%;
        height: auto;
        align: center middle;
    }
    #splash-logo {
        width: 100%;
        content-align: center middle;
        height: auto;
    }
    #splash-tag {
        width: 100%;
        color: $tm-muted;
        text-style: bold;
        content-align: center top;
        padding-top: 1;
    }
    """

    def compose(self) -> ComposeResult:
        with Vertical(classes="splash-wrap"):
            yield Static(render_logo_text(), id="splash-logo")
            yield Static("loading...", id="splash-tag")

    def set_status(self, message: str) -> None:
        """Update the message shown under the logo."""
        with contextlib.suppress(Exception):  # tag may not exist yet
            self.query_one("#splash-tag", Static).update(message)