"""Loading, saving and live-updating configuration.

The manager owns exactly one :class:`Config` instance.  Mutating it goes
through :meth:`ConfigManager.update`, which publishes a
:class:`~kobramusic.events.types.ConfigChanged` event so interested services can
react (the player adjusts its volume, the UI swaps its theme) without any of
them knowing about each other.
"""

from __future__ import annotations

import contextlib
import shutil
import tomllib
from pathlib import Path
from typing import Any

import tomli_w

from kobramusic.config.keymap import KeyMap
from kobramusic.config.schema import Config
from kobramusic.errors import ConfigParseError
from kobramusic.events.bus import EventBus
from kobramusic.events.types import ConfigChanged
from kobramusic.utils.async_utils import run_blocking
from kobramusic.utils.logging import get_logger
from kobramusic.utils.paths import AppPaths, default_paths

_log = get_logger("config.manager")

CONFIG_HEADER = """\
# Kobramusic configuration
#
# Edit with your favourite editor, or press ',' inside the application.
# Unknown keys are preserved on load but dropped when Kobramusic rewrites this
# file, so keep custom notes in comments.
#
# Documentation: docs/configuration.md
"""


class ConfigManager:
    """Reads, writes and mutates the application configuration."""

    def __init__(
        self,
        paths: AppPaths | None = None,
        *,
        event_bus: EventBus | None = None,
    ) -> None:
        self.paths = paths or default_paths()
        self._bus = event_bus
        self._config = Config()
        self._keymap = KeyMap()
        self._warnings: list[str] = []
        self._loaded = False
        self._first_run = False

    # ------------------------------------------------------------ accessors --
    @property
    def config(self) -> Config:
        return self._config

    @property
    def keymap(self) -> KeyMap:
        return self._keymap

    @property
    def warnings(self) -> tuple[str, ...]:
        return tuple(self._warnings)

    @property
    def first_run(self) -> bool:
        """True when no configuration file existed at load time (fresh install)."""
        return self._first_run

    def attach_bus(self, bus: EventBus) -> None:
        self._bus = bus

    # --------------------------------------------------------------- loading --
    def load(self, *, create_if_missing: bool = True) -> Config:
        """Load configuration and keymap from disk.

        A malformed file is moved aside (``config.toml.broken``) and defaults
        are used, because losing an evening of tweaks is better than an app
        that will not start — and the original is still recoverable.
        """
        self.paths.ensure()
        self._warnings.clear()
        self._first_run = not self.paths.config_file.exists()

        data = self._read_toml(self.paths.config_file, create_if_missing=create_if_missing)
        self._config = Config.from_dict(data)
        self._warnings.extend(self._config.validate())

        keymap_data = self._read_toml(self.paths.keymap_file, create_if_missing=True)
        self._keymap = KeyMap.from_dict(keymap_data.get("keybindings", keymap_data))
        self._warnings.extend(self._keymap.conflicts)

        self._loaded = True
        for warning in self._warnings:
            _log.warning("Config: %s", warning)
        _log.info("Configuration loaded from %s", self.paths.config_file)
        return self._config

    async def load_async(self, *, create_if_missing: bool = True) -> Config:
        return await run_blocking(self.load, create_if_missing=create_if_missing)

    def _read_toml(self, path: Path, *, create_if_missing: bool) -> dict[str, Any]:
        if not path.exists():
            if create_if_missing:
                return self._write_defaults(path) or {}
            return {}
        try:
            with path.open("rb") as handle:
                return tomllib.load(handle)
        except tomllib.TOMLDecodeError as exc:
            broken = path.with_suffix(path.suffix + ".broken")
            try:
                shutil.move(str(path), str(broken))
                self._warnings.append(
                    f"{path.name} was invalid TOML and has been moved to {broken.name}"
                )
            except OSError:
                self._warnings.append(f"{path.name} is invalid TOML and could not be moved aside")
            _log.error("Failed to parse %s: %s", path, exc)
            if create_if_missing:
                return self._write_defaults(path) or {}
            return {}
        except OSError as exc:
            raise ConfigParseError(
                f"Could not read {path}", hint="Check file permissions.", cause=exc
            ) from exc

    def _write_defaults(self, path: Path) -> dict[str, Any]:
        try:
            if path == self.paths.keymap_file:
                payload: dict[str, Any] = {"keybindings": KeyMap().to_dict()}
                header = "# Kobramusic keybindings\n# See docs/keybindings.md\n"
            else:
                payload = Config().to_dict()
                self._apply_browser_seed(payload)
                header = CONFIG_HEADER
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(header + "\n" + tomli_w.dumps(payload), encoding="utf-8")
            _log.info("Created default %s", path.name)
            return payload
        except OSError as exc:
            _log.error("Could not create %s: %s", path, exc)
            return {}

    def _apply_browser_seed(self, payload: dict[str, Any]) -> None:
        """Pre-fill ``youtube.use_cookies_from_browser`` from the one-shot seed
        file written by install.sh, then delete that seed file."""
        seed = self.paths.browser_seed_file
        if not seed.exists():
            return
        try:
            browser = seed.read_text(encoding="utf-8").strip()
        except OSError as exc:
            _log.warning("Could not read browser seed: %s", exc)
            return
        if browser:
            youtube = payload.setdefault("youtube", {})
            if not youtube.get("use_cookies_from_browser"):
                youtube["use_cookies_from_browser"] = browser
                _log.info("Pre-filled youtube.use_cookies_from_browser=%r", browser)
        with contextlib.suppress(OSError):
            seed.unlink()

    # ---------------------------------------------------------------- saving --
    def save(self) -> None:
        """Persist the configuration atomically."""
        self.paths.ensure()
        self._atomic_write(self.paths.config_file, CONFIG_HEADER + "\n", self._config.to_dict())
        _log.debug("Configuration saved")

    def save_keymap(self) -> None:
        self._atomic_write(
            self.paths.keymap_file,
            "# Kobramusic keybindings\n\n",
            {"keybindings": self._keymap.to_dict()},
        )

    async def save_async(self) -> None:
        await run_blocking(self.save)

    def _atomic_write(self, path: Path, header: str, payload: dict[str, Any]) -> None:
        temporary = path.with_suffix(path.suffix + ".tmp")
        try:
            temporary.write_text(header + tomli_w.dumps(payload), encoding="utf-8")
            temporary.replace(path)
        except OSError as exc:
            _log.error("Failed to write %s: %s", path, exc)
            temporary.unlink(missing_ok=True)

    # -------------------------------------------------------------- mutation --
    def update(self, dotted_key: str, value: Any, *, persist: bool = True) -> bool:
        """Set ``section.key`` and notify subscribers.

        Returns ``False`` when the key is unknown, which lets the settings
        screen surface a typo instead of silently doing nothing.
        """
        if not self._config.set(dotted_key, value):
            _log.warning("Unknown configuration key: %s", dotted_key)
            return False

        section, _, key = dotted_key.partition(".")
        actual = self._config.get(dotted_key)
        _log.debug("Config %s = %r", dotted_key, actual)

        if persist:
            self.save()
        if self._bus is not None:
            self._bus.publish(ConfigChanged(section=section, key=key, value=actual))
        return True

    def update_many(self, values: dict[str, Any], *, persist: bool = True) -> list[str]:
        """Apply several updates, saving once.  Returns the rejected keys."""
        rejected: list[str] = []
        for dotted_key, value in values.items():
            if not self.update(dotted_key, value, persist=False):
                rejected.append(dotted_key)
        if persist:
            self.save()
        return rejected

    def reset_section(self, section: str) -> bool:
        """Restore one section to its defaults."""
        defaults = Config()
        if not hasattr(defaults, section):
            return False
        setattr(self._config, section, getattr(defaults, section))
        self.save()
        if self._bus is not None:
            self._bus.publish(ConfigChanged(section=section))
        return True

    def reset_all(self) -> None:
        self._config = Config()
        self._keymap = KeyMap()
        self.save()
        self.save_keymap()
        if self._bus is not None:
            self._bus.publish(ConfigChanged(section="*"))

    def reload(self) -> Config:
        """Re-read from disk (bound to ``ctrl+shift+r``)."""
        self.load(create_if_missing=True)
        if self._bus is not None:
            self._bus.publish(ConfigChanged(section="*"))
        return self._config

    def __repr__(self) -> str:  # pragma: no cover
        return f"<ConfigManager loaded={self._loaded} file={self.paths.config_file}>"
