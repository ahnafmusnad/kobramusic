# Configuration reference

Kobramusic reads two TOML files, created on first run:

| File | Purpose |
| --- | --- |
| `~/.config/kobramusic/config.toml` | All settings |
| `~/.config/kobramusic/keymap.toml` | Key bindings |

`kobramusic config path` prints both locations. Press `,` inside the app to edit
settings interactively, or `Ctrl+Shift+R` to reload the files from disk.

Locations follow the XDG spec and can be overridden with the environment
variables `KOBRAMUSIC_CONFIG_DIR`, `KOBRAMUSIC_DATA_DIR`, `KOBRAMUSIC_CACHE_DIR`,
`KOBRAMUSIC_STATE_DIR` and `KOBRAMUSIC_DOWNLOAD_DIR`. `--portable DIR` puts
everything under one folder.

Invalid values are **clamped, not fatal** — Kobramusic starts anyway and reports
the correction. A malformed file is moved to `config.toml.broken` and defaults
are used, so your original is never lost.

---

## `[general]`

| Key | Type | Default | Notes |
| --- | --- | --- | --- |
| `startup_screen` | `home` \| `library` \| `playlists` \| `queue` \| `search` \| `last` | `home` | |
| `resume_session` | bool | `true` | Restore the previous queue |
| `confirm_quit` | bool | `false` | |
| `check_for_updates` | bool | `false` | |
| `log_level` | string | `INFO` | |
| `single_instance` | bool | `false` | |

## `[playback]`

| Key | Type | Default |
| --- | --- | --- |
| `volume` | 0–100 | `70` |
| `muted` | bool | `false` |
| `repeat` | `off` \| `one` \| `all` | `off` |
| `shuffle` | bool | `false` |
| `speed` | 0.25–4.0 | `1.0` |
| `seek_interval` | seconds | `5.0` |
| `seek_interval_large` | seconds | `30.0` |
| `gapless` | bool | `true` |
| `crossfade_seconds` | 0–12 | `0.0` |
| `resume_playback` | bool | `true` |
| `resume_position` | bool | `true` |
| `autoplay_on_start` | bool | `false` |
| `scrobble_threshold` | 0.05–1.0 | `0.5` |
| `preload_next` | bool | `true` |
| `remember_bookmarks` | bool | `true` |

## `[audio]`

| Key | Default | Notes |
| --- | --- | --- |
| `backend` | `mpv` | `mpv` or `null` (silent) |
| `output_device` | `auto` | |
| `replaygain` | `no` | `no` \| `track` \| `album` |
| `equalizer_enabled` | `false` | |
| `equalizer_bands` | ten zeros | dB, −24…+24, at 31 Hz … 16 kHz |
| `audio_buffer_seconds` | `2.0` | |
| `extra_mpv_options` | `{}` | Passed straight to libmpv |

## `[library]`

```toml
[library]
paths = ["~/Music", "/mnt/nas/flac"]
watch_folders = true
watch_interval = 300.0
scan_on_startup = true
follow_symlinks = false
read_embedded_artwork = true
extract_artwork_to_cache = true
ignore_patterns = ["*.tmp", "*.part", ".*"]
default_sort_field = "artist"
default_sort_direction = "asc"
minimum_duration = 3.0
remove_missing_on_scan = true
```

## `[downloads]`

| Key | Default | Notes |
| --- | --- | --- |
| `directory` | `~/Music/Kobramusic` | |
| `format` | `mp3` | `mp3`, `flac`, `m4a`, `opus`, `wav`, `best` |
| `quality` | `high` | `low`/`medium`/`high`/`best` → 64/128/192/320 kbps |
| `filename_template` | `{artist} - {title}` | also `{album}`, `{year}`, `{track}` |
| `organize_by_artist` / `organize_by_album` | `false` | |
| `embed_metadata` / `embed_thumbnail` | `true` | needs FFmpeg |
| `max_concurrent` | `2` | |
| `add_to_library` | `true` | |

## `[youtube]`

| Key | Default | Notes |
| --- | --- | --- |
| `enabled` | `true` | |
| `audio_quality` | `high` | |
| `search_results` | `25` | |
| `prefer_music` | `true` | biases searches toward music |
| `use_cookies_from_browser` | `""` | `firefox`, `chrome`, … |
| `cookies_file` | `""` | Netscape cookie jar |
| `geo_bypass` | `true` | |
| `proxy` | `""` | |
| `sponsorblock` | `false` | strips non-music segments on download |
| `format_selector` | `""` | raw yt-dlp expression; overrides quality |

## `[ui]`

| Key | Default | Notes |
| --- | --- | --- |
| `theme` | `catppuccin-mocha` | |
| `unicode_icons` | `true` | |
| `show_sidebar` / `show_queue_panel` / `show_visualizer` / `show_artwork` | `true` | |
| `show_lyrics_panel` | `false` | |
| `artwork_protocol` | `auto` | `kitty`, `iterm2`, `sixel`, `blocks`, `ascii`, `none` |
| `artwork_size` | `24` | cells |
| `progress_bar_style` | `smooth` | `smooth`, `blocks`, `ascii` |
| `tick_interval` | `0.25` | UI refresh period |
| `confirm_destructive_actions` | `true` | |

## `[lyrics]`, `[visualizer]`, `[cache]`, `[network]`, `[plugins]`

```toml
[lyrics]
enabled = true
auto_fetch = true
providers = ["local", "embedded", "lrclib"]
prefer_synced = true
save_fetched = true
offset = 0.0

[visualizer]
style = "spectrum"     # off | spectrum | bars | waveform | oscilloscope | particles
bands = 32
fps = 20
smoothing = 0.55
gradient = true
peak_hold = true
height = 8

[cache]
enabled = true
max_size_mb = 512
metadata_ttl_hours = 168
stream_url_ttl_minutes = 300
search_ttl_minutes = 30

[network]
timeout = 20.0
retries = 3
proxy = ""
verify_ssl = true

[plugins]
enabled = true
disabled = []
```

---

## Custom themes

Drop a TOML file into `~/.config/kobramusic/themes/`:

```toml
[theme]
name = "Midnight"
dark = true
background = "#0b0e14"
surface    = "#0f131a"
panel      = "#151a23"
foreground = "#bfbdb6"
muted      = "#8a8986"
primary    = "#59c2ff"
accent     = "#ffb454"
success    = "#7fd962"
warning    = "#e6b450"
error      = "#f26d78"
border     = "#1f2430"
progress   = "#59c2ff"
progress_bg = "#1f2430"
```

Select it with `ui.theme = "midnight"` or press `F6`.
