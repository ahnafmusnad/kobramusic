"""Built-in palettes and theme loading.

A theme is a flat set of colours.  It is exposed to Textual through
``App.get_css_variables()``, which means switching a theme is a single
``refresh_css()`` call — no widget has to know a theme changed.
"""

from __future__ import annotations

import tomllib
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from kobramusic.utils.logging import get_logger
from kobramusic.utils.text import slugify

_log = get_logger("themes")


@dataclass(slots=True, frozen=True)
class Theme:
    """A complete colour palette."""

    name: str = "Catppuccin Mocha"
    dark: bool = True
    background: str = "#1e1e2e"
    surface: str = "#181825"
    panel: str = "#313244"
    overlay: str = "#45475a"
    foreground: str = "#cdd6f4"
    muted: str = "#a6adc8"
    subtle: str = "#6c7086"
    primary: str = "#89b4fa"
    secondary: str = "#cba6f7"
    accent: str = "#f5c2e7"
    success: str = "#a6e3a1"
    warning: str = "#f9e2af"
    error: str = "#f38ba8"
    highlight: str = "#f5e0dc"
    border: str = "#585b70"
    progress: str = "#89b4fa"
    progress_bg: str = "#45475a"

    @property
    def slug(self) -> str:
        return slugify(self.name)

    def css_variables(self) -> dict[str, str]:
        """Variables consumed by ``styles.tcss``."""
        return {
            "tm-background": self.background,
            "tm-surface": self.surface,
            "tm-panel": self.panel,
            "tm-overlay": self.overlay,
            "tm-foreground": self.foreground,
            "tm-muted": self.muted,
            "tm-subtle": self.subtle,
            "tm-primary": self.primary,
            "tm-secondary": self.secondary,
            "tm-accent": self.accent,
            "tm-success": self.success,
            "tm-warning": self.warning,
            "tm-error": self.error,
            "tm-highlight": self.highlight,
            "tm-border": self.border,
            "tm-progress": self.progress,
            "tm-progress-bg": self.progress_bg,
        }

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> Theme:
        known = {f.name for f in fields(cls)}
        payload = {k: v for k, v in data.items() if k in known}
        return cls(**payload)  # type: ignore[arg-type]

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


BUILTIN_THEMES: dict[str, Theme] = {
    theme.slug: theme
    for theme in (
        Theme(),  # Catppuccin Mocha (default)
        Theme(
            name="Catppuccin Latte", dark=False,
            background="#eff1f5", surface="#e6e9ef", panel="#dce0e8", overlay="#ccd0da",
            foreground="#4c4f69", muted="#5c5f77", subtle="#8c8fa1",
            primary="#1e66f5", secondary="#8839ef", accent="#ea76cb",
            success="#40a02b", warning="#df8e1d", error="#d20f39",
            highlight="#dc8a78", border="#bcc0cc", progress="#1e66f5",
            progress_bg="#ccd0da",
        ),
        Theme(
            name="Nord",
            background="#2e3440", surface="#3b4252", panel="#434c5e", overlay="#4c566a",
            foreground="#eceff4", muted="#d8dee9", subtle="#7b88a1",
            primary="#88c0d0", secondary="#81a1c1", accent="#b48ead",
            success="#a3be8c", warning="#ebcb8b", error="#bf616a",
            highlight="#8fbcbb", border="#4c566a", progress="#88c0d0",
            progress_bg="#434c5e",
        ),
        Theme(
            name="Gruvbox Dark",
            background="#282828", surface="#1d2021", panel="#3c3836", overlay="#504945",
            foreground="#ebdbb2", muted="#d5c4a1", subtle="#928374",
            primary="#83a598", secondary="#d3869b", accent="#fabd2f",
            success="#b8bb26", warning="#fe8019", error="#fb4934",
            highlight="#8ec07c", border="#665c54", progress="#b8bb26",
            progress_bg="#504945",
        ),
        Theme(
            name="Dracula",
            background="#282a36", surface="#21222c", panel="#44475a", overlay="#6272a4",
            foreground="#f8f8f2", muted="#bfbfbf", subtle="#6272a4",
            primary="#bd93f9", secondary="#ff79c6", accent="#8be9fd",
            success="#50fa7b", warning="#f1fa8c", error="#ff5555",
            highlight="#ffb86c", border="#44475a", progress="#bd93f9",
            progress_bg="#44475a",
        ),
        Theme(
            name="Solarized Dark",
            background="#002b36", surface="#073642", panel="#0b3c49", overlay="#586e75",
            foreground="#eee8d5", muted="#93a1a1", subtle="#657b83",
            primary="#268bd2", secondary="#6c71c4", accent="#2aa198",
            success="#859900", warning="#b58900", error="#dc322f",
            highlight="#cb4b16", border="#586e75", progress="#268bd2",
            progress_bg="#073642",
        ),
        Theme(
            name="Solarized Light", dark=False,
            background="#fdf6e3", surface="#eee8d5", panel="#e4ddc8", overlay="#93a1a1",
            foreground="#073642", muted="#586e75", subtle="#93a1a1",
            primary="#268bd2", secondary="#6c71c4", accent="#2aa198",
            success="#859900", warning="#b58900", error="#dc322f",
            highlight="#cb4b16", border="#93a1a1", progress="#268bd2",
            progress_bg="#e4ddc8",
        ),
        Theme(
            name="Tokyo Night",
            background="#1a1b26", surface="#16161e", panel="#24283b", overlay="#414868",
            foreground="#c0caf5", muted="#a9b1d6", subtle="#565f89",
            primary="#7aa2f7", secondary="#bb9af7", accent="#7dcfff",
            success="#9ece6a", warning="#e0af68", error="#f7768e",
            highlight="#ff9e64", border="#414868", progress="#7aa2f7",
            progress_bg="#24283b",
        ),
        Theme(
            name="Mono Dark",
            background="#000000", surface="#0a0a0a", panel="#141414", overlay="#1f1f1f",
            foreground="#e0e0e0", muted="#a0a0a0", subtle="#606060",
            primary="#ffffff", secondary="#c0c0c0", accent="#ffffff",
            success="#c0c0c0", warning="#d0d0d0", error="#ffffff",
            highlight="#ffffff", border="#303030", progress="#ffffff",
            progress_bg="#1f1f1f",
        ),
        Theme(
            name="Light", dark=False,
            background="#ffffff", surface="#f5f5f5", panel="#ebebeb", overlay="#dcdcdc",
            foreground="#1f2328", muted="#57606a", subtle="#8c959f",
            primary="#0969da", secondary="#8250df", accent="#bf3989",
            success="#1a7f37", warning="#9a6700", error="#cf222e",
            highlight="#0969da", border="#d0d7de", progress="#0969da",
            progress_bg="#dcdcdc",
        ),
    )
}


class ThemeManager:
    """Resolves theme names to palettes, including user-supplied TOML themes."""

    def __init__(self, themes_dir: Path) -> None:
        self._dir = themes_dir
        self._custom: dict[str, Theme] = {}
        self._current: Theme = BUILTIN_THEMES["catppuccin-mocha"]
        self.reload()

    def reload(self) -> int:
        """Load ``*.toml`` themes from the user's themes directory."""
        self._custom.clear()
        if not self._dir.is_dir():
            return 0
        for path in sorted(self._dir.glob("*.toml")):
            try:
                with path.open("rb") as handle:
                    data = tomllib.load(handle)
            except (OSError, tomllib.TOMLDecodeError) as exc:
                _log.warning("Skipping theme %s: %s", path.name, exc)
                continue
            payload = data.get("theme", data)
            payload.setdefault("name", path.stem.replace("-", " ").title())
            theme = Theme.from_dict(payload)
            self._custom[theme.slug] = theme
        if self._custom:
            _log.info("Loaded %d custom themes", len(self._custom))
        return len(self._custom)

    @property
    def current(self) -> Theme:
        return self._current

    def available(self) -> list[Theme]:
        merged = {**BUILTIN_THEMES, **self._custom}
        return sorted(merged.values(), key=lambda t: t.name.lower())

    def get(self, name: str) -> Theme | None:
        key = slugify(name)
        return self._custom.get(key) or BUILTIN_THEMES.get(key)

    def apply(self, name: str) -> Theme:
        """Select ``name``, falling back to the default when unknown."""
        theme = self.get(name)
        if theme is None:
            _log.warning("Unknown theme %r; keeping %s", name, self._current.name)
            return self._current
        self._current = theme
        return theme

    def next_theme(self) -> Theme:
        themes = self.available()
        try:
            index = themes.index(self._current)
        except ValueError:
            index = -1
        self._current = themes[(index + 1) % len(themes)]
        return self._current

    def export(self, theme: Theme) -> Path:
        """Write a theme to the user themes directory as an editable template."""
        import tomli_w

        self._dir.mkdir(parents=True, exist_ok=True)
        target = self._dir / f"{theme.slug}.toml"
        target.write_text(tomli_w.dumps({"theme": theme.to_dict()}), encoding="utf-8")
        return target
