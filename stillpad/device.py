"""evdev hardware backend for Stillpad.

evdev is imported lazily inside functions so --help, config, doctor and the
stdlib-only test suite work on machines without python-evdev installed.
"""

from __future__ import annotations

import glob
import os
import shutil
import subprocess
from typing import Any, Iterable

from .config import Config
from .engine import (
    Button,
    Click,
    Event,
    KeyCombo,
    ModeChange,
    PhysicalButton,
    PhysicalRel,
    PointerMove,
    Scroll,
    TouchDown,
    TouchMove,
    TouchUp,
    WheelEvent,
    Zoom,
)

MODEL_PREFIX = "magic mouse"
APPLE_VENDOR_IDS = frozenset({0x05AC, 0x004C})  # USB vendor, Bluetooth SIG ID
# Magic Mouse 1 (BT), Magic Mouse 2, Magic Mouse (USB-C). Vendor + caps are
# the primary match; product IDs only add score, so unknown revisions work.
MAGIC_MOUSE_PRODUCT_IDS = frozenset({0x030D, 0x0269, 0x0323})
REQUIRED_ABS = "ABS_MT_POSITION_X"
HIRES_PER_NOTCH = 120

_BUTTON_CODES = {
    "left": "BTN_LEFT",
    "right": "BTN_RIGHT",
    "middle": "BTN_MIDDLE",
    "side": "BTN_SIDE",
    "extra": "BTN_EXTRA",
}
_PHYSICAL_BUTTONS = {"BTN_LEFT": "left", "BTN_RIGHT": "right", "BTN_MIDDLE": "middle"}
_KEY_ALIASES = {
    "super": "KEY_LEFTMETA",
    "ctrl": "KEY_LEFTCTRL",
    "alt": "KEY_LEFTALT",
    "shift": "KEY_LEFTSHIFT",
    "enter": "KEY_ENTER",
    "escape": "KEY_ESC",
    "space": "KEY_SPACE",
    "up": "KEY_UP",
    "down": "KEY_DOWN",
    "left": "KEY_LEFT",
    "right": "KEY_RIGHT",
}


class DeviceError(RuntimeError):
    """Raised when no usable Magic Mouse / uinput device is available."""


def _evdev() -> Any:
    try:
        import evdev
    except ImportError as exc:
        raise DeviceError(
            "python-evdev is not installed; install python3-evdev (apt/dnf) "
            "or python-evdev (pacman) on the target machine"
        ) from exc
    return evdev


def _name_to_code(ecodes: Any, name: str) -> int:
    code_name = _KEY_ALIASES.get(name)
    if code_name is None:
        if len(name) == 1 and name.isalpha():
            code_name = f"KEY_{name.upper()}"
        elif len(name) == 1 and name.isdigit():
            code_name = f"KEY_{name}"
        elif name.startswith("f") and name[1:].isdigit():
            code_name = f"KEY_{name.upper()}"
        elif name in ("tab", "backspace", "delete", "home", "end", "pageup", "pagedown"):
            code_name = f"KEY_{name.upper()}"
    code = getattr(ecodes, code_name, None) if code_name else None
    if code is None:
        raise DeviceError(f"no evdev keycode for {name!r}")
    return code


def _button_code(ecodes: Any, name: str) -> int:
    code = getattr(ecodes, _BUTTON_CODES.get(name, ""), None)
    if code is None:
        raise DeviceError(f"no evdev keycode for button {name!r}")
    return code


def _physical_button_name(ecodes: Any, code: int) -> str | None:
    for const, name in _PHYSICAL_BUTTONS.items():
        if getattr(ecodes, const, None) == code:
            return name
    return None


def _cap_codes(dev: Any, etype: int) -> list[int]:
    """Capability codes for one event type.

    python-evdev returns EV_ABS entries as (code, AbsInfo) tuples by
    default; normalize both shapes so checks work on real hardware.
    """
    try:
        caps = dev.capabilities(absinfo=False)
    except TypeError:
        caps = dev.capabilities()
    codes: list[int] = []
    for entry in caps.get(etype, []):
        codes.append(entry[0] if isinstance(entry, tuple) else entry)
    return codes


def _require_multitouch(dev: Any, ecodes: Any, path: str) -> None:
    required = getattr(ecodes, REQUIRED_ABS)
    if required not in _cap_codes(dev, ecodes.EV_ABS):
        dev.close()
        raise DeviceError(
            f"{path} ({dev.name}) does not report {REQUIRED_ABS}; "
            "check hid-magicmouse options report_touches=1 and emulate_scroll_wheel=0"
        )


def find_device(path_override: str | None = None) -> Any:
    """Return an evdev.InputDevice for the Magic Mouse, or raise DeviceError."""
    evdev = _evdev()
    ecodes = evdev.ecodes
    if path_override:
        try:
            dev = evdev.InputDevice(path_override)
        except OSError as exc:
            raise DeviceError(f"cannot open device {path_override}: {exc}") from exc
        _require_multitouch(dev, ecodes, path_override)
        return dev

    # Do not match on name alone: a renamed Magic Mouse (e.g. paired under a
    # custom Bluetooth name) has no "Magic Mouse" in its device name. Score
    # by Apple vendor/product IDs + multitouch + relative axes instead.
    candidates: list[tuple[int, str, Any]] = []
    for path in sorted(glob.glob("/dev/input/event*")):
        try:
            dev = evdev.InputDevice(path)
        except OSError:
            continue
        try:
            name = dev.name or ""
            abs_codes = _cap_codes(dev, ecodes.EV_ABS)
            rel_codes = _cap_codes(dev, ecodes.EV_REL)
        except OSError:
            dev.close()
            continue
        if getattr(ecodes, REQUIRED_ABS) not in abs_codes:
            dev.close()
            continue
        if getattr(ecodes, "REL_X", -1) not in rel_codes:
            dev.close()  # touchpad/trackpad: multitouch but no relative axes
            continue
        score = 0
        info = getattr(dev, "info", None)
        if getattr(info, "vendor", None) in APPLE_VENDOR_IDS:
            score += 4
            if getattr(info, "product", None) in MAGIC_MOUSE_PRODUCT_IDS:
                score += 2
        if MODEL_PREFIX in name.lower():
            score += 4
        elif "mouse" in name.lower():
            score += 1
        if score == 0:
            dev.close()
            continue
        candidates.append((score, path, dev))

    if not candidates:
        raise DeviceError(
            "no Magic Mouse with multitouch found in /dev/input/event*; "
            "pass --device /dev/input/eventN to override, and ensure the user "
            "is in the 'input' group and hid-magicmouse report_touches=1"
        )
    candidates.sort(key=lambda item: (-item[0], item[1]))
    chosen = candidates[0][2]
    for _score, _path, extra in candidates[1:]:
        extra.close()
    return chosen


def make_uinput(config: Config) -> Any:
    """Create the virtual mouse/keys UInput device from config actions."""
    evdev = _evdev()
    ecodes = evdev.ecodes
    rel = [getattr(ecodes, c) for c in (
        "REL_X", "REL_Y", "REL_WHEEL", "REL_HWHEEL",
        "REL_WHEEL_HI_RES", "REL_HWHEEL_HI_RES",
    ) if hasattr(ecodes, c)]
    keys: set[int] = {_button_code(ecodes, name) for name in _BUTTON_CODES}
    for name in ("super", "ctrl", "alt", "shift", "d"):
        keys.add(_name_to_code(ecodes, name))
    for action in config.actions.values():
        if action.kind == "button" and action.button:
            keys.add(_button_code(ecodes, action.button))
        elif action.kind == "key":
            for key in action.keys:
                keys.add(_name_to_code(ecodes, key))
    try:
        return evdev.UInput(
            {ecodes.EV_REL: rel, ecodes.EV_KEY: sorted(keys)},
            name="Stillpad Virtual Mouse",
            version=0x3,
        )
    except OSError as exc:
        raise DeviceError(
            f"cannot create /dev/uinput virtual device: {exc}; "
            "check the udev rule KERNEL==\"uinput\", GROUP=\"input\", MODE=\"0660\""
        ) from exc


class Normalizer:
    """Turn raw evdev events into timestamped, frame-synchronized engine events."""

    def __init__(self, ecodes: Any | None = None):
        self.ecodes = ecodes if ecodes is not None else _evdev().ecodes
        self._slot = 0
        self._slots: dict[int, dict[str, Any]] = {}
        self._prev: dict[int, tuple[int, float, float, float]] = {}
        self._rel_dx = 0
        self._rel_dy = 0
        self._wheel_dx = 0
        self._wheel_dy = 0
        self._last_t = 0.0

    def _timestamp(self, ev: Any) -> float:
        t = ev.timestamp() if hasattr(ev, "timestamp") else ev.sec + ev.usec / 1e6
        t = max(float(t), self._last_t)
        self._last_t = t
        return t

    def _slot_state(self) -> dict[str, Any]:
        state = self._slots.get(self._slot)
        if state is None:
            state = {"tid": None, "x": 0.0, "y": 0.0, "major": 0.0}
            self._slots[self._slot] = state
        return state

    def feed_many(self, raw: Iterable[Any]) -> list[Event]:
        out: list[Event] = []
        for ev in raw:
            out.extend(self.feed(ev))
        return out

    def feed(self, ev: Any) -> list[Event]:
        ec = self.ecodes
        t = self._timestamp(ev)
        out: list[Event] = []

        if ev.type == ec.EV_SYN and ev.code == ec.SYN_REPORT:
            out.extend(self._flush_touches(t))
            if self._rel_dx or self._rel_dy:
                out.append(PhysicalRel(self._rel_dx, self._rel_dy, t))
            if self._wheel_dx or self._wheel_dy:
                out.append(WheelEvent(self._wheel_dx, self._wheel_dy, t))
            self._rel_dx = self._rel_dy = self._wheel_dx = self._wheel_dy = 0
            return out

        if ev.type == ec.EV_ABS:
            if ev.code == ec.ABS_MT_SLOT:
                self._slot = int(ev.value)
            elif ev.code == ec.ABS_MT_TRACKING_ID:
                state = self._slot_state()
                state["tid"] = None if ev.value < 0 else int(ev.value)
            elif ev.code == ec.ABS_MT_POSITION_X:
                self._slot_state()["x"] = float(ev.value)
            elif ev.code == ec.ABS_MT_POSITION_Y:
                self._slot_state()["y"] = float(ev.value)
            elif ev.code == ec.ABS_MT_TOUCH_MAJOR:
                self._slot_state()["major"] = float(ev.value)
        elif ev.type == ec.EV_REL:
            if ev.code == ec.REL_X:
                self._rel_dx += ev.value
            elif ev.code == ec.REL_Y:
                self._rel_dy += ev.value
            elif ev.code in (ec.REL_WHEEL, getattr(ec, "REL_WHEEL_HI_RES", None)):
                self._wheel_dy += ev.value
            elif ev.code in (ec.REL_HWHEEL, getattr(ec, "REL_HWHEEL_HI_RES", None)):
                self._wheel_dx += ev.value
        elif ev.type == ec.EV_KEY and ev.value in (0, 1):
            name = _physical_button_name(ec, ev.code)
            if name is not None:
                out.append(PhysicalButton(name, bool(ev.value), t))
        return out

    def _flush_touches(self, t: float) -> list[Event]:
        out: list[Event] = []
        current: dict[int, tuple[int, float, float, float]] = {}
        moved_slots: list[int] = []
        for slot, state in sorted(self._slots.items()):
            tid = state["tid"]
            if tid is None:
                continue
            snap = (tid, state["x"], state["y"], state["major"])
            current[slot] = snap
            prev = self._prev.get(slot)
            if prev is None or prev[0] != tid:
                out.append(TouchDown(slot, tid, snap[1], snap[2], t, snap[3]))
            elif prev[1:] != snap[1:]:
                out.append(TouchMove(slot, snap[1], snap[2], t, snap[3]))
                moved_slots.append(slot)
        if len(current) == 2 and len(moved_slots) == 1:
            other = next(slot for slot in current if slot != moved_slots[0])
            prev = self._prev.get(other)
            tid, x, y, major = current[other]
            if prev is not None and prev[0] == tid:
                flush = TouchMove(other, x, y, t, major)
                index = len(out)
                for i, event in enumerate(out):
                    if getattr(event, "slot", -1) > other:
                        index = i
                        break
                out.insert(index, flush)
        for slot in sorted(self._prev):
            if slot not in current:
                out.append(TouchUp(slot, t))
        self._prev = current
        for slot in list(self._slots):
            if self._slots[slot]["tid"] is None:
                del self._slots[slot]
        return out


class VirtualMouse:
    """Translate engine actions into uinput writes with syn after each batch."""

    def __init__(self, config: Config, ui: Any | None = None, ecodes: Any | None = None):
        self.config = config
        self.ui = ui if ui is not None else make_uinput(config)
        self.ecodes = ecodes if ecodes is not None else _evdev().ecodes
        self._wheel_hx = 0.0
        self._wheel_hy = 0.0

    def _syn(self) -> None:
        self.ui.syn()

    def _write_key(self, name: str, pressed: bool) -> None:
        self.ui.write(self.ecodes.EV_KEY, _name_to_code(self.ecodes, name), 1 if pressed else 0)

    def _write_button(self, name: str, pressed: bool) -> None:
        self.ui.write(self.ecodes.EV_KEY, _button_code(self.ecodes, name), 1 if pressed else 0)

    def _write_wheel_hires(self, hx: int, hy: int) -> None:
        rel = self.ecodes
        hires_x = getattr(rel, "REL_HWHEEL_HI_RES", None)
        hires_y = getattr(rel, "REL_WHEEL_HI_RES", None)
        self._wheel_hx += hx
        self._wheel_hy += hy
        nx = int(self._wheel_hx / HIRES_PER_NOTCH)
        ny = int(self._wheel_hy / HIRES_PER_NOTCH)
        self._wheel_hx -= nx * HIRES_PER_NOTCH
        self._wheel_hy -= ny * HIRES_PER_NOTCH
        if hx:
            if hires_x is not None:
                self.ui.write(rel.EV_REL, hires_x, hx)
            if nx:
                self.ui.write(rel.EV_REL, rel.REL_HWHEEL, nx)
        if hy:
            if hires_y is not None:
                self.ui.write(rel.EV_REL, hires_y, hy)
            if ny:
                self.ui.write(rel.EV_REL, rel.REL_WHEEL, ny)

    def emit(self, actions: Iterable[Any]) -> None:
        for action in actions:
            if isinstance(action, PointerMove):
                if action.dx:
                    self.ui.write(self.ecodes.EV_REL, self.ecodes.REL_X, action.dx)
                if action.dy:
                    self.ui.write(self.ecodes.EV_REL, self.ecodes.REL_Y, action.dy)
                self._syn()
            elif isinstance(action, Scroll):
                self._write_wheel_hires(action.dx, action.dy)
                self._syn()
            elif isinstance(action, Button):
                self._write_button(action.button, action.pressed)
                self._syn()
            elif isinstance(action, Click):
                self._write_button(action.button, True)
                self._syn()
                self._write_button(action.button, False)
                self._syn()
            elif isinstance(action, KeyCombo):
                for key in action.keys:
                    self._write_key(key, True)
                self._syn()
                for key in reversed(action.keys):
                    self._write_key(key, False)
                self._syn()
            elif isinstance(action, Zoom):
                step = 1 if action.steps > 0 else -1
                for key in ("ctrl",):
                    self._write_key(key, True)
                self._syn()
                hires_y = getattr(self.ecodes, "REL_WHEEL_HI_RES", None)
                for _ in range(abs(action.steps)):
                    if hires_y is not None:
                        self.ui.write(self.ecodes.EV_REL, hires_y, step * HIRES_PER_NOTCH)
                    self.ui.write(self.ecodes.EV_REL, self.ecodes.REL_WHEEL, step)
                    self._syn()
                self._write_key("ctrl", False)
                self._syn()
            elif isinstance(action, ModeChange):
                continue
            else:
                raise TypeError(f"unsupported action type: {type(action).__name__}")

    def release_all_buttons(self) -> None:
        for name in _BUTTON_CODES:
            self._write_button(name, False)
        self._syn()

    def close(self) -> None:
        try:
            self.release_all_buttons()
        finally:
            self.ui.close()


class DeviceSession:
    """Context manager guaranteeing ungrab on normal exit, signals or exceptions."""

    def __init__(self, path: str | None = None, grab: bool = True):
        self.path = path
        self.grab = grab
        self.dev: Any = None
        self.grabbed = False

    def __enter__(self) -> Any:
        self.dev = find_device(self.path)
        if self.grab:
            try:
                self.dev.grab()
                self.grabbed = True
            except Exception as exc:
                label = getattr(self.dev, "path", self.path)
                self.dev.close()
                self.dev = None
                raise DeviceError(f"cannot grab {label}: {exc}") from exc
        return self.dev

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self.grabbed:
            try:
                self.dev.ungrab()
            except Exception:
                pass
            self.grabbed = False
        if self.dev is not None:
            try:
                self.dev.close()
            except Exception:
                pass
            self.dev = None


def device_fd(dev: Any) -> int:
    fd = getattr(dev, "fd", None)
    return int(fd if fd is not None else dev.fileno())


def notify_mode(mode: str, enabled: bool) -> None:
    """Best-effort notify-send on mode switch; never fatal."""
    if not enabled or not shutil.which("notify-send"):
        return
    try:
        subprocess.run(
            ["notify-send", "Stillpad", f"Mode: {mode}"],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def diagnose(config: Config) -> list[tuple[str, str, str]]:
    """Return (status, label, detail) rows for `doctor` without importing evdev eagerly."""
    rows: list[tuple[str, str, str]] = []
    try:
        evdev = _evdev()
    except DeviceError as exc:
        rows.append(("WARN", "evdev", str(exc)))
        return rows
    rows.append(("OK", "evdev", f"imported (python-evdev {getattr(evdev, '__version__', '?')})"))

    try:
        dev = find_device(config.device or None)
    except DeviceError as exc:
        rows.append(("WARN", "device", str(exc)))
    else:
        ecodes = evdev.ecodes
        missing = [c for c in ("ABS_MT_POSITION_X", "ABS_MT_POSITION_Y", "REL_X", "REL_Y")
                   if not hasattr(ecodes, c) or getattr(ecodes, c) not in
                   _cap_codes(dev, getattr(ecodes, "EV_ABS" if c.startswith("ABS") else "EV_REL"))]
        rows.append(("OK", "device", f"{dev.path} — {dev.name}"))
        if missing:
            rows.append(("WARN", "capabilities", f"missing: {', '.join(missing)}"))
        else:
            rows.append(("OK", "capabilities", "multitouch ABS_MT + REL_X/Y present"))
        dev.close()

    if os.path.exists("/dev/uinput"):
        rows.append(("OK" if os.access("/dev/uinput", os.W_OK) else "WARN", "uinput",
                     "/dev/uinput writable" if os.access("/dev/uinput", os.W_OK)
                     else "/dev/uinput exists but is not writable (add input group udev rule)"))
    else:
        rows.append(("WARN", "uinput", "/dev/uinput not present (virtual mouse unavailable here)"))

    rows.append(("OK" if shutil.which("notify-send") else "WARN", "notify-send",
                 "available" if shutil.which("notify-send") else "not installed (mode notifications disabled)"))
    return rows
