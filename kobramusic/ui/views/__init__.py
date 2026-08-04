"""Main-content views.

Each view is a self-contained widget with an ``id`` matching the sidebar key
(``view-home``, ``view-library``, …) and an ``async def load()`` that the
application calls whenever the view becomes visible.  Views never reach into
each other; they talk to services and post messages upward.
"""

from __future__ import annotations

from kobramusic.ui.views.collection import LibraryView, PlaylistsView
from kobramusic.ui.views.downloads_view import DownloadsView
from kobramusic.ui.views.home import HomeView
from kobramusic.ui.views.queue_view import QueueView
from kobramusic.ui.views.search_view import SearchView
from kobramusic.ui.views.settings_view import SettingsView
from kobramusic.ui.views.stats_view import StatsView

__all__ = [
    "DownloadsView",
    "HomeView",
    "LibraryView",
    "PlaylistsView",
    "QueueView",
    "SearchView",
    "SettingsView",
    "StatsView",
]

#: Sidebar navigation key → ContentSwitcher child id.
VIEW_IDS: dict[str, str] = {
    "home": "view-home",
    "library": "view-library",
    "playlists": "view-playlists",
    "queue": "view-queue",
    "search": "view-search",
    "downloads": "view-downloads",
    "statistics": "view-statistics",
    "settings": "view-settings",
}
