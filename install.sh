#!/usr/bin/env bash
# Kobramusic installer for Unix-like systems.
#
#   bash install.sh                  # full setup: Python + deps + app + launcher
#   bash install.sh --no-dev         # skip test/lint extras
#   bash install.sh --skip-system    # only install the Python package
#   bash install.sh --no-shortcuts   # skip the PATH launcher and desktop entry
#   bash install.sh --with-ffmpeg    # also install ffmpeg (download conversion)
#   bash install.sh --with-sixel     # enable Sixel artwork support
#
# The script installs Python 3.11+ and libmpv when they are missing, creates a
# virtual environment, installs Kobramusic, adds a `kobramusic` command to
# ~/.local/bin and a desktop entry so it shows up in your applications menu.
#
# Windows users: see docs/installation.md for manual libmpv + pip steps.

set -euo pipefail

REPO_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_DIR"

INSTALL_DEV=1
INSTALL_SYSTEM=1
INSTALL_SHORTCUTS=1
WITH_FFMPEG=0
WITH_SIXEL=0
USE_VIRTUALENV=0

usage() {
    sed -n '2,10p' "$0"
    exit 0
}

for arg in "$@"; do
    case "$arg" in
        --no-dev) INSTALL_DEV=0 ;;
        --skip-system) INSTALL_SYSTEM=0 ;;
        --no-shortcuts) INSTALL_SHORTCUTS=0 ;;
        --with-ffmpeg) WITH_FFMPEG=1 ;;
        --with-sixel) WITH_SIXEL=1 ;;
        --help | -h) usage ;;
        *)
            echo "Unknown option: $arg" >&2
            usage
            ;;
    esac
done

say() { printf '\n\033[1;32m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33mwarning: %s\033[0m\n' "$*" >&2; }

run_as_root() {
    if [ "$(id -u)" = 0 ]; then
        "$@"
    elif command -v sudo >/dev/null 2>&1; then
        sudo "$@"
    else
        echo "error: root access is required to install system packages." >&2
        echo "       Run this script as root, or re-run with --skip-system." >&2
        return 1
    fi
}

# Install one or more packages with the detected package manager.
pkg() {
    if command -v apt-get >/dev/null 2>&1; then
        run_as_root apt-get update >/dev/null 2>&1 || true
        run_as_root apt-get install -y "$@"
    elif command -v dnf >/dev/null 2>&1; then
        run_as_root dnf install -y "$@"
    elif command -v pacman >/dev/null 2>&1; then
        run_as_root pacman -S --noconfirm "$@"
    elif command -v zypper >/dev/null 2>&1; then
        run_as_root zypper --non-interactive install "$@"
    elif command -v apk >/dev/null 2>&1; then
        run_as_root apk add "$@"
    elif command -v brew >/dev/null 2>&1; then
        brew install "$@"
    elif command -v pkg >/dev/null 2>&1; then
        run_as_root pkg install -y "$@"
    else
        warn "no supported package manager detected."
        return 1
    fi
}

# Add a bin dir to PATH in the user's shell profile (bash/zsh/fish aware).
add_to_path() {
    local bin_dir="$1" rcfile=""
    case "${SHELL:-}" in
        *fish) rcfile="$HOME/.config/fish/config.fish" ;;
        *zsh) rcfile="$HOME/.zshrc" ;;
        *) rcfile="$HOME/.bashrc" ;;
    esac
    if [ -z "$rcfile" ] || [ ! -f "$rcfile" ]; then
        for candidate in "$HOME/.profile" "$HOME/.bash_profile" "$HOME/.bash_login"; do
            if [ -f "$candidate" ]; then
                rcfile="$candidate"
                break
            fi
        done
    fi
    [ -n "$rcfile" ] || rcfile="$HOME/.bashrc"
    if [ -f "$rcfile" ] && grep -qsE '\$HOME/\.local/bin|~/\.local/bin|/\.local/bin' "$rcfile"; then
        echo "PATH already includes $bin_dir (in $rcfile)."
        return 0
    fi
    mkdir -p "$(dirname -- "$rcfile")"
    touch "$rcfile"
    printf '\n# Added by the Kobramusic installer\n' >>"$rcfile"
    if [ "$(basename -- "$rcfile")" = "config.fish" ]; then
        printf 'set -gx PATH "$HOME/.local/bin" $PATH\n' >>"$rcfile"
    else
        printf 'export PATH="$HOME/.local/bin:$PATH"\n' >>"$rcfile"
    fi
    echo "Added $bin_dir to PATH in $rcfile"
    echo "         (open a new terminal or run: source $rcfile)"
}

# -- Python ----------------------------------------------------------------
python_ok() { "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; }

pick_python() {
    for candidate in python3.13 python3.12 python3.11 python3; do
        if command -v "$candidate" >/dev/null 2>&1 && python_ok "$candidate"; then
            echo "$candidate"
            return 0
        fi
    done
    return 1
}

install_python() {
    if command -v apt-get >/dev/null 2>&1; then
        pkg python3 python3-venv python3-pip && return 0
    fi
    if command -v dnf >/dev/null 2>&1; then
        pkg python3 python3-pip && return 0
    fi
    if command -v pacman >/dev/null 2>&1; then
        pkg python python-pip && return 0
    fi
    if command -v zypper >/dev/null 2>&1; then
        pkg python3 python3-pip python3-venv && return 0
        pkg python3 python3-virtualenv && return 0
    fi
    if command -v apk >/dev/null 2>&1; then
        pkg python3 py3-pip py3-virtualenv && return 0
    fi
    if command -v brew >/dev/null 2>&1; then
        pkg python && return 0
    fi
    if command -v pkg >/dev/null 2>&1; then
        pkg python311 && return 0
        pkg python3 && return 0
    fi
    return 1
}

install_venv_support() {
    local base="$1"
    if command -v apt-get >/dev/null 2>&1; then
        pkg "${base}-venv" && return 0
        pkg python3-venv && return 0
    fi
    if command -v apk >/dev/null 2>&1; then
        pkg py3-virtualenv && return 0
    fi
    if command -v zypper >/dev/null 2>&1; then
        pkg python3-virtualenv && return 0
    fi
    return 1
}

PY="$(pick_python || true)"
if [ -z "$PY" ]; then
    say "Python 3.11+ was not found; installing it via your package manager..."
    install_python || true
    PY="$(pick_python || true)"
    if [ -z "$PY" ]; then
        cat >&2 <<'EOF'
error: could not find a suitable Python (3.11+).

  Install Python 3.11 or newer yourself, for example:
    - Ubuntu / Debian:  sudo add-apt-repository ppa:deadsnakes/ppa
                        sudo apt update && sudo apt install python3.12
    - Fedora:           sudo dnf install python3
    - Arch:             sudo pacman -S python
    - macOS:            brew install python
    - any distro:       https://github.com/pyenv/pyenv

  Then re-run:  bash install.sh
EOF
        exit 1
    fi
fi
say "Using $PY ($($PY -V))"

# Make sure `python -m venv` works (Debian/Ubuntu ships it in python3-venv).
if ! "$PY" -m venv --help >/dev/null 2>&1; then
    say "The venv module is missing; installing it..."
    install_venv_support "$PY" || true
fi
if ! "$PY" -m venv --help >/dev/null 2>&1; then
    if command -v virtualenv >/dev/null 2>&1; then
        warn "$PY -m venv is unavailable; falling back to the virtualenv tool."
        USE_VIRTUALENV=1
    else
        cat >&2 <<'EOF'
error: this Python cannot create virtual environments.

  On Debian/Ubuntu install the matching package, e.g.:
    sudo apt install python3.12-venv      (or python3-venv)

  Then re-run:  bash install.sh
EOF
        exit 1
    fi
fi

# -- System dependencies ----------------------------------------------------
have_libmpv() {
    # 1. ldconfig cache (most distros)
    if command -v ldconfig >/dev/null 2>&1 && ldconfig -p 2>/dev/null | grep -qi 'libmpv\.so'; then
        return 0
    fi
    # 2. Homebrew (macOS / Linux)
    if command -v brew >/dev/null 2>&1 && [ -d "$(brew --prefix mpv 2>/dev/null || true)" ]; then
        return 0
    fi
    # 3. Common library paths (covers systems without ldconfig on PATH)
    for pattern in \
        /usr/lib/*/libmpv.so.* \
        /usr/lib/libmpv.so.* \
        /usr/local/lib/libmpv.so.* \
        /opt/homebrew/lib/libmpv.dylib \
        /usr/local/opt/mpv/lib/libmpv.dylib; do
        [ -e "$pattern" ] && return 0
    done
    # 4. Ask the Python loader directly (mirrors what python-mpv does at runtime)
    if [ -n "${PY:-}" ] && "$PY" -c 'import ctypes.util, sys; sys.exit(0 if ctypes.util.find_library("mpv") else 1)' 2>/dev/null; then
        return 0
    fi
    return 1
}

if [ "$INSTALL_SYSTEM" = 1 ] && ! have_libmpv; then
    say "libmpv was not detected; installing it..."
    if command -v apt-get >/dev/null 2>&1; then
        pkg libmpv2 || pkg libmpv1 || true
    elif command -v dnf >/dev/null 2>&1; then
        pkg mpv-libs || true
    elif command -v pacman >/dev/null 2>&1; then
        pkg mpv || true
    elif command -v zypper >/dev/null 2>&1; then
        pkg libmpv2 || true
    elif command -v apk >/dev/null 2>&1; then
        pkg mpv-libs || true
    elif command -v pkg >/dev/null 2>&1; then
        pkg mpv || true
    elif command -v brew >/dev/null 2>&1; then
        pkg mpv || true
    else
        warn "no supported package manager found."
        echo "         Install libmpv manually (see docs/installation.md) and re-run." >&2
    fi
    if ! have_libmpv; then
        warn "libmpv still not detected after the install step."
        echo "         See docs/installation.md, or run with --skip-system." >&2
    fi
elif [ "$INSTALL_SYSTEM" = 1 ]; then
    echo "libmpv already present; skipping system packages."
fi

if [ "$WITH_FFMPEG" = 1 ]; then
    say "Installing ffmpeg..."
    pkg ffmpeg || true
fi

# -- Virtual environment ----------------------------------------------------
if [ ! -d .venv ]; then
    say "Creating a virtual environment..."
    if [ "$USE_VIRTUALENV" = 1 ]; then
        virtualenv -p "$PY" .venv
    else
        "$PY" -m venv .venv
    fi
fi
# shellcheck source=/dev/null
source .venv/bin/activate
if ! python -m pip --version >/dev/null 2>&1; then
    warn "pip is missing inside the virtual environment; bootstrapping it..."
    python -m ensurepip --upgrade || true
fi
python -m pip install --upgrade pip

# -- Install Kobramusic -----------------------------------------------------
say "Installing Kobramusic..."
EXTRAS=""
if [ "$WITH_SIXEL" = 1 ]; then
    EXTRAS="sixel"
fi
if [ "$INSTALL_DEV" = 1 ]; then
    EXTRAS="${EXTRAS}${EXTRAS:+,}dev"
fi
if [ -n "$EXTRAS" ]; then
    python -m pip install -e ".[$EXTRAS]"
else
    python -m pip install -e .
fi
# YouTube changes constantly and an outdated yt-dlp is the most common reason
# streams stop playing, so always pull the latest release on (re)install.
say "Updating yt-dlp..."
python -m pip install --upgrade "yt-dlp[default,deno]" || warn "Could not update yt-dlp"

# -- Launcher + desktop entry -----------------------------------------------
if [ "$INSTALL_SHORTCUTS" = 1 ]; then
    BIN_DIR="${XDG_BIN_HOME:-$HOME/.local/bin}"
    APP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
    mkdir -p "$BIN_DIR" "$APP_DIR"

    say "Adding the 'kobramusic' command to $BIN_DIR ..."
    cat >"$BIN_DIR/kobramusic" <<EOF
#!/usr/bin/env bash
exec "$REPO_DIR/.venv/bin/kobramusic" "\$@"
EOF
    chmod +x "$BIN_DIR/kobramusic"

    say "Adding a desktop entry so Kobramusic appears in your applications menu..."
    ICON_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps"
    mkdir -p "$ICON_DIR"
    cp "$REPO_DIR/assets/icons/kobramusic.svg" "$ICON_DIR/kobramusic.svg"
    if command -v gtk-update-icon-cache >/dev/null 2>&1; then
        gtk-update-icon-cache -f "${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor" >/dev/null 2>&1 || true
    fi
    cat >"$APP_DIR/kobramusic.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Kobramusic
GenericName=Music Player
Comment=A terminal based RAM-efficient music player
Exec=$BIN_DIR/kobramusic
Icon=kobramusic
Terminal=true
Categories=AudioVideo;Audio;Player;
Keywords=music;player;youtube;
EOF
    chmod +x "$APP_DIR/kobramusic.desktop"
    if command -v update-desktop-database >/dev/null 2>&1; then
        update-desktop-database "$APP_DIR" >/dev/null 2>&1 || true
    fi

    case ":$PATH:" in
        *":$BIN_DIR:"*) echo "$BIN_DIR is already on your PATH." ;;
        *) add_to_path "$BIN_DIR" ;;
    esac
fi

# -- Browser cookies (optional) ------------------------------------------------
# Ask which browser the user is logged into so the first run can pre-fill
# youtube.use_cookies_from_browser — without it, sign-in / age-restricted
# YouTube videos cannot be played.  The answer is dropped into a one-shot seed
# file that the app consumes and deletes on its first launch.
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/kobramusic"
SEED_FILE="$CONFIG_DIR/.browser-seed"
mkdir -p "$CONFIG_DIR"

ask_browser_cookies() {
    local choice=""
    echo
    echo "YouTube sometimes requires your browser's login cookies to play"
    echo "sign-in / age-restricted videos (e.g. \"This video requires sign-in\")."
    echo "Kobramusic can use cookies from the browser you are logged into:"
    echo
    echo "  1) Chrome        5) Chromium"
    echo "  2) Firefox       6) Opera"
    echo "  3) Edge          7) Brave"
    echo "  4) Safari        8) Skip (not needed for normal videos)"
    echo
    while :; do
        printf "Which browser do you use for YouTube? [1-8, default 8] "
        if [ "${CI:-}" = "1" ] || [ ! -t 0 ]; then
            echo "8 (non-interactive)"
            return 0
        fi
        IFS= read -r choice || break
        choice="${choice:-8}"
        case "$choice" in
            1) echo chrome  >"$SEED_FILE"; return 0 ;;
            2) echo firefox >"$SEED_FILE"; return 0 ;;
            3) echo edge    >"$SEED_FILE"; return 0 ;;
            4) echo safari  >"$SEED_FILE"; return 0 ;;
            5) echo chromium>"$SEED_FILE"; return 0 ;;
            6) echo opera   >"$SEED_FILE"; return 0 ;;
            7) echo brave   >"$SEED_FILE"; return 0 ;;
            8) echo "Skipping browser cookies setup."; return 0 ;;
            *) echo "Please enter a number 1-8." ;;
        esac
    done
}

# -- Browser cookies (optional) ------------------------------------------------
# Only prompted when run interactively; skipped automatically otherwise.
ask_browser_cookies

# -- Verify ------------------------------------------------------------------
echo
echo "Verifying installation..."
"$REPO_DIR/.venv/bin/kobramusic" --version
if python -c "import mpv; mpv.MPV()" >/dev/null 2>&1; then
    echo "libmpv loads correctly."
else
    warn "python-mpv could not load libmpv."
    echo "         Check the library is installed (see docs/installation.md)." >&2
fi

cat <<EOF

Kobramusic is installed.

  Launch from your applications menu:  Kobramusic
  or from a terminal:                  ${BIN_DIR:-~/.local/bin}/kobramusic

  Useful commands:
    kobramusic --debug             verbose logging
    kobramusic scan --headless     rebuild the library index
    pytest                         run the test suite

First run seeds ~/.config/kobramusic/config.toml and scans ~/Music if it exists.
See docs/installation.md and docs/configuration.md for details.
EOF
