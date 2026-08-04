# Kobramusic

**A terminal based RAM-efficient music player** — local library, YouTube streaming, synced
lyrics, album artwork and a real audio visualiser, all inside your terminal.

Kobramusic is built on [Textual](https://textual.textualize.io/), plays audio
through **libmpv**, and resolves remote media with **yt-dlp**. Local files and
YouTube videos live in the *same* queue, so you never have to think about where
a track came from.

- Homepage: <https://github.com/kobramusic/kobramusic>
- Documentation: <https://github.com/kobramusic/kobramusic/tree/main/docs>
- Issue tracker: <https://github.com/kobramusic/kobramusic/issues>

---

## Highlights

| Area | What you get |
| --- | --- |
| Playback | Gapless, seeking, speed control, repeat/shuffle, bookmarks, resume |
| Sources | Local files (MP3, FLAC, OGG, OPUS, M4A, WAV…) and YouTube / YT Music |
| Library | Incremental scanning of 100k+ files, FTS5 search, folder watching |
| Queue | Add next/last, reorder, undo/redo, persistence between sessions |
| Playlists | Static, smart (rule-based), M3U/PLS import & export, YouTube import |
| Downloads | Concurrent yt-dlp jobs with progress, ETA, cancel, auto-import |
| Lyrics | Local `.lrc`, embedded tags, LRCLIB fallback, scrolling + click-to-seek |
| Artwork | Kitty / iTerm2 / Sixel escape codes, half-block and ASCII fallbacks |
| Themes | Catppuccin, Nord, Gruvbox, Dracula, Solarized, Tokyo Night, custom TOML |
| Extensible | Plugin API for lyrics providers, search providers and commands |

---

## Installation

Kobramusic needs **Python 3.11+** and **libmpv**. FFmpeg is required only if you
want to convert downloads to MP3/FLAC/WAV/OPUS.

```bash
# Debian / Ubuntu
sudo apt install libmpv2 ffmpeg      # older releases: libmpv1

# Fedora
sudo dnf install mpv-libs ffmpeg

# Arch
sudo pacman -S mpv ffmpeg

# macOS
brew install mpv ffmpeg
```

**Quick install from the GitHub repo** — the one-shot installer handles
everything: it installs Python 3.11+ and libmpv if they are missing, sets up an
isolated environment, puts `kobramusic` on your PATH and adds it to your
applications menu.

```bash
git clone https://github.com/kobramusic/kobramusic
cd kobramusic
bash install.sh
```

Or install Kobramusic directly:

```bash
pipx install kobramusic          # recommended: isolated environment
# or
pip install --user kobramusic
```

Full details — including Windows notes and troubleshooting — are in
[`docs/installation.md`](docs/installation.md).

---

## Quick start

```bash
kobramusic                                    # launch the interface
kobramusic play ~/Music/Albums/Kind\ of\ Blue # queue a folder
kobramusic play "https://youtu.be/dQw4w9WgXcQ"
kobramusic search "Imagine Dragons"           # print results and exit
kobramusic playlist "Road trip"
kobramusic download "<url>" --headless
kobramusic scan --headless                    # rebuild the library index
kobramusic --debug                            # verbose logging
```

On first run Kobramusic creates `~/.config/kobramusic/config.toml`, seeds five
smart playlists, and scans `~/Music` if it exists. Point it somewhere else by
editing `library.paths` or pressing `,` inside the app.

---

## Key bindings (defaults)

| Key | Action | Key | Action |
| --- | --- | --- | --- |
| `Space` / `p` | Play / pause | `/` | Search |
| `n` / `b` | Next / previous | `Ctrl+P` or `:` | Command palette |
| `←` / `→` | Seek ∓5 s | `1`–`6` | Jump to a view |
| `Shift+←/→` | Seek ∓30 s | `a` / `A` | Enqueue last / next |
| `+` / `-` | Volume | `f` | Toggle favourite |
| `m` | Mute | `d` | Download selection |
| `r` / `s` | Repeat / shuffle | `e` | Edit metadata |
| `F1`–`F6` | Toggle panels | `?` | Help |
| `u` / `Ctrl+Y` | Undo / redo queue | `q` | Quit |

Everything is rebindable in `~/.config/kobramusic/keymap.toml`. See
[`docs/keybindings.md`](docs/keybindings.md).

---

## Architecture in one paragraph

Services are constructed once in `kobramusic/services.py` and communicate only
through a typed asynchronous event bus. The playback engine owns the queue and
a pluggable audio backend; it never imports UI code, which is why `--headless`
works and why the whole stack is testable without a terminal. The Textual app
subscribes to events and mirrors them into reactive widget attributes — it
polls nothing. Read more in [`docs/architecture.md`](docs/architecture.md).

---

## Development

```bash
pip install -e ".[dev]"
pytest                 # test suite
ruff check kobramusic    # lint
mypy kobramusic          # type check
textual run --dev kobramusic.ui.app:KobramusicApp   # live CSS reloading
```

No libmpv on your machine? Run with `--backend null` for a silent backend that
still exercises the queue, statistics and the entire UI.

---

## License

MIT. Contributions welcome — please open an issue at
<https://github.com/kobramusic/kobramusic/issues> before starting large changes.
