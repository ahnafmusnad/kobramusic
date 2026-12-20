"""Library browser and playlist manager."""

from __future__ import annotations

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.message import Message
from textual.widgets import DataTable, ListItem, ListView, Static, TabbedContent, TabPane

from kobramusic.models.playlist import Playlist, PlaylistKind
from kobramusic.models.track import Track
from kobramusic.services import Services
from kobramusic.ui.widgets.tables import TrackTable
from kobramusic.utils.logging import get_logger
from kobramusic.utils.text import ellipsize, format_duration_long

_log = get_logger("ui.collection")


class LibraryView(Vertical):
    """Tracks, albums, artists and genres from the local library."""

    class AlbumSelected(Message):
        def __init__(self, album: str, artist: str) -> None:
            self.album = album
            self.artist = artist
            super().__init__()

    class ArtistSelected(Message):
        def __init__(self, artist: str) -> None:
            self.artist = artist
            super().__init__()

    def __init__(self, services: Services) -> None:
        super().__init__(id="view-library")
        self.services = services
        self._albums: list = []
        self._artists: list = []
        self._genres: list[tuple[str, int]] = []

    def compose(self) -> ComposeResult:
        yield Static(Text("Local", style="bold"), classes="view-title")
        yield Static("", id="library-summary", classes="subtle")
        with TabbedContent(initial="tab-tracks", id="library-tabs"):
            with TabPane("Tracks", id="tab-tracks"):
                yield TrackTable(
                    id="library-tracks",
                    unicode_icons=self.services.config.ui.unicode_icons,
                    show_path=True,
                )
            with TabPane("Albums", id="tab-albums"):
                yield DataTable(id="library-albums", cursor_type="row", zebra_stripes=True)
            with TabPane("Artists", id="tab-artists"):
                yield DataTable(id="library-artists", cursor_type="row", zebra_stripes=True)
            with TabPane("Genres", id="tab-genres"):
                yield DataTable(id="library-genres", cursor_type="row", zebra_stripes=True)

    def on_mount(self) -> None:
        self.query_one("#library-albums", DataTable).add_columns(
            "Album", "Artist", "Year", "Tracks", "Time"
        )
        self.query_one("#library-artists", DataTable).add_columns(
            "Artist", "Albums", "Tracks", "Time"
        )
        self.query_one("#library-genres", DataTable).add_columns("Genre", "Tracks")

    # ---------------------------------------------------------------- data --
    async def load(self, *, force: bool = False) -> None:
        library = self.services.library
        try:
            tracks = await library.all_tracks(limit=5000)
            self._albums = await library.albums()
            self._artists = await library.artists()
            self._genres = await library.genres()
        except Exception as exc:  # pragma: no cover
            _log.warning("Library view failed to load: %s", exc)
            return

        current = self.services.player.current_track
        self.query_one("#library-tracks", TrackTable).set_tracks(
            tracks, highlight_uid=current.uid if current else None
        )

        albums_table = self.query_one("#library-albums", DataTable)
        albums_table.clear()
        for index, album in enumerate(self._albums):
            albums_table.add_row(
                Text(ellipsize(album.name, 40)),
                Text(ellipsize(album.artist, 28), style="dim"),
                Text(str(album.year or "—"), style="dim"),
                Text(str(album.track_count), style="dim"),
                Text(album.duration_text, style="dim"),
                key=str(index),
            )

        artists_table = self.query_one("#library-artists", DataTable)
        artists_table.clear()
        for index, artist in enumerate(self._artists):
            artists_table.add_row(
                Text(ellipsize(artist.name, 40)),
                Text(str(artist.album_count), style="dim"),
                Text(str(artist.track_count), style="dim"),
                Text(artist.duration_text, style="dim"),
                key=str(index),
            )

        genres_table = self.query_one("#library-genres", DataTable)
        genres_table.clear()
        for index, (genre, count) in enumerate(self._genres):
            genres_table.add_row(
                Text(ellipsize(genre, 40)), Text(str(count), style="dim"), key=str(index)
            )

        total_seconds = sum(a.total_duration for a in self._albums)
        self.query_one("#library-summary", Static).update(
            Text(
                f"{len(tracks)} tracks · {len(self._albums)} albums · "
                f"{len(self._artists)} artists · {format_duration_long(total_seconds)}",
                style="dim",
            )
        )

    # ------------------------------------------------------------ activation --
    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        table_id = event.data_table.id or ""
        try:
            index = int(str(event.row_key.value))
        except (TypeError, ValueError):
            return
        if table_id == "library-albums" and 0 <= index < len(self._albums):
            album = self._albums[index]
            self.post_message(self.AlbumSelected(album.name, album.artist))
        elif table_id == "library-artists" and 0 <= index < len(self._artists):
            self.post_message(self.ArtistSelected(self._artists[index].name))


class PlaylistsView(Vertical):
    """Playlist list on top, contents below."""

    def __init__(self, services: Services) -> None:
        super().__init__(id="view-playlists")
        self.services = services
        self._playlists: list[Playlist] = []
        self._tracks: list[Track] = []

    @property
    def playlists(self) -> list[Playlist]:
        return list(self._playlists)

    def selected_playlist(self) -> Playlist | None:
        try:
            index = self.query_one("#playlist-list", ListView).index
        except Exception:
            return None
        if index is None or not (0 <= index < len(self._playlists)):
            return None
        return self._playlists[index]

    def selected_tracks(self) -> list[Track]:
        return list(self._tracks)

    def compose(self) -> ComposeResult:
        with Vertical(id="playlist-sidebar"):
            yield Static(Text("Playlists", style="bold"), classes="view-title")
            yield ListView(id="playlist-list")
        with Vertical(id="playlist-detail"):
            yield Static("", id="playlist-title", classes="section-header")
            yield Static("", id="playlist-subtitle", classes="subtle")
            yield TrackTable(
                id="playlist-tracks",
                unicode_icons=self.services.config.ui.unicode_icons,
            )

    def on_mount(self) -> None:
        self.query_one("#playlist-sidebar").styles.height = 10

    async def load(self, *, force: bool = False) -> None:
        try:
            self._playlists = [
                playlist
                for playlist in await self.services.playlists.all()
                if playlist.kind is PlaylistKind.STATIC
            ]
        except Exception as exc:  # pragma: no cover
            _log.warning("Could not load playlists: %s", exc)
            return
        list_view = self.query_one("#playlist-list", ListView)
        await list_view.clear()
        # Await the mount so setting ``index`` below refers to real children
        # (otherwise it is clamped away and nothing is selected).
        await list_view.extend(
            ListItem(Static(f"{playlist.kind.icon} {ellipsize(playlist.name, 24)}"))
            for playlist in self._playlists
        )
        if self._playlists:
            list_view.index = 0
            await self.show_playlist(self._playlists[0])
        else:
            self._tracks = []
            self.query_one("#playlist-tracks", TrackTable).set_tracks([])
            self.query_one("#playlist-title", Static).update("No playlists yet")
            self.query_one("#playlist-subtitle", Static).update(
                Text("Press ctrl+a on a track, or import an M3U file.", style="dim")
            )

    async def show_playlist(self, playlist: Playlist) -> None:
        self._tracks = await self.services.playlists.resolve(playlist)
        self.query_one("#playlist-title", Static).update(
            Text(playlist.name, style="bold")
        )
        description = playlist.description or playlist.subtitle
        if playlist.is_smart and playlist.rules is not None:
            description = playlist.rules.describe()
        self.query_one("#playlist-subtitle", Static).update(
            Text(
                f"{len(self._tracks)} tracks · "
                f"{format_duration_long(sum(t.duration or 0 for t in self._tracks))}"
                f" · {description}",
                style="dim",
            )
        )
        current = self.services.player.current_track
        self.query_one("#playlist-tracks", TrackTable).set_tracks(
            self._tracks, highlight_uid=current.uid if current else None
        )

    async def on_list_view_highlighted(self, event: ListView.Highlighted) -> None:
        index = self.query_one("#playlist-list", ListView).index
        if index is not None and 0 <= index < len(self._playlists):
            await self.show_playlist(self._playlists[index])
