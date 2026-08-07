"""Modal screens: help, command palette and dialogs."""

from __future__ import annotations

from kobramusic.ui.screens.dialogs import (
    ChoiceScreen,
    ConfirmScreen,
    MetadataScreen,
    PromptScreen,
)
from kobramusic.ui.screens.help import HelpScreen
from kobramusic.ui.screens.palette import Command, PaletteScreen
from kobramusic.ui.screens.splash import SplashScreen

__all__ = [
    "ChoiceScreen",
    "Command",
    "ConfirmScreen",
    "HelpScreen",
    "MetadataScreen",
    "PaletteScreen",
    "PromptScreen",
    "SplashScreen",
]
