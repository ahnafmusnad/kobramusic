"""Process entry point (``kobramusic`` console script)."""

from __future__ import annotations

import asyncio
import sys

import kobramusic.playlist.service_extra  # noqa: F401 - installs a helper method
from kobramusic import __version__
from kobramusic.app import KobramusicApplication
from kobramusic.cli import parse_args, run_config_command
from kobramusic.errors import KobramusicError
from kobramusic.utils.logging import configure_logging, install_crash_handler


def main(argv: list[str] | None = None) -> int:
    """Parse arguments, configure logging and run the application."""
    args, options = parse_args(argv)
    paths = options.resolve_paths()
    paths.ensure()

    configure_logging(
        paths.log_file,
        level="DEBUG" if options.debug else "INFO",
        debug=options.debug,
        console=options.headless,
        context={"version": __version__},
    )
    install_crash_handler(paths.crash_log_file)

    if args.command == "config":
        return run_config_command(args.action, options)

    application = KobramusicApplication(options)

    try:
        if options.headless:
            return asyncio.run(application.run_headless())
        return asyncio.run(application.run_tui())
    except KeyboardInterrupt:
        return 130
    except KobramusicError as exc:
        print(f"error: {exc.message}", file=sys.stderr)
        if exc.hint:
            print(f"hint:  {exc.hint}", file=sys.stderr)
        return 1
    except Exception as exc:  # pragma: no cover - last line of defence
        print(f"fatal: {exc}", file=sys.stderr)
        print(f"a crash report was written to {paths.crash_log_file}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
