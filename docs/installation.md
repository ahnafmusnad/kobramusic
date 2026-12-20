# Installation

Kobramusic requires **Python 3.11 or newer** and the **libmpv** shared library.

## 1. System dependencies

### libmpv (required)

`python-mpv` is a thin binding — it loads `libmpv.so` / `libmpv.dylib` /
`mpv-2.dll` at runtime and will not work without it.

| Platform | Command |
| --- | --- |
| Debian / Ubuntu 22.04+ | `sudo apt install libmpv2` |
| Debian / Ubuntu (older) | `sudo apt install libmpv1` |
| Fedora / RHEL | `sudo dnf install mpv-libs` |
| Arch / Manjaro | `sudo pacman -S mpv` |
| openSUSE | `sudo zypper install libmpv2` |
| Alpine | `sudo apk add mpv-libs` |
| macOS | `brew install mpv` |
| FreeBSD | `sudo pkg install mpv` |

**Windows:** download a `libmpv` build from
<https://sourceforge.net/projects/mpv-player-windows/files/libmpv/>, extract
`libmpv-2.dll`, rename it to `mpv-2.dll`, and place it either next to your
`python.exe` or anywhere on `PATH`.

### FFmpeg (optional)

Needed only for converting downloads to MP3, FLAC, WAV or OPUS, and for
embedding thumbnails. Downloading in the site's native format (`format = "best"`)
works without it.

```bash
sudo apt install ffmpeg    # or brew / pacman / dnf install ffmpeg
```

## 2. Install Kobramusic

```bash
pipx install kobramusic      # recommended
pip install --user kobramusic
```

### One-shot installer (from the GitHub repo)

The repository ships `install.sh`, which does everything for you:

- installs **Python 3.11+** via your package manager when it is missing
  (including the `venv` module Debian/Ubuntu hides in a separate package),
- installs **libmpv** when it is missing,
- creates a virtual environment and installs Kobramusic into it,
- adds a `kobramusic` command to `~/.local/bin` (add it to your PATH if needed),
- installs a **desktop entry** so Kobramusic appears in your applications menu.

```bash
git clone https://github.com/ahnafmusnad/kobramusic
cd kobramusic
bash install.sh                  # full setup
bash install.sh --no-dev         # skip test/lint extras
bash install.sh --skip-system    # only install the Python package
bash install.sh --no-shortcuts   # skip the PATH launcher + desktop entry
bash install.sh --with-ffmpeg    # also install ffmpeg
bash install.sh --with-sixel     # enable Sixel artwork support
```

It keeps working even when Python is not installed at all — the only thing the
script cannot do is replace a Python that is older than 3.11, in which case it
prints per-distro instructions for installing a newer one.

Optional extras:

```bash
pip install "kobramusic[sixel]"   # Sixel artwork support
pip install "kobramusic[dev]"     # test + lint toolchain
```

## 3. From source

```bash
git clone https://github.com/ahnafmusnad/kobramusic
cd kobramusic
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest
kobramusic
```

## 4. Verify

```bash
kobramusic --version
kobramusic config path        # shows config.toml and keymap.toml locations
kobramusic scan --headless    # indexes your library and prints a summary
```

If Kobramusic starts but the status bar says `backend: null (silent)`, libmpv was
not found. Check that the library is installed and visible:

```bash
python -c "import mpv; print(mpv.MPV().mpv_version)"
```

## Troubleshooting

**`OSError: cannot load library 'libmpv.so.2'`**
Install libmpv (above). On Linux, `sudo ldconfig` after a manual install.

**No sound, but playback progresses**
Check `audio.output_device` in the config; `kobramusic` lists available devices in
Settings. Try `output_device = "auto"`.

**YouTube playback fails with "Sign in to confirm"**
Set `youtube.use_cookies_from_browser = "firefox"` (or `chrome`, `chromium`,
`edge`, `brave`, `safari`) so yt-dlp can reuse your session. On Linux,
Chromium-based browsers need the `secretstorage` package (installed
automatically) to decrypt their cookies; if the cookies still cannot be read,
Kobramusic logs a warning and carries on without them.

**yt-dlp errors on previously working videos / tracks skip with "could not be opened"**
Upgrade it inside Kobramusic's virtualenv:
`.venv/bin/pip install -U "yt-dlp[default,deno]"` (re-running `install.sh`
does this too). YouTube changes frequently and yt-dlp ships fixes weekly. The
`deno` extra provides the JavaScript runtime yt-dlp needs to unlock YouTube's
audio streams; without it many videos only offer storyboard images.

**Broken artwork or garbled output**
Set `ui.artwork_protocol = "blocks"` (or `"ascii"`) and
`ui.unicode_icons = false` for very old terminals.

**Terminal locks up after a crash**
Run `reset` (or `stty sane`). Crash details are written to
`kobramusic.crash.log` in the state directory — attach it when reporting at
<https://github.com/ahnafmusnad/kobramusic/issues>.

## Uninstall

```bash
pipx uninstall kobramusic          # or: pip uninstall kobramusic
rm -f ~/.local/bin/kobramusic ~/.local/share/applications/kobramusic.desktop
rm -rf ~/.config/kobramusic ~/.local/share/kobramusic ~/.cache/kobramusic
```
