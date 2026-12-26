"""Configuration and action-string parsing for Stillpad."""

from __future__ import annotations

import ast
import math
import os
import re
import warnings

try:
    import tomllib  # Python 3.11+
except ModuleNotFoundError:  # Python < 3.11 (e.g. Ubuntu 22.04 ships 3.10)
    try:
        import tomli as tomllib  # type: ignore[no-redef]
    except ModuleNotFoundError:
        tomllib = None  # type: ignore[assignment]
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SURFACE_X_MIN = -1100
SURFACE_X_MAX = 1258
SURFACE_Y_MIN = -1589
SURFACE_Y_MAX = 2047
SURFACE_X_RANGE = SURFACE_X_MAX - SURFACE_X_MIN
SURFACE_Y_RANGE = SURFACE_Y_MAX - SURFACE_Y_MIN
ORIENTATIONS = ("normal", "left", "right")

VALID_BUTTONS = frozenset({"left", "right", "middle", "side", "extra"})
VALID_MODIFIERS = frozenset({"super", "ctrl", "alt", "shift"})
_SPECIAL_KEYS = frozenset({
    "enter", "escape", "tab", "space", "backspace", "delete",
    "up", "down", "left", "right", "home", "end", "pageup", "pagedown",
})
VALID_KEYS = (
    VALID_MODIFIERS
    | _SPECIAL_KEYS
    | frozenset(chr(c) for c in range(ord("a"), ord("z") + 1))
    | frozenset(str(d) for d in range(10))
    | frozenset(f"f{i}" for i in range(1, 13))
)


class ConfigError(ValueError):
    """Raised for invalid configuration values or action strings."""


@dataclass(frozen=True)
class Action:
    """A parsed action string: key combo, single button click, or none."""

    kind: str
    keys: tuple[str, ...] = ()
    button: str | None = None


def parse_action(value: str) -> Action:
    """Parse and validate an action string.

    Accepted forms: "none", "button:<name>", or a "+"-joined key combo
    such as "super", "super+d", "ctrl+alt+delete".
    """
    if not isinstance(value, str):
        raise ConfigError(f"action must be a string, got {type(value).__name__}")
    text = value.strip().lower()
    if not text:
        raise ConfigError("empty action string")
    if text == "none":
        return Action("none")
    if text.startswith("button:"):
        name = text[len("button:"):]
        if name not in VALID_BUTTONS:
            raise ConfigError(
                f"unknown button {name!r} in action {value!r}; "
                f"expected one of {', '.join(sorted(VALID_BUTTONS))}"
            )
        return Action("button", button=name)
    if "button:" in text:
        raise ConfigError(f"cannot combine button action with keys in {value!r}")
    parts = text.split("+")
    if any(not p for p in parts):
        raise ConfigError(f"empty component in action {value!r}")
    normalized = tuple("ctrl" if p == "control" else p for p in parts)
    for part in normalized:
        if part not in VALID_KEYS:
            raise ConfigError(f"unknown key {part!r} in action {value!r}")
    if len(set(normalized)) != len(normalized):
        raise ConfigError(f"duplicate key in action {value!r}")
    return Action("key", keys=normalized)


DEFAULTS: dict[str, Any] = {
    "mode": "touchpad",
    "device": "",
    "grab": True,
    "invert_x": False,
    "invert_y": False,
    "natural_scroll": True,
    "sensitivity": 1.0,
    "acceleration": 0.6,
    "pointer_scale": 0.8,
    "scroll_scale": 1.0,
    "tap_distance": 25.0,
    "tap_timeout": 0.4,
    "drag_time": 0.30,
    "palm_threshold": 700.0,
    "ignore_palm": True,
    "resting_motion": 15.0,
    "resting_window": 0.15,
    "pinch_enabled": True,
    "pinch_threshold": 45.0,
    "pinch_cooldown": 0.20,
    "pinch_dominance": 1.5,
    "click_by_touch_side": True,
    "right_side_fraction": 0.65,
    "swipe_distance": 130.0,
    "notify": True,
    "debug": False,
    "orientation": "normal",
    "tap_enabled": True,
    "two_finger_tap_enabled": True,
    "three_finger_tap_enabled": True,
    "swipe_enabled": True,
    "scroll_enabled": True,
}

ACTION_DEFAULTS: dict[str, str] = {
    "overview": "super",
    "show_desktop": "super+d",
    "back": "button:side",
    "forward": "button:extra",
}

_BOOL_KEYS = frozenset(k for k, v in DEFAULTS.items() if isinstance(v, bool))
_FLOAT_KEYS = frozenset(k for k, v in DEFAULTS.items() if isinstance(v, float))
_STR_KEYS = frozenset(k for k, v in DEFAULTS.items() if isinstance(v, str))
_NONNEGATIVE_KEYS = frozenset({
    "sensitivity", "acceleration", "pointer_scale", "scroll_scale",
    "tap_distance", "tap_timeout", "drag_time", "palm_threshold",
    "resting_motion", "resting_window", "pinch_threshold", "pinch_cooldown",
    "pinch_dominance", "right_side_fraction", "swipe_distance",
})
_POSITIVE_KEYS = frozenset({
    "sensitivity", "pointer_scale", "tap_timeout", "drag_time",
    "pinch_cooldown", "pinch_dominance", "swipe_distance",
})


@dataclass
class Config:
    mode: str = "touchpad"
    device: str = ""
    grab: bool = True
    invert_x: bool = False
    invert_y: bool = False
    natural_scroll: bool = True
    sensitivity: float = 1.0
    acceleration: float = 0.6
    pointer_scale: float = 0.8
    scroll_scale: float = 1.0
    tap_distance: float = 25.0
    tap_timeout: float = 0.4
    drag_time: float = 0.30
    palm_threshold: float = 700.0
    ignore_palm: bool = True
    resting_motion: float = 15.0
    resting_window: float = 0.15
    pinch_enabled: bool = True
    pinch_threshold: float = 45.0
    pinch_cooldown: float = 0.20
    pinch_dominance: float = 1.5
    click_by_touch_side: bool = True
    right_side_fraction: float = 0.65
    swipe_distance: float = 130.0
    notify: bool = True
    debug: bool = False
    orientation: str = "normal"
    tap_enabled: bool = True
    two_finger_tap_enabled: bool = True
    three_finger_tap_enabled: bool = True
    swipe_enabled: bool = True
    scroll_enabled: bool = True
    actions: dict[str, Action] = field(
        default_factory=lambda: {k: parse_action(v) for k, v in ACTION_DEFAULTS.items()}
    )

    def __post_init__(self) -> None:
        normalized: dict[str, Action] = {}
        for name, value in self.actions.items():
            if isinstance(value, Action):
                normalized[name] = value
            else:
                try:
                    normalized[name] = parse_action(value)
                except ConfigError as exc:
                    raise ConfigError(f"actions.{name}: {exc}") from exc
        self.actions = normalized


def _validate_value(key: str, value: Any) -> Any:
    if key in _BOOL_KEYS:
        if not isinstance(value, bool):
            raise ConfigError(f"{key} must be a boolean, got {type(value).__name__}")
        return value
    if key in _FLOAT_KEYS:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ConfigError(f"{key} must be a number, got {type(value).__name__}")
        num = float(value)
        if not math.isfinite(num):
            raise ConfigError(f"{key} must be finite")
        if key in _NONNEGATIVE_KEYS and num < 0:
            raise ConfigError(f"{key} must be >= 0")
        if key in _POSITIVE_KEYS and num <= 0:
            raise ConfigError(f"{key} must be > 0")
        return num
    if key in _STR_KEYS:
        if not isinstance(value, str):
            raise ConfigError(f"{key} must be a string, got {type(value).__name__}")
        return value
    raise ConfigError(f"unknown config key: {key}")


def config_from_dict(data: dict[str, Any]) -> Config:
    """Build a Config from a parsed TOML mapping, warning on unknown keys."""
    values = dict(DEFAULTS)
    actions = dict(ACTION_DEFAULTS)
    for key, value in data.items():
        if key == "actions":
            if not isinstance(value, dict):
                raise ConfigError("actions must be a table")
            for action_name, action_value in value.items():
                if action_name not in ACTION_DEFAULTS:
                    warnings.warn(f"unknown config key: actions.{action_name}", stacklevel=2)
                    continue
                actions[action_name] = action_value
            continue
        if key not in DEFAULTS:
            warnings.warn(f"unknown config key: {key}", stacklevel=2)
            continue
        values[key] = _validate_value(key, value)
    if values["mode"] not in ("touchpad", "mouse"):
        raise ConfigError(f"mode must be 'touchpad' or 'mouse', got {values['mode']!r}")
    if values["orientation"] not in ORIENTATIONS:
        raise ConfigError(
            f"orientation must be one of {ORIENTATIONS}, got {values['orientation']!r}")
    parsed_actions = {}
    for action_name, action_value in actions.items():
        try:
            parsed_actions[action_name] = parse_action(action_value)
        except ConfigError as exc:
            raise ConfigError(f"actions.{action_name}: {exc}") from exc
    return Config(**values, actions=parsed_actions)


def _parse_toml_fallback(text: str) -> dict[str, Any]:
    """Minimal TOML parser for Stillpad's config shape (no tomllib/tomli).

    Supports comments, [table] headers, and key = value where value is a
    quoted string, boolean, integer or float. Anything else is a clear
    ConfigError naming the line, never a silent misparse.
    """
    data: dict[str, Any] = {}
    current = data
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            name = line[1:-1].strip()
            if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
                raise ConfigError(f"config line {lineno}: bad table header {raw!r}")
            current = data.setdefault(name, {})
            if not isinstance(current, dict):
                raise ConfigError(f"config line {lineno}: {name!r} is not a table")
            continue
        match = re.fullmatch(r"([A-Za-z0-9_-]+)\s*=\s*(.+)", line)
        if not match:
            raise ConfigError(f"config line {lineno}: cannot parse {raw!r}")
        key, value_text = match.group(1), match.group(2).strip()
        # Strip a trailing comment that is outside quotes.
        if value_text[:1] not in ('"', "'") and " #" in value_text:
            value_text = value_text.split(" #", 1)[0].strip()
        if value_text in ("true", "false"):
            value: Any = value_text == "true"
        elif value_text[:1] in ('"', "'"):
            try:
                value = ast.literal_eval(value_text)
            except (SyntaxError, ValueError) as exc:
                raise ConfigError(f"config line {lineno}: bad string {value_text!r}") from exc
            if not isinstance(value, str):
                raise ConfigError(f"config line {lineno}: bad string {value_text!r}")
        else:
            try:
                value = int(value_text.replace("_", ""), 10)
            except ValueError:
                try:
                    value = float(value_text.replace("_", ""))
                except ValueError:
                    raise ConfigError(
                        f"config line {lineno}: unsupported value {value_text!r} "
                        "(expected string, boolean or number)"
                    ) from None
        current[key] = value
    return data


def parse_toml_text(text: str) -> dict[str, Any]:
    """Parse TOML text with tomllib/tomli when present, else the fallback."""
    if tomllib is not None:
        try:
            return tomllib.loads(text)
        except Exception as exc:  # tomllib.TOMLDecodeError
            raise ConfigError(f"invalid TOML: {exc}") from exc
    return _parse_toml_fallback(text)


def default_config_path() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "stillpad" / "config.toml"


def load_config(path: str | os.PathLike[str] | None = None) -> Config:
    """Load config from TOML, returning defaults if no user config exists."""
    file_path = Path(path) if path is not None else default_config_path()
    if not file_path.exists():
        if path is not None:
            raise ConfigError(f"config file not found: {file_path}")
        return config_from_dict({})
    try:
        data = parse_toml_text(file_path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(f"cannot read config {file_path}: {exc}") from exc
    except ConfigError as exc:
        raise ConfigError(f"cannot read config {file_path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"config {file_path} must be a TOML table")
    return config_from_dict(data)


def render_default_toml() -> str:
    """A commented default config file for the installer."""
    lines = ["# Stillpad configuration (~/.config/stillpad/config.toml)"]
    for key, value in DEFAULTS.items():
        if isinstance(value, bool):
            shown = "true" if value else "false"
        elif isinstance(value, str):
            shown = f'"{value}"'
        else:
            shown = str(value)
        lines.append(f"{key} = {shown}")
    lines.append("")
    lines.append("[actions]")
    for key, value in ACTION_DEFAULTS.items():
        lines.append(f'{key} = "{value}"')
    return "\n".join(lines) + "\n"


def action_to_string(action: Action) -> str:
    if action.kind == "none":
        return "none"
    if action.kind == "button":
        return f"button:{action.button}"
    return "+".join(action.keys)


def render_config_toml(config: Config) -> str:
    """Serialize a Config back to TOML (round-trips through load_config)."""
    lines = ["# Stillpad configuration (~/.config/stillpad/config.toml)"]
    for key in DEFAULTS:
        value = getattr(config, key)
        if isinstance(value, bool):
            shown = "true" if value else "false"
        elif isinstance(value, str):
            shown = '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
        else:
            shown = repr(float(value))
        lines.append(f"{key} = {shown}")
    lines.append("")
    lines.append("[actions]")
    for key in ACTION_DEFAULTS:
        lines.append(f'{key} = "{action_to_string(config.actions[key])}"')
    return "\n".join(lines) + "\n"


def save_config(config: Config, path: str | os.PathLike[str] | None = None) -> Path:
    file_path = Path(path) if path is not None else default_config_path()
    file_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = file_path.with_suffix(".toml.tmp")
    tmp.write_text(render_config_toml(config), encoding="utf-8")
    tmp.replace(file_path)
    return file_path
