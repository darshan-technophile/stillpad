"""Tests for Stillpad configuration parsing and validation."""

from __future__ import annotations

import os
import tempfile
import unittest
import warnings
from pathlib import Path
from unittest.mock import patch

from stillpad.config import (
    parse_toml_text,
    ACTION_DEFAULTS,
    DEFAULTS,
    Action,
    Config,
    ConfigError,
    config_from_dict,
    default_config_path,
    load_config,
    parse_action,
    render_default_toml,
)


class ActionParsingTests(unittest.TestCase):
    def test_valid_actions(self):
        self.assertEqual(parse_action("none"), Action("none"))
        self.assertEqual(parse_action("super"), Action("key", keys=("super",)))
        self.assertEqual(parse_action("super+d"), Action("key", keys=("super", "d")))
        self.assertEqual(parse_action("control+d"), Action("key", keys=("ctrl", "d")))
        self.assertEqual(
            parse_action("ctrl+alt+delete"),
            Action("key", keys=("ctrl", "alt", "delete")),
        )
        self.assertEqual(parse_action("button:side"), Action("button", button="side"))
        self.assertEqual(parse_action(" BUTTON:Middle "), Action("button", button="middle"))
        self.assertEqual(parse_action("f12"), Action("key", keys=("f12",)))

    def test_invalid_actions(self):
        for bad in (
            "",
            "   ",
            "super+",
            "+super",
            "super+unknown",
            "button:foo",
            "button:",
            "button:left+ctrl",
            "none+super",
            "ctrl+ctrl",
            "Super+D+",
        ):
            with self.subTest(action=bad), self.assertRaises(ConfigError):
                parse_action(bad)
        with self.assertRaises(ConfigError):
            parse_action(123)


class ConfigTests(unittest.TestCase):
    def test_defaults(self):
        cfg = config_from_dict({})
        self.assertEqual(cfg.mode, "touchpad")
        self.assertTrue(cfg.grab)
        self.assertFalse(cfg.invert_x)
        self.assertFalse(cfg.invert_y)
        self.assertTrue(cfg.natural_scroll)
        self.assertTrue(cfg.click_by_touch_side)
        self.assertTrue(cfg.pinch_enabled)
        self.assertTrue(cfg.ignore_palm)
        self.assertAlmostEqual(cfg.sensitivity, 1.0)
        self.assertAlmostEqual(cfg.acceleration, 0.6)
        self.assertAlmostEqual(cfg.pointer_scale, 0.8)
        self.assertAlmostEqual(cfg.palm_threshold, 700.0)
        self.assertEqual(cfg.actions["overview"], Action("key", keys=("super",)))
        self.assertEqual(cfg.actions["show_desktop"], Action("key", keys=("super", "d")))
        self.assertEqual(cfg.actions["back"], Action("button", button="side"))
        self.assertEqual(cfg.actions["forward"], Action("button", button="extra"))
        self.assertEqual(len(DEFAULTS), len(Config.__dataclass_fields__) - 1)
        self.assertEqual(set(ACTION_DEFAULTS), set(cfg.actions))

    def test_overrides_from_toml(self):
        toml = """
        mode = "mouse"
        invert_y = true
        natural_scroll = false
        sensitivity = 1.5
        acceleration = 0
        pinch_threshold = 60
        device = "/dev/input/event7"
        grab = false

        [actions]
        overview = "ctrl+super"
        back = "none"
        """
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text(toml, encoding="utf-8")
            cfg = load_config(path)
        self.assertEqual(cfg.mode, "mouse")
        self.assertTrue(cfg.invert_y)
        self.assertFalse(cfg.natural_scroll)
        self.assertAlmostEqual(cfg.sensitivity, 1.5)
        self.assertAlmostEqual(cfg.acceleration, 0.0)
        self.assertAlmostEqual(cfg.pinch_threshold, 60.0)
        self.assertEqual(cfg.device, "/dev/input/event7")
        self.assertFalse(cfg.grab)
        self.assertEqual(cfg.actions["overview"], Action("key", keys=("ctrl", "super")))
        self.assertEqual(cfg.actions["back"], Action("none"))
        self.assertEqual(cfg.actions["forward"], Action("button", button="extra"))

    def test_unknown_key_warns_not_fatal(self):
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            cfg = config_from_dict({"nope": 1, "actions": {"bogus": "super"}})
        self.assertEqual(cfg.grab, True)
        messages = [str(w.message) for w in caught]
        self.assertTrue(any("unknown config key: nope" in m for m in messages))
        self.assertTrue(any("unknown config key: actions.bogus" in m for m in messages))

    def test_bad_values_raise_clear_errors(self):
        cases = {
            "mode": "trackpad",
            "grab": 1,
            "sensitivity": "fast",
            "pinch_threshold": -5,
            "swipe_distance": 0,
            "tap_distance": True,
            "right_side_fraction": float("nan"),
            "actions": "super",
            "actions.overview": None,
        }
        for key, value in cases.items():
            if key.startswith("actions."):
                data = {"actions": {key.split(".", 1)[1]: value}}
            else:
                data = {key: value}
            with self.subTest(key=key), self.assertRaises(ConfigError) as ctx:
                config_from_dict(data)
            self.assertIn(key.split(".")[-1], str(ctx.exception))

    def test_missing_user_config_uses_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "stillpad" / "config.toml"
            with patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp}):
                self.assertEqual(default_config_path(), path)
                self.assertEqual(load_config(), Config())
            with self.assertRaises(ConfigError):
                load_config(Path(tmp) / "does-not-exist.toml")

    def test_invalid_toml_raises_config_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text("mode = [unclosed", encoding="utf-8")
            with self.assertRaises(ConfigError):
                load_config(path)

    def test_rendered_default_toml_roundtrips(self):
        cfg = config_from_dict(parse_toml_text(render_default_toml()))
        self.assertEqual(cfg, Config())


if __name__ == "__main__":
    unittest.main()


class FallbackTomlParserTests(unittest.TestCase):
    """Python < 3.11 has no tomllib; the built-in parser must cover config."""

    def test_fallback_parses_default_config(self):
        from stillpad.config import _parse_toml_fallback
        data = _parse_toml_fallback(render_default_toml())
        self.assertEqual(config_from_dict(data), Config())

    def test_fallback_values_and_comments(self):
        from stillpad.config import _parse_toml_fallback
        data = _parse_toml_fallback(
            '# comment\nmode = "mouse"  # trailing\nsensitivity = 1.5\n'
            'grab = false\nswipe_distance = 130\n\n[actions]\nback = "button:side"\n'
        )
        cfg = config_from_dict(data)
        self.assertEqual(cfg.mode, "mouse")
        self.assertEqual(cfg.sensitivity, 1.5)
        self.assertFalse(cfg.grab)
        self.assertEqual(cfg.actions["back"].button, "side")

    def test_fallback_rejects_garbage_with_line_number(self):
        from stillpad.config import _parse_toml_fallback
        with self.assertRaises(ConfigError) as ctx:
            _parse_toml_fallback('mode = "mouse"\nthis is not toml\n')
        self.assertIn("line 2", str(ctx.exception))

    def test_load_config_without_tomllib(self):
        import stillpad.config as config_mod
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text('mode = "mouse"\n[actions]\noverview = "none"\n')
            with patch.object(config_mod, "tomllib", None):
                cfg = load_config(path)
            self.assertEqual(cfg.mode, "mouse")
            self.assertEqual(cfg.actions["overview"].kind, "none")


class RenderSaveTests(unittest.TestCase):
    def test_render_roundtrip_with_new_keys(self):
        from stillpad.config import render_config_toml
        cfg = Config(orientation="right", tap_enabled=False, sensitivity=1.7,
                     swipe_enabled=False)
        self.assertEqual(config_from_dict(parse_toml_text(render_config_toml(cfg))), cfg)

    def test_bad_orientation_rejected(self):
        with self.assertRaises(ConfigError):
            config_from_dict({"orientation": "diagonal"})
