"""Small, dependency-light helpers shared by every layer.

Nothing in this package may import from ``kobramusic.ui``, ``kobramusic.player`` or
any other service layer — utilities sit at the very bottom of the dependency
graph.
"""

from __future__ import annotations

from kobramusic.utils.async_utils import (
    Debouncer,
    TaskRegistry,
    gather_limited,
    run_blocking,
    with_retry,
    with_timeout,
)
from kobramusic.utils.fuzzy import FuzzyMatch, fuzzy_filter, fuzzy_score
from kobramusic.utils.paths import AppPaths, default_paths
from kobramusic.utils.text import (
    ellipsize,
    format_bytes,
    format_count,
    format_duration,
    format_relative_time,
    format_speed,
    natural_key,
    sanitize_filename,
    slugify,
)

__all__ = [
    "AppPaths",
    "Debouncer",
    "FuzzyMatch",
    "TaskRegistry",
    "default_paths",
    "ellipsize",
    "format_bytes",
    "format_count",
    "format_duration",
    "format_relative_time",
    "format_speed",
    "fuzzy_filter",
    "fuzzy_score",
    "gather_limited",
    "natural_key",
    "run_blocking",
    "sanitize_filename",
    "slugify",
    "with_retry",
    "with_timeout",
]
