"""YouTube client result-mapping and title-cleaning tests."""

from __future__ import annotations

from typing import Any

import pytest

from kobramusic.models.enums import TrackSource
from kobramusic.models.search import SearchResultKind
from kobramusic.youtube.client import YouTubeClient, _clean_title, _is_noise

_EN_DASH = "\u2013"


def _client() -> YouTubeClient:
    """Bare client; these tests never touch the network or the cache."""
    from kobramusic.config.schema import NetworkConfig, YouTubeConfig

    return YouTubeClient(YouTubeConfig(), NetworkConfig(), cache=None)  # type: ignore[arg-type]


def _video_entry(*, title: str, **overrides: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {"id": "abc123def45", "title": title, "_type": "video"}
    entry.update(overrides)
    return entry


def test_clean_title_strips_common_noise() -> None:
    assert _clean_title("Song (Official Audio)") == "Song"
    assert _clean_title("Artist - Song (Official Video)") == "Artist - Song"
    assert _clean_title(f"Artist {_EN_DASH} Song - Lyrics") == f"Artist {_EN_DASH} Song"
    assert _clean_title("Song (HD)") == "Song"
    assert _clean_title("Song [Official Audio]") == "Song"
    assert _clean_title("Song - Official Audio") == "Song"


def test_clean_title_preserves_meaningful_tags() -> None:
    assert _clean_title("Song (With Lyrics)") == "Song (With Lyrics)"
    assert _clean_title("Song (Slowed + Reverb)") == "Song (Slowed + Reverb)"
    assert _clean_title("Song (Acoustic Live)") == "Song (Acoustic Live)"
    assert _clean_title("Song (Official Audio) (Slowed)") == "Song (Slowed)"
    assert _clean_title("Plain Song") == "Plain Song"


def test_is_noise() -> None:
    assert _is_noise("official audio")
    assert _is_noise("lyrics")
    assert _is_noise("4k")
    assert not _is_noise("slowed reverb")
    assert not _is_noise("with lyrics")
    assert not _is_noise("")


def test_music_entry_parses_artist_dash_title() -> None:
    client = _client()
    result = client._entry_to_result(
        _video_entry(title="Arijit Singh - Tum Se Hi (Official Audio)", duration=260),
        music=True,
    )
    assert result is not None
    assert result.kind is SearchResultKind.VIDEO
    assert result.source is TrackSource.YOUTUBE_MUSIC
    assert result.title == "Tum Se Hi"
    assert result.uploader == "Arijit Singh"
    assert result.identifier == "abc123def45"


def test_music_entry_uses_provided_fields() -> None:
    client = _client()
    result = client._entry_to_result(
        _video_entry(
            title="A Different Styled Title",
            track="Proper Song Name",
            artist="The Real Artist",
            album="The Album",
            duration=210,
        ),
        music=True,
    )
    assert result is not None
    assert result.title == "Proper Song Name"
    assert result.uploader == "The Real Artist"
    assert result.subtitle == "The Album"
    assert result.extra["album"] == "The Album"
    assert result.extra["artist"] == "The Real Artist"


def test_plain_youtube_entry_keeps_title() -> None:
    client = _client()
    result = client._entry_to_result(
        _video_entry(title="Artist - Song (Official Audio)", duration=180),
        music=False,
    )
    assert result is not None
    assert result.source is TrackSource.YOUTUBE
    assert result.title == "Artist - Song (Official Audio)"


def test_playlist_and_channel_entries_mapped() -> None:
    client = _client()
    playlist = client._entry_to_result(
        {
            "id": "PL12345",
            "title": "Chill Mix",
            "url": "https://www.youtube.com/playlist?list=PL12345",
            "_type": "playlist",
            "playlist_count": 30,
        },
        music=True,
    )
    assert playlist is not None
    assert playlist.kind is SearchResultKind.PLAYLIST
    assert playlist.item_count == 30

    channel = client._entry_to_result(
        {
            "id": "UC12345",
            "title": "Some Artist",
            "url": "https://www.youtube.com/channel/UC12345",
            "_type": "channel",
        },
        music=True,
    )
    assert channel is not None
    assert channel.kind is SearchResultKind.CHANNEL


class _FakeCache:
    """Records cache reads; stands in for CacheManager."""

    def __init__(self) -> None:
        self.gets = 0
        self.value: list[dict[str, Any]] | None = None

    async def get(self, namespace: str, key: str) -> Any | None:
        self.gets += 1
        return self.value

    async def set(self, namespace: str, key: str, value: Any, *, ttl: float | None = None) -> None:
        self.value = value


@pytest.mark.asyncio
async def test_trending_force_bypasses_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    """A manual refresh must bypass the multi-hour trending cache."""
    from kobramusic.config.schema import NetworkConfig, YouTubeConfig
    from kobramusic.youtube import client as client_mod
    from kobramusic.youtube.client import YouTubeClient

    cache = _FakeCache()
    client = YouTubeClient(YouTubeConfig(), NetworkConfig(), cache=cache)  # type: ignore[arg-type]

    async def fake_run_blocking(func: Any, *args: Any, **kwargs: Any) -> Any:
        return func(*args)

    monkeypatch.setattr(client_mod, "run_blocking", fake_run_blocking)
    monkeypatch.setattr(
        client,
        "_extract_sync",
        lambda uri, opts: {
            "entries": [{"id": f"id{i}", "title": f"Trending {i}", "_type": "video"} for i in range(5)]
        },
    )

    fresh = await client.trending(limit=12, force=True)
    assert cache.gets == 0, "force=True must skip the cache read"
    assert len(fresh) == 5

    cached = await client.trending(limit=12)
    assert cache.gets == 1, "non-force calls must hit the cache"
    assert [r.identifier for r in cached] == [r.identifier for r in fresh]
