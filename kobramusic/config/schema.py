"""Typed configuration schema.

Every section is a dataclass with sane defaults, a ``from_dict`` that ignores
unknown keys (forward compatibility with newer config files) and coerces types
defensively, and a ``to_dict`` that produces TOML-safe primitives.

Validation is *never* fatal: an out-of-range value is clamped and reported
through :meth:`Config.validate` so the application still starts.  A music player
that refuses to launch because ``volume = 150`` would be a bad neighbour.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields, is_dataclass
from pathlib import Path
from typing import Any, Self, TypeVar

from kobramusic.models.enums import (
    ArtworkProtocol,
    AudioQuality,
    DownloadFormat,
    RepeatMode,
    SortDirection,
    SortField,
    StartupScreen,
    VisualizerStyle,
)
from kobramusic.utils.paths import default_paths, expand

T = TypeVar("T")


# --------------------------------------------------------------------------- #
# Coercion helpers
# --------------------------------------------------------------------------- #
def _as_bool(value: Any, fallback: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "yes", "on", "1"}:
            return True
        if lowered in {"false", "no", "off", "0"}:
            return False
    if isinstance(value, (int, float)):
        return bool(value)
    return fallback


def _as_int(value: Any, fallback: int, *, low: int | None = None, high: int | None = None) -> int:
    try:
        result = int(value)
    except (TypeError, ValueError):
        return fallback
    if low is not None:
        result = max(low, result)
    if high is not None:
        result = min(high, result)
    return result


def _as_float(
    value: Any, fallback: float, *, low: float | None = None, high: float | None = None
) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return fallback
    if low is not None:
        result = max(low, result)
    if high is not None:
        result = min(high, result)
    return result


def _as_str(value: Any, fallback: str) -> str:
    if value is None:
        return fallback
    text = str(value).strip()
    return text or fallback


def _as_enum(enum_cls: type[T], value: Any, fallback: T) -> T:
    try:
        return enum_cls(str(value))  # type: ignore[call-arg]
    except (ValueError, TypeError):
        return fallback


def _as_path_list(value: Any) -> list[Path]:
    if not isinstance(value, (list, tuple)):
        return []
    out: list[Path] = []
    for item in value:
        try:
            out.append(expand(str(item)))
        except (OSError, ValueError):
            continue
    return out


def _as_str_list(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if not isinstance(value, (list, tuple)):
        return []
    return [str(item) for item in value]


# --------------------------------------------------------------------------- #
# Sections
# --------------------------------------------------------------------------- #
@dataclass(slots=True)
class GeneralConfig:
    """Application-wide behaviour."""

    startup_screen: StartupScreen = StartupScreen.HOME
    resume_session: bool = True
    confirm_quit: bool = False
    check_for_updates: bool = False
    log_level: str = "INFO"
    single_instance: bool = False

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        return cls(
            startup_screen=_as_enum(StartupScreen, data.get("startup_screen"), StartupScreen.HOME),
            resume_session=_as_bool(data.get("resume_session"), True),
            confirm_quit=_as_bool(data.get("confirm_quit"), False),
            check_for_updates=_as_bool(data.get("check_for_updates"), False),
            log_level=_as_str(data.get("log_level"), "INFO").upper(),
            single_instance=_as_bool(data.get("single_instance"), False),
        )


@dataclass(slots=True)
class PlaybackConfig:
    """Everything the playback engine reads."""

    volume: int = 70
    muted: bool = False
    repeat: RepeatMode = RepeatMode.OFF
    shuffle: bool = False
    speed: float = 1.0
    seek_interval: float = 5.0
    seek_interval_large: float = 30.0
    gapless: bool = True
    crossfade_seconds: float = 0.0
    resume_playback: bool = True
    resume_position: bool = True
    autoplay_on_start: bool = False
    stop_after_current: bool = False
    scrobble_threshold: float = 0.5
    preload_next: bool = True
    remember_bookmarks: bool = True
    auto_radio: bool = True
    radio_batch_size: int = 20
    radio_min_queue: int = 1

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        return cls(
            volume=_as_int(data.get("volume"), 70, low=0, high=100),
            muted=_as_bool(data.get("muted"), False),
            repeat=_as_enum(RepeatMode, data.get("repeat"), RepeatMode.OFF),
            shuffle=_as_bool(data.get("shuffle"), False),
            speed=_as_float(data.get("speed"), 1.0, low=0.25, high=4.0),
            seek_interval=_as_float(data.get("seek_interval"), 5.0, low=1.0, high=120.0),
            seek_interval_large=_as_float(
                data.get("seek_interval_large"), 30.0, low=5.0, high=600.0
            ),
            gapless=_as_bool(data.get("gapless"), True),
            crossfade_seconds=_as_float(data.get("crossfade_seconds"), 0.0, low=0.0, high=12.0),
            resume_playback=_as_bool(data.get("resume_playback"), True),
            resume_position=_as_bool(data.get("resume_position"), True),
            autoplay_on_start=_as_bool(data.get("autoplay_on_start"), False),
            stop_after_current=_as_bool(data.get("stop_after_current"), False),
            scrobble_threshold=_as_float(data.get("scrobble_threshold"), 0.5, low=0.05, high=1.0),
            preload_next=_as_bool(data.get("preload_next"), True),
            remember_bookmarks=_as_bool(data.get("remember_bookmarks"), True),
            auto_radio=_as_bool(data.get("auto_radio"), True),
            radio_batch_size=_as_int(data.get("radio_batch_size"), 20, low=5, high=100),
            radio_min_queue=_as_int(data.get("radio_min_queue"), 1, low=1, high=20),
        )


@dataclass(slots=True)
class AudioConfig:
    """Backend selection and DSP options."""

    backend: str = "mpv"
    output_device: str = "auto"
    normalize_volume: bool = False
    replaygain: str = "no"  # no | track | album
    equalizer_enabled: bool = False
    equalizer_preset: str = "flat"
    equalizer_bands: list[float] = field(default_factory=lambda: [0.0] * 10)
    audio_buffer_seconds: float = 2.0
    exclusive_mode: bool = False
    extra_mpv_options: dict[str, str] = field(default_factory=dict)

    #: Centre frequencies (Hz) for the ten-band equaliser.
    BAND_FREQUENCIES: tuple[int, ...] = field(
        default=(31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000),
        metadata={"serialise": False},
    )

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        raw_bands = data.get("equalizer_bands")
        bands = [0.0] * 10
        if isinstance(raw_bands, (list, tuple)):
            for index, value in enumerate(raw_bands[:10]):
                bands[index] = _as_float(value, 0.0, low=-24.0, high=24.0)
        extra = data.get("extra_mpv_options")
        options = (
            {str(k): str(v) for k, v in extra.items()} if isinstance(extra, dict) else {}
        )
        return cls(
            backend=_as_str(data.get("backend"), "mpv").lower(),
            output_device=_as_str(data.get("output_device"), "auto"),
            normalize_volume=_as_bool(data.get("normalize_volume"), False),
            replaygain=_as_str(data.get("replaygain"), "no").lower(),
            equalizer_enabled=_as_bool(data.get("equalizer_enabled"), False),
            equalizer_preset=_as_str(data.get("equalizer_preset"), "flat"),
            equalizer_bands=bands,
            audio_buffer_seconds=_as_float(
                data.get("audio_buffer_seconds"), 2.0, low=0.1, high=60.0
            ),
            exclusive_mode=_as_bool(data.get("exclusive_mode"), False),
            extra_mpv_options=options,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "backend": self.backend,
            "output_device": self.output_device,
            "normalize_volume": self.normalize_volume,
            "replaygain": self.replaygain,
            "equalizer_enabled": self.equalizer_enabled,
            "equalizer_preset": self.equalizer_preset,
            "equalizer_bands": list(self.equalizer_bands),
            "audio_buffer_seconds": self.audio_buffer_seconds,
            "exclusive_mode": self.exclusive_mode,
            "extra_mpv_options": dict(self.extra_mpv_options),
        }


@dataclass(slots=True)
class LibraryConfig:
    """Local library scanning behaviour."""

    paths: list[Path] = field(default_factory=list)
    watch_folders: bool = True
    watch_interval: float = 300.0
    scan_on_startup: bool = True
    follow_symlinks: bool = False
    read_embedded_artwork: bool = True
    extract_artwork_to_cache: bool = True
    ignore_patterns: list[str] = field(default_factory=lambda: ["*.tmp", "*.part", ".*"])
    default_sort_field: SortField = SortField.ARTIST
    default_sort_direction: SortDirection = SortDirection.ASCENDING
    minimum_duration: float = 3.0
    remove_missing_on_scan: bool = True

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        paths = _as_path_list(data.get("paths"))
        if not paths:
            music = Path.home() / "Music"
            paths = [music] if music.is_dir() else []
        patterns = _as_str_list(data.get("ignore_patterns")) or ["*.tmp", "*.part", ".*"]
        return cls(
            paths=paths,
            watch_folders=_as_bool(data.get("watch_folders"), True),
            watch_interval=_as_float(data.get("watch_interval"), 300.0, low=15.0, high=86400.0),
            scan_on_startup=_as_bool(data.get("scan_on_startup"), True),
            follow_symlinks=_as_bool(data.get("follow_symlinks"), False),
            read_embedded_artwork=_as_bool(data.get("read_embedded_artwork"), True),
            extract_artwork_to_cache=_as_bool(data.get("extract_artwork_to_cache"), True),
            ignore_patterns=patterns,
            default_sort_field=_as_enum(SortField, data.get("default_sort_field"), SortField.ARTIST),
            default_sort_direction=_as_enum(
                SortDirection, data.get("default_sort_direction"), SortDirection.ASCENDING
            ),
            minimum_duration=_as_float(data.get("minimum_duration"), 3.0, low=0.0, high=600.0),
            remove_missing_on_scan=_as_bool(data.get("remove_missing_on_scan"), True),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "paths": [str(p) for p in self.paths],
            "watch_folders": self.watch_folders,
            "watch_interval": self.watch_interval,
            "scan_on_startup": self.scan_on_startup,
            "follow_symlinks": self.follow_symlinks,
            "read_embedded_artwork": self.read_embedded_artwork,
            "extract_artwork_to_cache": self.extract_artwork_to_cache,
            "ignore_patterns": list(self.ignore_patterns),
            "default_sort_field": self.default_sort_field.value,
            "default_sort_direction": self.default_sort_direction.value,
            "minimum_duration": self.minimum_duration,
            "remove_missing_on_scan": self.remove_missing_on_scan,
        }


@dataclass(slots=True)
class DownloadConfig:
    """Download destination, naming and post-processing."""

    directory: Path = field(default_factory=lambda: default_paths().downloads_dir)
    format: DownloadFormat = DownloadFormat.MP3
    quality: AudioQuality = AudioQuality.HIGH
    filename_template: str = "{artist} - {title}"
    organize_by_artist: bool = False
    organize_by_album: bool = False
    embed_metadata: bool = True
    embed_thumbnail: bool = True
    write_lyrics: bool = False
    max_concurrent: int = 2
    add_to_library: bool = True
    overwrite_existing: bool = False
    keep_partial_files: bool = True

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        raw_dir = data.get("directory")
        directory = expand(str(raw_dir)) if raw_dir else default_paths().downloads_dir
        return cls(
            directory=directory,
            format=_as_enum(DownloadFormat, data.get("format"), DownloadFormat.MP3),
            quality=_as_enum(AudioQuality, data.get("quality"), AudioQuality.HIGH),
            filename_template=_as_str(data.get("filename_template"), "{artist} - {title}"),
            organize_by_artist=_as_bool(data.get("organize_by_artist"), False),
            organize_by_album=_as_bool(data.get("organize_by_album"), False),
            embed_metadata=_as_bool(data.get("embed_metadata"), True),
            embed_thumbnail=_as_bool(data.get("embed_thumbnail"), True),
            write_lyrics=_as_bool(data.get("write_lyrics"), False),
            max_concurrent=_as_int(data.get("max_concurrent"), 2, low=1, high=8),
            add_to_library=_as_bool(data.get("add_to_library"), True),
            overwrite_existing=_as_bool(data.get("overwrite_existing"), False),
            keep_partial_files=_as_bool(data.get("keep_partial_files"), True),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "directory": str(self.directory),
            "format": self.format.value,
            "quality": self.quality.value,
            "filename_template": self.filename_template,
            "organize_by_artist": self.organize_by_artist,
            "organize_by_album": self.organize_by_album,
            "embed_metadata": self.embed_metadata,
            "embed_thumbnail": self.embed_thumbnail,
            "write_lyrics": self.write_lyrics,
            "max_concurrent": self.max_concurrent,
            "add_to_library": self.add_to_library,
            "overwrite_existing": self.overwrite_existing,
            "keep_partial_files": self.keep_partial_files,
        }


@dataclass(slots=True)
class YouTubeConfig:
    """yt-dlp tuning."""

    enabled: bool = True
    audio_quality: AudioQuality = AudioQuality.HIGH
    search_results: int = 25
    prefer_music: bool = True
    use_cookies_from_browser: str = ""
    cookies_file: str = ""
    geo_bypass: bool = True
    proxy: str = ""
    max_playlist_items: int = 500
    skip_live: bool = False
    sponsorblock: bool = False
    format_selector: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        return cls(
            enabled=_as_bool(data.get("enabled"), True),
            audio_quality=_as_enum(AudioQuality, data.get("audio_quality"), AudioQuality.HIGH),
            search_results=_as_int(data.get("search_results"), 25, low=5, high=100),
            prefer_music=_as_bool(data.get("prefer_music"), True),
            use_cookies_from_browser=_as_str(data.get("use_cookies_from_browser"), ""),
            cookies_file=_as_str(data.get("cookies_file"), ""),
            geo_bypass=_as_bool(data.get("geo_bypass"), True),
            proxy=_as_str(data.get("proxy"), ""),
            max_playlist_items=_as_int(data.get("max_playlist_items"), 500, low=1, high=10_000),
            skip_live=_as_bool(data.get("skip_live"), False),
            sponsorblock=_as_bool(data.get("sponsorblock"), False),
            format_selector=_as_str(data.get("format_selector"), ""),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "audio_quality": self.audio_quality.value,
            "search_results": self.search_results,
            "prefer_music": self.prefer_music,
            "use_cookies_from_browser": self.use_cookies_from_browser,
            "cookies_file": self.cookies_file,
            "geo_bypass": self.geo_bypass,
            "proxy": self.proxy,
            "max_playlist_items": self.max_playlist_items,
            "skip_live": self.skip_live,
            "sponsorblock": self.sponsorblock,
            "format_selector": self.format_selector,
        }


@dataclass(slots=True)
class UIConfig:
    """Presentation preferences."""

    theme: str = "catppuccin-mocha"
    unicode_icons: bool = True
    # Romanise non-Latin script titles (Bangla, Hindi, CJK, ...) into ASCII so
    # fixed-cell terminals render them readably without breaking column widths.
    # Set False on a terminal that shapes complex scripts correctly.
    transliterate_script: bool = True
    show_sidebar: bool = True
    show_queue_panel: bool = True
    show_lyrics_panel: bool = False
    show_visualizer: bool = True
    show_artwork: bool = True
    artwork_size: int = 34
    artwork_protocol: ArtworkProtocol = ArtworkProtocol.AUTO
    animate_transitions: bool = True
    progress_bar_style: str = "smooth"  # smooth | blocks | ascii
    mouse_support: bool = True
    confirm_destructive_actions: bool = True
    compact_mode: bool = False
    tick_interval: float = 0.25
    notification_position: str = "bottom-right"
    show_status_bar: bool = True

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        return cls(
            theme=_as_str(data.get("theme"), "catppuccin-mocha"),
            unicode_icons=_as_bool(data.get("unicode_icons"), True),
            transliterate_script=_as_bool(data.get("transliterate_script"), True),
            show_sidebar=_as_bool(data.get("show_sidebar"), True),
            show_queue_panel=_as_bool(data.get("show_queue_panel"), True),
            show_lyrics_panel=_as_bool(data.get("show_lyrics_panel"), False),
            show_visualizer=_as_bool(data.get("show_visualizer"), True),
            show_artwork=_as_bool(data.get("show_artwork"), True),
            artwork_protocol=_as_enum(
                ArtworkProtocol, data.get("artwork_protocol"), ArtworkProtocol.AUTO
            ),
            artwork_size=_as_int(data.get("artwork_size"), 34, low=8, high=80),
            animate_transitions=_as_bool(data.get("animate_transitions"), True),
            progress_bar_style=_as_str(data.get("progress_bar_style"), "smooth"),
            mouse_support=_as_bool(data.get("mouse_support"), True),
            confirm_destructive_actions=_as_bool(data.get("confirm_destructive_actions"), True),
            compact_mode=_as_bool(data.get("compact_mode"), False),
            tick_interval=_as_float(data.get("tick_interval"), 0.25, low=0.05, high=2.0),
            notification_position=_as_str(data.get("notification_position"), "bottom-right"),
            show_status_bar=_as_bool(data.get("show_status_bar"), True),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "theme": self.theme,
            "unicode_icons": self.unicode_icons,
            "transliterate_script": self.transliterate_script,
            "show_sidebar": self.show_sidebar,
            "show_queue_panel": self.show_queue_panel,
            "show_lyrics_panel": self.show_lyrics_panel,
            "show_visualizer": self.show_visualizer,
            "show_artwork": self.show_artwork,
            "artwork_protocol": self.artwork_protocol.value,
            "artwork_size": self.artwork_size,
            "animate_transitions": self.animate_transitions,
            "progress_bar_style": self.progress_bar_style,
            "mouse_support": self.mouse_support,
            "confirm_destructive_actions": self.confirm_destructive_actions,
            "compact_mode": self.compact_mode,
            "tick_interval": self.tick_interval,
            "notification_position": self.notification_position,
            "show_status_bar": self.show_status_bar,
        }


@dataclass(slots=True)
class LyricsConfig:
    """Lyrics providers and display."""

    enabled: bool = True
    auto_fetch: bool = True
    providers: list[str] = field(default_factory=lambda: ["local", "lrclib"])
    prefer_synced: bool = True
    save_fetched: bool = True
    offset: float = 0.0
    font_scale: int = 1
    center_active_line: bool = True

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        providers = _as_str_list(data.get("providers")) or ["local", "lrclib"]
        return cls(
            enabled=_as_bool(data.get("enabled"), True),
            auto_fetch=_as_bool(data.get("auto_fetch"), True),
            providers=providers,
            prefer_synced=_as_bool(data.get("prefer_synced"), True),
            save_fetched=_as_bool(data.get("save_fetched"), True),
            offset=_as_float(data.get("offset"), 0.0, low=-30.0, high=30.0),
            font_scale=_as_int(data.get("font_scale"), 1, low=1, high=3),
            center_active_line=_as_bool(data.get("center_active_line"), True),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "auto_fetch": self.auto_fetch,
            "providers": list(self.providers),
            "prefer_synced": self.prefer_synced,
            "save_fetched": self.save_fetched,
            "offset": self.offset,
            "font_scale": self.font_scale,
            "center_active_line": self.center_active_line,
        }


@dataclass(slots=True)
class VisualizerConfig:
    """Audio visualiser appearance."""

    style: VisualizerStyle = VisualizerStyle.SPECTRUM
    bands: int = 32
    fps: int = 20
    smoothing: float = 0.55
    decay: float = 0.12
    gradient: bool = True
    peak_hold: bool = True
    height: int = 16

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        return cls(
            style=_as_enum(VisualizerStyle, data.get("style"), VisualizerStyle.SPECTRUM),
            bands=_as_int(data.get("bands"), 32, low=8, high=128),
            fps=_as_int(data.get("fps"), 20, low=5, high=60),
            smoothing=_as_float(data.get("smoothing"), 0.55, low=0.0, high=0.98),
            decay=_as_float(data.get("decay"), 0.12, low=0.01, high=1.0),
            gradient=_as_bool(data.get("gradient"), True),
            peak_hold=_as_bool(data.get("peak_hold"), True),
            height=_as_int(data.get("height"), 16, low=3, high=30),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "style": self.style.value,
            "bands": self.bands,
            "fps": self.fps,
            "smoothing": self.smoothing,
            "decay": self.decay,
            "gradient": self.gradient,
            "peak_hold": self.peak_hold,
            "height": self.height,
        }


@dataclass(slots=True)
class CacheConfig:
    """Cache sizing and TTL overrides."""

    enabled: bool = True
    max_size_mb: int = 512
    metadata_ttl_hours: int = 168
    stream_url_ttl_minutes: int = 300
    search_ttl_minutes: int = 30
    thumbnail_cache: bool = True
    purge_on_startup: bool = False

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        return cls(
            enabled=_as_bool(data.get("enabled"), True),
            max_size_mb=_as_int(data.get("max_size_mb"), 512, low=16, high=100_000),
            metadata_ttl_hours=_as_int(data.get("metadata_ttl_hours"), 168, low=1, high=8760),
            stream_url_ttl_minutes=_as_int(
                data.get("stream_url_ttl_minutes"), 300, low=1, high=1440
            ),
            search_ttl_minutes=_as_int(data.get("search_ttl_minutes"), 30, low=1, high=1440),
            thumbnail_cache=_as_bool(data.get("thumbnail_cache"), True),
            purge_on_startup=_as_bool(data.get("purge_on_startup"), False),
        )


@dataclass(slots=True)
class NetworkConfig:
    """Timeouts, retries and proxying."""

    timeout: float = 20.0
    connect_timeout: float = 8.0
    retries: int = 3
    user_agent: str = ""
    proxy: str = ""
    verify_ssl: bool = True
    max_concurrent_requests: int = 6

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        return cls(
            timeout=_as_float(data.get("timeout"), 20.0, low=2.0, high=300.0),
            connect_timeout=_as_float(data.get("connect_timeout"), 8.0, low=1.0, high=120.0),
            retries=_as_int(data.get("retries"), 3, low=0, high=10),
            user_agent=_as_str(data.get("user_agent"), ""),
            proxy=_as_str(data.get("proxy"), ""),
            verify_ssl=_as_bool(data.get("verify_ssl"), True),
            max_concurrent_requests=_as_int(
                data.get("max_concurrent_requests"), 6, low=1, high=32
            ),
        )


@dataclass(slots=True)
class PluginConfig:
    """Plugin discovery."""

    enabled: bool = True
    autoload: list[str] = field(default_factory=list)
    disabled: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        return cls(
            enabled=_as_bool(data.get("enabled"), True),
            autoload=_as_str_list(data.get("autoload")),
            disabled=_as_str_list(data.get("disabled")),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "autoload": list(self.autoload),
            "disabled": list(self.disabled),
        }


# --------------------------------------------------------------------------- #
# Root
# --------------------------------------------------------------------------- #
@dataclass(slots=True)
class Config:
    """The complete configuration tree."""

    general: GeneralConfig = field(default_factory=GeneralConfig)
    playback: PlaybackConfig = field(default_factory=PlaybackConfig)
    audio: AudioConfig = field(default_factory=AudioConfig)
    library: LibraryConfig = field(default_factory=LibraryConfig)
    downloads: DownloadConfig = field(default_factory=DownloadConfig)
    youtube: YouTubeConfig = field(default_factory=YouTubeConfig)
    ui: UIConfig = field(default_factory=UIConfig)
    lyrics: LyricsConfig = field(default_factory=LyricsConfig)
    visualizer: VisualizerConfig = field(default_factory=VisualizerConfig)
    cache: CacheConfig = field(default_factory=CacheConfig)
    network: NetworkConfig = field(default_factory=NetworkConfig)
    plugins: PluginConfig = field(default_factory=PluginConfig)

    SECTIONS: tuple[str, ...] = field(
        default=(
            "general",
            "playback",
            "audio",
            "library",
            "downloads",
            "youtube",
            "ui",
            "lyrics",
            "visualizer",
            "cache",
            "network",
            "plugins",
        ),
        metadata={"serialise": False},
    )

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Config:
        def section(name: str) -> dict[str, Any]:
            value = data.get(name)
            return value if isinstance(value, dict) else {}

        return cls(
            general=GeneralConfig.from_dict(section("general")),
            playback=PlaybackConfig.from_dict(section("playback")),
            audio=AudioConfig.from_dict(section("audio")),
            library=LibraryConfig.from_dict(section("library")),
            downloads=DownloadConfig.from_dict(section("downloads")),
            youtube=YouTubeConfig.from_dict(section("youtube")),
            ui=UIConfig.from_dict(section("ui")),
            lyrics=LyricsConfig.from_dict(section("lyrics")),
            visualizer=VisualizerConfig.from_dict(section("visualizer")),
            cache=CacheConfig.from_dict(section("cache")),
            network=NetworkConfig.from_dict(section("network")),
            plugins=PluginConfig.from_dict(section("plugins")),
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialise to TOML-compatible primitives."""
        out: dict[str, Any] = {}
        for name in self.SECTIONS:
            value = getattr(self, name)
            if hasattr(value, "to_dict"):
                out[name] = value.to_dict()
            else:
                out[name] = _dataclass_to_primitive(value)
        return out

    def get(self, dotted: str, fallback: Any = None) -> Any:
        """Read ``section.key`` with a fallback (used by the command palette)."""
        section_name, _, key = dotted.partition(".")
        section = getattr(self, section_name, None)
        if section is None:
            return fallback
        if not key:
            return section
        return getattr(section, key, fallback)

    def set(self, dotted: str, value: Any) -> bool:
        """Assign ``section.key``; returns ``False`` for unknown paths."""
        section_name, _, key = dotted.partition(".")
        section = getattr(self, section_name, None)
        if section is None or not key or not hasattr(section, key):
            return False
        current = getattr(section, key)
        coerced = _coerce_like(current, value)
        setattr(section, key, coerced)
        return True

    def validate(self) -> list[str]:
        """Return a list of human-readable warnings after clamping bad values."""
        warnings: list[str] = []

        if self.audio.backend not in {"mpv", "null"}:
            warnings.append(f"Unknown audio backend {self.audio.backend!r}; falling back to mpv")
            self.audio.backend = "mpv"

        if self.audio.replaygain not in {"no", "track", "album"}:
            warnings.append(f"Invalid replaygain mode {self.audio.replaygain!r}; using 'no'")
            self.audio.replaygain = "no"

        missing = [p for p in self.library.paths if not p.exists()]
        for path in missing:
            warnings.append(f"Library path does not exist: {path}")

        if self.downloads.format.requires_ffmpeg and not _ffmpeg_available():
            warnings.append(
                f"Download format '{self.downloads.format.value}' needs FFmpeg, which was not found"
            )

        if self.playback.crossfade_seconds > 0 and self.playback.gapless:
            warnings.append("Crossfade is enabled; gapless playback will be bypassed")

        if self.ui.progress_bar_style not in {"smooth", "blocks", "ascii"}:
            warnings.append(
                f"Unknown progress bar style {self.ui.progress_bar_style!r}; using 'smooth'"
            )
            self.ui.progress_bar_style = "smooth"

        return warnings


def _dataclass_to_primitive(value: Any) -> Any:
    """Recursively convert a dataclass into TOML-safe primitives."""
    if is_dataclass(value) and not isinstance(value, type):
        out: dict[str, Any] = {}
        for f in fields(value):
            if f.metadata.get("serialise") is False:
                continue
            out[f.name] = _dataclass_to_primitive(getattr(value, f.name))
        return out
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (list, tuple)):
        return [_dataclass_to_primitive(item) for item in value]
    if isinstance(value, dict):
        return {str(k): _dataclass_to_primitive(v) for k, v in value.items()}
    if hasattr(value, "value") and isinstance(getattr(value, "value"), str):
        return value.value
    return value


def _coerce_like(current: Any, new: Any) -> Any:
    """Coerce ``new`` to the runtime type of ``current``."""
    if isinstance(current, bool):
        return _as_bool(new, current)
    if isinstance(current, int) and not isinstance(current, bool):
        return _as_int(new, current)
    if isinstance(current, float):
        return _as_float(new, current)
    if isinstance(current, Path):
        return expand(str(new))
    if isinstance(current, list):
        return list(new) if isinstance(new, (list, tuple)) else [new]
    enum_type = type(current)
    if hasattr(enum_type, "_value2member_map_"):
        return _as_enum(enum_type, new, current)
    return new


def _ffmpeg_available() -> bool:
    from shutil import which

    return which("ffmpeg") is not None


def config_to_toml_dict(config: Config) -> dict[str, Any]:
    """Public helper used by the manager and by tests."""
    return config.to_dict()


def default_config() -> Config:
    return Config()


def config_as_flat_dict(config: Config) -> dict[str, Any]:
    """Flatten to ``section.key`` pairs for the settings screen."""
    flat: dict[str, Any] = {}
    for section_name in config.SECTIONS:
        section = getattr(config, section_name)
        for f in fields(section):
            if f.metadata.get("serialise") is False:
                continue
            flat[f"{section_name}.{f.name}"] = getattr(section, f.name)
    return flat


def _unused_asdict_reference() -> Any:  # pragma: no cover
    """Keep ``asdict`` imported for downstream consumers that expect it."""
    return asdict
