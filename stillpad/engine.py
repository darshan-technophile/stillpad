"""Pure, deterministic gesture and mode engine for Stillpad.

All timestamps are supplied by the caller (seconds); no wall-clock reads, no
evdev imports, no I/O. Input is normalized events, output is abstract actions.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable, Union

from .config import (Action, Config, SURFACE_X_MIN, SURFACE_X_RANGE,
                     SURFACE_Y_MIN, SURFACE_Y_RANGE)

SPEED_REF = 1000.0
ACCEL_CAP = 2.0


@dataclass(frozen=True)
class TouchDown:
    slot: int
    tracking_id: int
    x: float
    y: float
    t: float
    major: float = 0.0


@dataclass(frozen=True)
class TouchMove:
    slot: int
    x: float
    y: float
    t: float
    major: float = 0.0


@dataclass(frozen=True)
class TouchUp:
    slot: int
    t: float


@dataclass(frozen=True)
class PhysicalRel:
    dx: int
    dy: int
    t: float


@dataclass(frozen=True)
class PhysicalButton:
    button: str
    pressed: bool
    t: float


@dataclass(frozen=True)
class WheelEvent:
    dx: int
    dy: int
    t: float


Event = Union[TouchDown, TouchMove, TouchUp, PhysicalRel, PhysicalButton, WheelEvent]


@dataclass(frozen=True)
class PointerMove:
    dx: int
    dy: int


@dataclass(frozen=True)
class Scroll:
    dx: int
    dy: int


@dataclass(frozen=True)
class Button:
    button: str
    pressed: bool


@dataclass(frozen=True)
class Click:
    button: str


@dataclass(frozen=True)
class KeyCombo:
    keys: tuple[str, ...]


@dataclass(frozen=True)
class Zoom:
    steps: int


@dataclass(frozen=True)
class ModeChange:
    mode: str


ActionOut = Union[PointerMove, Scroll, Button, Click, KeyCombo, Zoom, ModeChange]


@dataclass
class _Touch:
    slot: int
    tracking_id: int
    x: float
    y: float
    t: float
    prev_t: float
    major: float
    start_x: float
    start_y: float
    start_t: float
    ignored: bool = False
    resting: bool = False


def _emit_action(spec: Action) -> list[ActionOut]:
    if spec.kind == "none":
        return []
    if spec.kind == "button":
        return [Click(spec.button)]
    return [KeyCombo(spec.keys)]


def _quantize(delta: float, remainder: float) -> tuple[int, float]:
    total = remainder + delta
    whole = math.trunc(total)
    return whole, total - whole


class Engine:
    """Gesture state machine shared by both modes."""

    def __init__(self, config: Config | None = None):
        self.config = config if config is not None else Config()
        self.mode = self.config.mode
        self.touches: dict[int, _Touch] = {}
        self._px_rem = 0.0
        self._py_rem = 0.0
        self._sx_rem = 0.0
        self._sy_rem = 0.0
        self._held_button: str | None = None
        self._held_physical: dict[str, str] = {}
        self._dragging = False
        self._drag_candidate = False
        self._last_tap_t: float | None = None
        self._pinch_last_step_t = -1e9
        self._seq: dict | None = None

    @property
    def _sx(self) -> float:
        return -1.0 if self.config.invert_x else 1.0

    @property
    def _sy(self) -> float:
        return -1.0 if self.config.invert_y else 1.0

    def _rotate(self, dx: float, dy: float) -> tuple[float, float]:
        """Map surface deltas for a mouse used rotated (horizontal)."""
        if self.config.orientation == "left":
            return dy, -dx
        if self.config.orientation == "right":
            return -dy, dx
        return dx, dy

    def set_config(self, config: Config) -> list[ActionOut]:
        """Apply reloaded config live; clears touch state to avoid jumps."""
        out = self._release_held()
        self.config = config
        self.touches.clear()
        self._seq = None
        self._px_rem = self._py_rem = self._sx_rem = self._sy_rem = 0.0
        return out

    def _active_touches(self) -> list[_Touch]:
        return sorted(
            (t for t in self.touches.values() if not t.ignored and not t.resting),
            key=lambda t: (t.start_t, t.slot),
        )

    def _centroid(self, touches: list[_Touch]) -> tuple[float, float]:
        return self._centroid_points({t.slot: (t.x, t.y) for t in touches})

    def _centroid_points(self, points: dict[int, tuple[float, float]]) -> tuple[float, float]:
        sx, sy = self._sx, self._sy
        n = len(points)
        rotated = [self._rotate(px, py) for px, py in points.values()]
        return (sum(p[0] for p in rotated) * sx / n,
                sum(p[1] for p in rotated) * sy / n)

    @staticmethod
    def _distance_points(a: tuple[float, float], b: tuple[float, float]) -> float:
        return math.hypot(a[0] - b[0], a[1] - b[1])

    def _reset_pair_state(self, active: list[_Touch]) -> None:
        seq = self._seq
        assert seq is not None
        seq["committed"] = {t.slot: (t.x, t.y) for t in active}
        seq["pending"] = {}
        seq["pinch_acc"] = 0.0
        seq["pinch_cmove_acc"] = 0.0

    def _disp(self, touch: _Touch) -> float:
        return math.hypot(
            (touch.x - touch.start_x) * self._sx,
            (touch.y - touch.start_y) * self._sy,
        )

    def _new_seq(self, t: float) -> None:
        self._seq = {
            "start_t": t,
            "max_fingers": 0,
            "max_move": 0.0,
            "swipe_origin": None,
            "swipe_fired": False,
            "pinch_suppressed": False,
            "pinch_acc": 0.0,
            "pinch_cmove_acc": 0.0,
            "committed": None,
            "pending": {},
        }

    def handle(self, event: Event) -> list[ActionOut]:
        if isinstance(event, TouchDown):
            return self._on_down(event)
        if isinstance(event, TouchMove):
            return self._on_move(event)
        if isinstance(event, TouchUp):
            return self._on_up(event)
        if isinstance(event, PhysicalRel):
            return self._on_physical_rel(event)
        if isinstance(event, PhysicalButton):
            return self._on_physical_button(event)
        if isinstance(event, WheelEvent):
            return []
        raise TypeError(f"unsupported event type: {type(event).__name__}")

    def handle_many(self, events: Iterable[Event]) -> list[ActionOut]:
        out: list[ActionOut] = []
        for event in events:
            out.extend(self.handle(event))
        return out

    def _accum_pointer(self, dx: float, dy: float) -> list[ActionOut]:
        ix, self._px_rem = _quantize(dx, self._px_rem)
        iy, self._py_rem = _quantize(dy, self._py_rem)
        if ix or iy:
            return [PointerMove(ix, iy)]
        return []

    def _accum_scroll(self, wx: float, wy: float) -> list[ActionOut]:
        ix, self._sx_rem = _quantize(wx, self._sx_rem)
        iy, self._sy_rem = _quantize(wy, self._sy_rem)
        if ix or iy:
            return [Scroll(ix, iy)]
        return []

    def _on_down(self, ev: TouchDown) -> list[ActionOut]:
        touch = _Touch(
            slot=ev.slot, tracking_id=ev.tracking_id, x=ev.x, y=ev.y,
            t=ev.t, prev_t=ev.t, major=ev.major,
            start_x=ev.x, start_y=ev.y, start_t=ev.t,
        )
        if (
            self.config.ignore_palm
            and self.config.palm_threshold > 0
            and ev.major > self.config.palm_threshold
        ):
            touch.ignored = True
        else:
            active = self._active_touches()
            if active:
                primary_moved = any(self._disp(t) > self.config.tap_distance for t in active)
                late = (ev.t - active[0].start_t) > self.config.resting_window
                if primary_moved or late:
                    touch.resting = True
        self.touches[ev.slot] = touch
        if touch.ignored or touch.resting:
            return []
        if self._seq is None:
            self._new_seq(ev.t)
            self._drag_candidate = (
                self.config.tap_enabled
                and self._last_tap_t is not None
                and ev.t - self._last_tap_t <= self.config.drag_time
            )
        active = self._active_touches()
        seq = self._seq
        assert seq is not None
        seq["max_fingers"] = max(seq["max_fingers"], len(active))
        k = 2 if self.mode == "mouse" else 3
        if seq["swipe_origin"] is None and len(active) >= k:
            seq["swipe_origin"] = self._centroid(active)
        if len(active) == 2:
            self._reset_pair_state(active)
        else:
            seq["committed"] = None
            seq["pending"] = {}
        return []

    def _on_move(self, ev: TouchMove) -> list[ActionOut]:
        touch = self.touches.get(ev.slot)
        if touch is None or touch.ignored or self._seq is None:
            return []
        dx, dy = self._rotate(ev.x - touch.x, ev.y - touch.y)
        dx *= self._sx
        dy *= self._sy
        dt = max(ev.t - touch.prev_t, 0.001)
        touch.prev_t = ev.t
        touch.x, touch.y, touch.t, touch.major = ev.x, ev.y, ev.t, ev.major

        disp = self._disp(touch)
        if touch.resting:
            if disp <= self.config.resting_motion:
                return []
            touch.resting = False
            active = self._active_touches()
            self._seq["max_fingers"] = max(self._seq["max_fingers"], len(active))
            k = 2 if self.mode == "mouse" else 3
            if self._seq["swipe_origin"] is None and len(active) >= k:
                self._seq["swipe_origin"] = self._centroid(active)
            if len(active) == 2:
                self._reset_pair_state(active)
            return []
        active = self._active_touches()
        seq = self._seq
        seq["max_move"] = max(seq["max_move"], max((self._disp(t) for t in active), default=0.0))
        n = len(active)
        if n == 0:
            return []
        if self.mode == "touchpad":
            if n == 1:
                return self._touchpad_one_finger(dx, dy, dt, disp)
            if n == 2:
                return self._touchpad_two_finger(active, ev)
            return self._check_swipe(active, required_n=3, vertical=True, horizontal=True)
        if n == 1:
            return self._mouse_one_finger(dx, dy)
        if n == 2:
            pinch = self._pinch_step(active, ev)
            if pinch is not None:
                return pinch
            return self._check_swipe(active, required_n=2, vertical=False, horizontal=True)
        return self._check_swipe(active, required_n=3, vertical=True, horizontal=True)

    def _touchpad_one_finger(
        self, dx: float, dy: float, dt: float, disp: float
    ) -> list[ActionOut]:
        out: list[ActionOut] = []
        speed = math.hypot(dx, dy) / dt
        gain = (
            self.config.sensitivity
            * self.config.pointer_scale
            * (1.0 + self.config.acceleration * min(speed / SPEED_REF, ACCEL_CAP))
        )
        out.extend(self._accum_pointer(dx * gain, dy * gain))
        if self._drag_candidate and not self._dragging and disp > self.config.tap_distance:
            self._dragging = True
            self._drag_candidate = False
            self._held_button = "left"
            out.append(Button("left", True))
        return out

    def _mouse_one_finger(self, dx: float, dy: float) -> list[ActionOut]:
        if not self.config.scroll_enabled:
            return []
        sign = 1 if self.config.natural_scroll else -1
        return self._accum_scroll(-sign * dx * self.config.scroll_scale,
                                  sign * dy * self.config.scroll_scale)

    def _pinch_step(self, active: list[_Touch], ev: TouchMove) -> list[ActionOut] | None:
        """Pinch-zoom detection for a two-finger frame.

        Returns [Zoom] on a step, [] while a pinch is in progress, or None
        when pinch is disabled/suppressed and the caller should treat the
        frame as scroll/swipe instead.
        """
        seq = self._seq
        assert seq is not None
        if not self.config.pinch_enabled or seq["pinch_suppressed"]:
            return None
        committed: dict[int, tuple[float, float]] | None = seq["committed"]
        if committed is None or set(committed) != {t.slot for t in active}:
            self._reset_pair_state(active)
            return []
        seq["pending"][ev.slot] = (ev.x, ev.y)
        pending: dict[int, tuple[float, float]] = seq["pending"]
        if not all(slot in pending for slot in committed):
            return []
        if all(pending[slot] == committed[slot] for slot in committed):
            return []
        slots = list(committed)
        old_c = self._centroid_points(committed)
        new_c = self._centroid_points(pending)
        cdx, cdy = new_c[0] - old_c[0], new_c[1] - old_c[1]
        ddist = self._distance_points(pending[slots[0]], pending[slots[1]]) - \
            self._distance_points(committed[slots[0]], committed[slots[1]])
        seq["committed"] = dict(pending)
        seq["pending"] = {}
        seq["last_cdx"], seq["last_cdy"] = cdx, cdy
        cmove = math.hypot(cdx, cdy)
        seq["pinch_acc"] += ddist
        seq["pinch_cmove_acc"] += cmove
        pinch_dominant = abs(seq["pinch_acc"]) >= (
            self.config.pinch_dominance * max(seq["pinch_cmove_acc"], 1e-6)
        )
        if pinch_dominant:
            if abs(seq["pinch_acc"]) >= self.config.pinch_threshold:
                if (ev.t - self._pinch_last_step_t) >= self.config.pinch_cooldown:
                    steps = 1 if seq["pinch_acc"] > 0 else -1
                    seq["pinch_acc"] = 0.0
                    seq["pinch_cmove_acc"] = 0.0
                    self._pinch_last_step_t = ev.t
                    return [Zoom(steps)]
                seq["pinch_acc"] = 0.0
                seq["pinch_cmove_acc"] = 0.0
            return []
        seq["pinch_suppressed"] = True
        seq["pinch_acc"] = 0.0
        seq["pinch_cmove_acc"] = 0.0
        return None

    def _touchpad_two_finger(self, active: list[_Touch], ev: TouchMove) -> list[ActionOut]:
        seq = self._seq
        assert seq is not None
        # Track centroid delta for scroll even when pinch is off: reuse the
        # committed/pending frame pairing from _pinch_step by running it
        # with pinch forced on for bookkeeping when needed.
        if self.config.pinch_enabled and not seq["pinch_suppressed"]:
            pinch = self._pinch_step(active, ev)
            if pinch is not None:
                return pinch
            cdx, cdy = seq.get("last_cdx", 0.0), seq.get("last_cdy", 0.0)
        else:
            committed: dict[int, tuple[float, float]] | None = seq["committed"]
            if committed is None or set(committed) != {t.slot for t in active}:
                self._reset_pair_state(active)
                return []
            seq["pending"][ev.slot] = (ev.x, ev.y)
            pending: dict[int, tuple[float, float]] = seq["pending"]
            if not all(slot in pending for slot in committed):
                return []
            if all(pending[slot] == committed[slot] for slot in committed):
                return []
            old_c = self._centroid_points(committed)
            new_c = self._centroid_points(pending)
            cdx, cdy = new_c[0] - old_c[0], new_c[1] - old_c[1]
            seq["committed"] = dict(pending)
            seq["pending"] = {}
        if not self.config.scroll_enabled:
            return []
        sign = 1 if self.config.natural_scroll else -1
        return self._accum_scroll(
            -sign * cdx * self.config.scroll_scale,
            sign * cdy * self.config.scroll_scale,
        )

    def _check_swipe(
        self,
        active: list[_Touch],
        *,
        required_n: int,
        vertical: bool,
        horizontal: bool,
    ) -> list[ActionOut]:
        if not self.config.swipe_enabled:
            return []
        seq = self._seq
        assert seq is not None
        if len(active) < required_n:
            return []
        if seq["swipe_origin"] is None:
            seq["swipe_origin"] = self._centroid(active)
            return []
        if seq["swipe_fired"]:
            return []
        cx, cy = self._centroid(active)
        dx = cx - seq["swipe_origin"][0]
        dy = cy - seq["swipe_origin"][1]
        if max(abs(dx), abs(dy)) < self.config.swipe_distance:
            return []
        name: str | None = None
        if horizontal and abs(dx) >= abs(dy):
            name = "back" if dx < 0 else "forward"
        elif vertical and abs(dy) > abs(dx):
            name = "overview" if dy < 0 else "show_desktop"
        if name is None:
            return []
        seq["swipe_fired"] = True
        return _emit_action(self.config.actions[name])

    def _on_up(self, ev: TouchUp) -> list[ActionOut]:
        if ev.slot not in self.touches:
            return []
        del self.touches[ev.slot]
        active = self._active_touches()
        if active or self._seq is None:
            return []
        out: list[ActionOut] = []
        if self._held_button is not None:
            out.append(Button(self._held_button, False))
            self._held_button = None
        self._dragging = False
        self._drag_candidate = False
        seq = self._seq
        self._seq = None
        tap = (
            seq["max_fingers"] in (1, 2, 3)
            and seq["max_move"] <= self.config.tap_distance
            and (ev.t - seq["start_t"]) <= self.config.tap_timeout
        )
        if tap:
            out.extend(self._complete_tap(seq["max_fingers"], ev.t))
        return out

    def _complete_tap(self, n: int, t: float) -> list[ActionOut]:
        self._last_tap_t = t
        if self.mode == "touchpad":
            if n == 1 and self.config.tap_enabled:
                return [Click("left")]
            if n == 2 and self.config.two_finger_tap_enabled:
                return [Click("right")]
            if n == 3 and self.config.three_finger_tap_enabled:
                return self.set_mode("mouse")
        else:
            if n == 2 and self.config.two_finger_tap_enabled:
                return [Click("middle")]
            if n == 3 and self.config.three_finger_tap_enabled:
                return self.set_mode("touchpad")
        return []

    def _on_physical_rel(self, ev: PhysicalRel) -> list[ActionOut]:
        if self.mode != "mouse":
            return []
        if ev.dx or ev.dy:
            return [PointerMove(ev.dx, ev.dy)]
        return []

    def _release_held(self) -> list[ActionOut]:
        out: list[ActionOut] = []
        if self._held_button is not None:
            out.append(Button(self._held_button, False))
            self._held_button = None
        for mapped in self._held_physical.values():
            out.append(Button(mapped, False))
        self._held_physical.clear()
        self._dragging = False
        self._drag_candidate = False
        return out

    def _on_physical_button(self, ev: PhysicalButton) -> list[ActionOut]:
        if ev.button not in ("left", "right", "middle"):
            return []
        if not ev.pressed:
            mapped = self._held_physical.pop(ev.button, None)
            return [Button(mapped, False)] if mapped is not None else []
        mapped = ev.button
        if ev.button == "left" and self.mode == "touchpad" and self.config.click_by_touch_side:
            for touch in self._active_touches():
                if self.config.orientation == "normal":
                    frac = (touch.x - SURFACE_X_MIN) / SURFACE_X_RANGE
                elif self.config.orientation == "left":
                    frac = (touch.y - SURFACE_Y_MIN) / SURFACE_Y_RANGE
                else:
                    frac = 1.0 - (touch.y - SURFACE_Y_MIN) / SURFACE_Y_RANGE
                if frac >= self.config.right_side_fraction:
                    mapped = "right"
                    break
        self._held_physical[ev.button] = mapped
        return [Button(mapped, True)]

    def set_mode(self, mode: str) -> list[ActionOut]:
        """Switch modes, releasing any held button and clearing touch tracking."""
        if mode not in ("touchpad", "mouse"):
            raise ValueError(f"unknown mode: {mode!r}")
        if mode == self.mode:
            return []
        out = self._release_held()
        self.touches.clear()
        self._seq = None
        self._px_rem = self._py_rem = self._sx_rem = self._sy_rem = 0.0
        self._pinch_last_step_t = -1e9
        self.mode = mode
        out.append(ModeChange(mode))
        return out

    def close(self) -> list[ActionOut]:
        """Release any held virtual button on shutdown."""
        out = self._release_held()
        self.touches.clear()
        self._seq = None
        return out
