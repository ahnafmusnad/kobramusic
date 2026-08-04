"""Configuration schema and manager tests."""

from __future__ import annotations

from kobramusic.config.keymap import Action, KeyMap
from kobramusic.config.manager import ConfigManager
from kobramusic.config.schema import Config, config_as_flat_dict
from kobramusic.models.enums import RepeatMode


class TestSchema:
    def test_defaults(self):
        config = Config()
        assert config.playback.volume == 70
        assert config.playback.repeat is RepeatMode.OFF
        assert config.ui.theme == "catppuccin-mocha"

    def test_clamping(self):
        config = Config.from_dict({"playback": {"volume": "150", "speed": 99}})
        assert config.playback.volume == 100
        assert config.playback.speed == 4.0

    def test_unknown_keys_ignored(self):
        config = Config.from_dict({"playback": {"volume": 30, "nonsense": True}})
        assert config.playback.volume == 30

    def test_enum_fallback(self):
        config = Config.from_dict({"playback": {"repeat": "sideways"}})
        assert config.playback.repeat is RepeatMode.OFF

    def test_get_and_set(self):
        config = Config()
        assert config.get("ui.theme") == "catppuccin-mocha"
        assert config.set("ui.theme", "nord") is True
        assert config.ui.theme == "nord"
        assert config.set("ui.does_not_exist", 1) is False

    def test_set_coerces_types(self):
        config = Config()
        config.set("playback.volume", "42")
        assert config.playback.volume == 42
        config.set("playback.gapless", "false")
        assert config.playback.gapless is False

    def test_roundtrip_dict(self):
        original = Config()
        original.ui.theme = "nord"
        original.playback.volume = 33
        restored = Config.from_dict(original.to_dict())
        assert restored.ui.theme == "nord"
        assert restored.playback.volume == 33

    def test_flat_dict(self):
        flat = config_as_flat_dict(Config())
        assert "ui.theme" in flat
        assert "playback.volume" in flat

    def test_radio_defaults(self):
        config = Config()
        assert config.playback.auto_radio is True
        assert config.playback.radio_batch_size == 20
        assert config.playback.radio_min_queue == 1

    def test_radio_clamping(self):
        config = Config.from_dict(
            {"playback": {"radio_batch_size": 999, "radio_min_queue": -5}}
        )
        assert config.playback.radio_batch_size == 100
        assert config.playback.radio_min_queue == 1


class TestKeymap:
    def test_defaults_present(self):
        keymap = KeyMap()
        assert "space" in keymap.keys_for(Action.PLAY_PAUSE)
        assert keymap.action_for("q") is Action.QUIT

    def test_rebind(self):
        keymap = KeyMap()
        keymap.rebind(Action.QUIT, ("ctrl+x",))
        assert keymap.action_for("ctrl+x") is Action.QUIT

    def test_roundtrip(self):
        keymap = KeyMap()
        keymap.rebind(Action.HELP, ("f1",))
        restored = KeyMap.from_dict(keymap.to_dict())
        assert restored.keys_for(Action.HELP) == ("f1",)

    def test_categories(self):
        grouped = KeyMap().by_category()
        assert "Playback" in grouped


class TestManager:
    def test_creates_defaults(self, paths):
        manager = ConfigManager(paths)
        manager.load()
        assert paths.config_file.exists()
        assert paths.keymap_file.exists()

    def test_persists_updates(self, paths):
        manager = ConfigManager(paths)
        manager.load()
        assert manager.update("ui.theme", "nord") is True

        reloaded = ConfigManager(paths)
        assert reloaded.load().ui.theme == "nord"

    def test_rejects_unknown_key(self, paths):
        manager = ConfigManager(paths)
        manager.load()
        assert manager.update("ui.nope", 1) is False

    def test_recovers_from_broken_toml(self, paths):
        paths.config_file.write_text("this is [not valid", encoding="utf-8")
        manager = ConfigManager(paths)
        config = manager.load()
        assert config.playback.volume == 70
        assert any("invalid TOML" in w for w in manager.warnings)

    def test_reset_section(self, paths):
        manager = ConfigManager(paths)
        manager.load()
        manager.update("playback.volume", 10)
        manager.reset_section("playback")
        assert manager.config.playback.volume == 70

    def test_first_run_flag(self, paths):
        manager = ConfigManager(paths)
        manager.load()
        assert manager.first_run is True

        reloaded = ConfigManager(paths)
        reloaded.load()
        assert reloaded.first_run is False
