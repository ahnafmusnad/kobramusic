"""Plugin system."""

from __future__ import annotations

from kobramusic.plugins.api import API_VERSION, Plugin, PluginContext, PluginInfo
from kobramusic.plugins.loader import PluginManager

__all__ = ["API_VERSION", "Plugin", "PluginContext", "PluginInfo", "PluginManager"]
