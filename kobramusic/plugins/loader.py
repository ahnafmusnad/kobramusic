"""Plugin discovery, loading and dispatch."""

from __future__ import annotations

import importlib.util
import inspect
import sys
from pathlib import Path
from typing import Any

from kobramusic.errors import PluginAPIVersionError, PluginLoadError
from kobramusic.events.types import PluginLoaded, TrackChanged
from kobramusic.plugins.api import API_VERSION, Plugin, PluginContext
from kobramusic.utils.logging import get_logger

_log = get_logger("plugins.loader")


class PluginManager:
    """Loads plugins from disk and forwards events to them."""

    def __init__(self, context: PluginContext, plugins_dir: Path) -> None:
        self._context = context
        self._dir = plugins_dir
        self._plugins: list[Plugin] = []
        self._errors: list[str] = []

    @property
    def plugins(self) -> list[Plugin]:
        return list(self._plugins)

    @property
    def errors(self) -> list[str]:
        return list(self._errors)

    @property
    def commands(self) -> dict[str, Any]:
        return self._context.commands

    # ------------------------------------------------------------- loading --
    async def load_all(self, *, disabled: list[str] | None = None) -> int:
        """Import every ``*.py`` and package in the plugins directory."""
        blocked = {name.lower() for name in (disabled or [])}
        if not self._dir.is_dir():
            return 0

        candidates: list[Path] = [
            path
            for path in sorted(self._dir.iterdir())
            if (path.suffix == ".py" and not path.name.startswith("_"))
            or (path.is_dir() and (path / "__init__.py").exists())
        ]

        for path in candidates:
            module_name = path.stem
            if module_name.lower() in blocked:
                _log.info("Plugin %s is disabled by configuration", module_name)
                continue
            try:
                await self._load_one(path, module_name)
            except PluginLoadError as exc:
                self._errors.append(f"{module_name}: {exc.message}")
                _log.warning("Plugin %s failed to load: %s", module_name, exc.message)
            except Exception as exc:  # pragma: no cover
                self._errors.append(f"{module_name}: {exc}")
                _log.exception("Plugin %s crashed while loading", module_name)

        return len(self._plugins)

    async def _load_one(self, path: Path, module_name: str) -> None:
        target = path / "__init__.py" if path.is_dir() else path
        spec = importlib.util.spec_from_file_location(f"kobramusic_plugin_{module_name}", target)
        if spec is None or spec.loader is None:
            raise PluginLoadError(f"Could not create an import spec for {path.name}")

        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        try:
            spec.loader.exec_module(module)
        except Exception as exc:
            sys.modules.pop(spec.name, None)
            raise PluginLoadError(f"Import failed: {exc}", cause=exc) from exc

        instances: list[Plugin] = []

        for _name, obj in inspect.getmembers(module, inspect.isclass):
            if not issubclass(obj, Plugin) or obj is Plugin:
                continue
            if obj.__module__ != module.__name__:
                continue
            declared = getattr(obj.info, "api_version", API_VERSION)
            if declared.split(".")[0] != API_VERSION.split(".")[0]:
                raise PluginAPIVersionError(
                    f"{obj.info.name} targets API {declared}, this build provides {API_VERSION}"
                )
            instances.append(obj(self._context))

        setup = getattr(module, "setup", None)
        if not instances and callable(setup):
            result = setup(self._context)
            if inspect.isawaitable(result):
                await result

        for plugin in instances:
            await plugin.on_load()
            self._plugins.append(plugin)
            self._context.event_bus.publish(
                PluginLoaded(name=plugin.info.name, version=plugin.info.version)
            )
            _log.info("Loaded plugin %s v%s", plugin.info.name, plugin.info.version)

    # ------------------------------------------------------------ dispatch --
    async def dispatch_track_changed(self, event: TrackChanged) -> None:
        for plugin in self._plugins:
            try:
                await plugin.on_track_changed(event.track)
            except Exception:  # pragma: no cover
                _log.exception("Plugin %s failed on_track_changed", plugin.info.name)

    async def collect_search_results(self, query: str) -> list[Any]:
        results: list[Any] = []
        for plugin in self._plugins:
            try:
                results.extend(await plugin.on_search(query))
            except Exception:  # pragma: no cover
                _log.exception("Plugin %s failed on_search", plugin.info.name)
        return results

    async def collect_lyrics(self, track: Any) -> Any | None:
        for plugin in self._plugins:
            try:
                lyrics = await plugin.on_lyrics_request(track)
            except Exception:  # pragma: no cover
                _log.exception("Plugin %s failed on_lyrics_request", plugin.info.name)
                continue
            if lyrics is not None:
                return lyrics
        return None

    async def unload_all(self) -> None:
        for plugin in reversed(self._plugins):
            try:
                await plugin.on_unload()
            except Exception:  # pragma: no cover
                _log.exception("Plugin %s failed on_unload", plugin.info.name)
        self._plugins.clear()
