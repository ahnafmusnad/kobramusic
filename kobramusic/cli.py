"""Command-line interface."""

from __future__ import annotations

import argparse
from pathlib import Path

from kobramusic import __version__
from kobramusic.app import LaunchOptions
from kobramusic.constants import APP_DISPLAY_NAME, APP_TAGLINE

EPILOG = """\
examples:
  kobramusic                                  launch the full interface
  kobramusic play ~/Music/album               queue a folder and start playing
  kobramusic play "https://youtu.be/dQw4w9"   stream a YouTube video
  kobramusic search "Imagine Dragons"         print search results and exit
  kobramusic playlist "Road trip"             play a saved playlist
  kobramusic download <url> --headless        download without opening the UI
  kobramusic scan --headless                  rebuild the library index

documentation: https://github.com/ahnafmusnad/kobramusic/tree/main/docs
report issues: https://github.com/ahnafmusnad/kobramusic/issues
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="kobramusic",
        description=f"{APP_DISPLAY_NAME} — {APP_TAGLINE}",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"kobramusic {__version__}")
    parser.add_argument("--debug", action="store_true", help="verbose logging plus a JSONL log")
    parser.add_argument(
        "--headless", action="store_true", help="run without the terminal interface"
    )
    parser.add_argument(
        "--backend",
        choices=("mpv", "null"),
        help="force an audio backend ('null' is silent, useful for testing)",
    )
    parser.add_argument(
        "--config-dir", type=Path, help="use an alternative configuration directory"
    )
    parser.add_argument(
        "--portable",
        type=Path,
        metavar="DIR",
        help="keep config, data and cache inside DIR (portable install)",
    )
    parser.add_argument(
        "--no-autoplay", action="store_true", help="queue the targets but do not start playback"
    )

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--debug", action="store_true", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    common.add_argument("--headless", action="store_true", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    common.add_argument("--backend", choices=("mpv", "null"), default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    common.add_argument("--config-dir", type=Path, default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    common.add_argument("--portable", type=Path, metavar="DIR", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    common.add_argument("--no-autoplay", action="store_true", default=argparse.SUPPRESS, help=argparse.SUPPRESS)

    sub = parser.add_subparsers(dest="command")

    play = sub.add_parser("play", parents=[common], help="play files, folders, playlists or URLs")
    play.add_argument("targets", nargs="+", help="paths, URLs or a library search phrase")

    search = sub.add_parser("search", parents=[common], help="search everything and print the results")
    search.add_argument("query", nargs="+", help="search terms")

    playlist = sub.add_parser("playlist", parents=[common], help="play a saved playlist by name")
    playlist.add_argument("name", nargs="+", help="playlist name")

    download = sub.add_parser("download", parents=[common], help="download audio from a URL")
    download.add_argument("url", help="the media URL")

    sub.add_parser("scan", parents=[common], help="scan the configured library folders")

    config = sub.add_parser("config", parents=[common], help="inspect configuration")
    config.add_argument(
        "action", nargs="?", default="path", choices=("path", "show", "reset")
    )

    return parser


def parse_args(argv: list[str] | None = None) -> tuple[argparse.Namespace, LaunchOptions]:
    parser = build_parser()
    args = parser.parse_args(argv)

    options = LaunchOptions(
        debug=args.debug,
        headless=args.headless,
        backend=args.backend,
        portable_root=args.portable,
        config_dir=args.config_dir,
        autoplay=not args.no_autoplay,
    )

    match args.command:
        case "play":
            options.targets = list(args.targets)
        case "search":
            options.query = " ".join(args.query)
            options.headless = True
        case "playlist":
            options.playlist = " ".join(args.name)
        case "download":
            options.download = args.url
            options.headless = True
        case "scan":
            options.scan = True
            options.headless = True

    return args, options


def run_config_command(action: str, options: LaunchOptions) -> int:
    """Handle ``kobramusic config …`` without spinning up the whole stack."""
    from kobramusic.config.manager import ConfigManager

    paths = options.resolve_paths()
    manager = ConfigManager(paths)

    if action == "path":
        print(paths.config_file)
        print(paths.keymap_file)
        return 0

    if action == "show":
        import tomli_w

        manager.load()
        print(tomli_w.dumps(manager.config.to_dict()))
        return 0

    if action == "reset":
        manager.load()
        manager.reset_all()
        print(f"Configuration reset: {paths.config_file}")
        return 0

    return 1
