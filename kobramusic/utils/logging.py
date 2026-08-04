"""Structured logging setup.

Kobramusic writes a rotating plain-text log for humans and, when ``--debug`` is
active, a machine-readable JSON Lines stream alongside it.  Console output is
routed through Rich, but it is *disabled by default* in TUI mode because stray
writes to stdout corrupt the Textual canvas — the log file is the source of
truth while the UI is running.
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import sys
import traceback
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from types import TracebackType
from typing import Any, Final

from rich.console import Console
from rich.logging import RichHandler

from kobramusic.constants import APP_NAME

LOG_FORMAT: Final[str] = "%(asctime)s %(levelname)-8s %(name)-28s %(message)s"
DATE_FORMAT: Final[str] = "%Y-%m-%d %H:%M:%S"
MAX_LOG_BYTES: Final[int] = 4 * 1024 * 1024
LOG_BACKUP_COUNT: Final[int] = 3

_configured: bool = False


class JsonFormatter(logging.Formatter):
    """Render records as single-line JSON objects.

    Extra fields attached with ``logger.info("msg", extra={"track_id": 7})``
    are merged into the payload, which makes the debug log greppable with
    ``jq`` without any parsing heuristics.
    """

    _RESERVED = frozenset(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {
        "message",
        "asctime",
        "taskName",
    }

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "module": record.module,
            "line": record.lineno,
        }
        if record.exc_info:
            payload["exception"] = "".join(traceback.format_exception(*record.exc_info)).strip()
        for key, value in record.__dict__.items():
            if key in self._RESERVED or key.startswith("_"):
                continue
            try:
                json.dumps(value)
            except (TypeError, ValueError):
                value = repr(value)
            payload[key] = value
        return json.dumps(payload, ensure_ascii=False)


class ContextFilter(logging.Filter):
    """Inject static key/value pairs into every record (session id, version…)."""

    def __init__(self, context: Mapping[str, Any]) -> None:
        super().__init__()
        self._context = dict(context)

    def filter(self, record: logging.LogRecord) -> bool:
        for key, value in self._context.items():
            if not hasattr(record, key):
                setattr(record, key, value)
        return True


def configure_logging(
    log_file: Path,
    *,
    level: int | str = logging.INFO,
    debug: bool = False,
    console: bool = False,
    context: Mapping[str, Any] | None = None,
) -> logging.Logger:
    """Configure the root logger and return the application logger.

    Parameters
    ----------
    log_file:
        Destination for the rotating human-readable log.
    level:
        Threshold for the file handler; ``debug`` forces ``DEBUG``.
    debug:
        Enables the JSON Lines sidecar log and verbose third-party output.
    console:
        Emit Rich-formatted logs on stderr.  Must stay ``False`` while the
        Textual UI owns the terminal.
    context:
        Static fields merged into every record.
    """
    global _configured

    resolved_level = logging.DEBUG if debug else _coerce_level(level)
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)

    # Remove handlers from a previous configuration (tests, --reload).
    for handler in list(root.handlers):
        root.removeHandler(handler)
        handler.close()

    log_file.parent.mkdir(parents=True, exist_ok=True)

    file_handler = logging.handlers.RotatingFileHandler(
        log_file,
        maxBytes=MAX_LOG_BYTES,
        backupCount=LOG_BACKUP_COUNT,
        encoding="utf-8",
        delay=True,
    )
    file_handler.setLevel(resolved_level)
    file_handler.setFormatter(logging.Formatter(LOG_FORMAT, datefmt=DATE_FORMAT))
    root.addHandler(file_handler)

    if debug:
        json_handler = logging.handlers.RotatingFileHandler(
            log_file.with_suffix(".jsonl"),
            maxBytes=MAX_LOG_BYTES,
            backupCount=1,
            encoding="utf-8",
            delay=True,
        )
        json_handler.setLevel(logging.DEBUG)
        json_handler.setFormatter(JsonFormatter())
        root.addHandler(json_handler)

    if console:
        rich_handler = RichHandler(
            console=Console(stderr=True),
            rich_tracebacks=True,
            markup=False,
            show_path=debug,
            omit_repeated_times=False,
        )
        rich_handler.setLevel(resolved_level)
        rich_handler.setFormatter(logging.Formatter("%(message)s", datefmt="%H:%M:%S"))
        root.addHandler(rich_handler)

    if context:
        context_filter = ContextFilter(context)
        for handler in root.handlers:
            handler.addFilter(context_filter)

    # Third-party libraries are chatty; keep them out of the way unless asked.
    noisy = ("httpx", "httpcore", "urllib3", "PIL", "markdown_it", "asyncio", "mpv")
    for name in noisy:
        logging.getLogger(name).setLevel(logging.DEBUG if debug else logging.WARNING)

    _configured = True
    logger = logging.getLogger(APP_NAME)
    logger.debug("Logging configured", extra={"log_file": str(log_file), "debug": debug})
    return logger


def _coerce_level(level: int | str) -> int:
    if isinstance(level, int):
        return level
    resolved = logging.getLevelName(level.upper())
    return resolved if isinstance(resolved, int) else logging.INFO


def get_logger(name: str) -> logging.Logger:
    """Return a namespaced child logger (``kobramusic.player.engine``…)."""
    if name.startswith(APP_NAME):
        return logging.getLogger(name)
    return logging.getLogger(f"{APP_NAME}.{name}")


def install_crash_handler(crash_log: Path) -> None:
    """Persist uncaught exceptions to ``crash_log`` before the process dies."""

    previous_hook = sys.excepthook

    def _hook(
        exc_type: type[BaseException],
        exc_value: BaseException,
        exc_tb: TracebackType | None,
    ) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            previous_hook(exc_type, exc_value, exc_tb)
            return
        try:
            crash_log.parent.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now(tz=timezone.utc).isoformat()
            with crash_log.open("a", encoding="utf-8") as handle:
                handle.write(f"\n{'=' * 78}\nCRASH {stamp}\n{'=' * 78}\n")
                traceback.print_exception(exc_type, exc_value, exc_tb, file=handle)
        except Exception:  # pragma: no cover - never mask the original crash
            pass
        logging.getLogger(APP_NAME).critical(
            "Unhandled exception", exc_info=(exc_type, exc_value, exc_tb)
        )
        previous_hook(exc_type, exc_value, exc_tb)

    sys.excepthook = _hook


def is_configured() -> bool:
    return _configured
