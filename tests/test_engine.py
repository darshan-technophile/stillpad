"""Synthetic-event unit tests for the Stillpad gesture engine."""

from __future__ import annotations

import unittest
from typing import TypeVar

from stillpad.config import Config
from stillpad.engine import (
    Button,
    Click,
    Engine,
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

A = TypeVar("A")


def down(slot: int, x: float, y: float, t: float, major: float = 0.0) -> TouchDown:
    return TouchDown(slot, slot, x, y, t, major)


def move(slot: int, x: float, y: float, t: float, major: float = 0.0) -> TouchMove:
    return TouchMove(slot, x, y, t, major)


def up(slot: int, t: float) -> TouchUp:
    return TouchUp(slot, t)


def select(actions: list, cls: type[A]) -> list[A]:
    return [a for a in actions if isinstance(a, cls)]


def total(actions: list, cls: type, field_name: str) -> int:
    return sum(getattr(a, field_name) for a in select(actions, cls))


class FractionalAccumulationTests(unittest.TestCase):
    def test_slow_tiny_moves_accumulate_without_loss(self):
        eng = Engine(Config(acceleration=0.0, pointer_scale=0.8))
        events = [down(0, 0, 0, 0.0)]
        for i in range(1, 26):
            events.append(move(0, i * 0.1, 0, i * 0.01))
        events.append(up(0, 0.30))
        actions = eng.handle_many(events)
        self.assertEqual(total(actions, PointerMove, "dx"), 2)
        self.assertAlmostEqual(eng._px_rem, 0.0, places=6)
        self.assertEqual(len(select(actions, Click)), 1)

    def test_negative_fractional_remainder_is_kept(self):
        eng = Engine(Config(acceleration=0.0, pointer_scale=0.8))
        events = [down(0, 0, 0, 0.0)]
        for i in range(1, 26):
            events.append(move(0, -i * 0.1, 0, i * 0.01))
        actions = eng.handle_many(events)
        self.assertEqual(total(actions, PointerMove, "dx"), -2)
        self.assertAlmostEqual(eng._px_rem, 0.0, places=6)

    def test_acceleration_increases_gain_with_speed(self):
        slow = Engine(Config(acceleration=0.6, sensitivity=1.0))
        fast = Engine(Config(acceleration=0.6, sensitivity=1.0))
        slow_actions = slow.handle_many([
            down(0, 0, 0, 0.0), move(0, 100, 0, 1.0), up(0, 1.1),
        ])
        fast_actions = fast.handle_many([
            down(0, 0, 0, 0.0), move(0, 100, 0, 0.01), up(0, 0.05),
        ])
        self.assertGreater(total(fast_actions, PointerMove, "dx"),
                           total(slow_actions, PointerMove, "dx"))
        self.assertGreater(total(slow_actions, PointerMove, "dx"), 0)


class TapAndDragTests(unittest.TestCase):
    def test_small_jitter_tap_clicks_but_real_move_does_not(self):
        eng = Engine()
        jitter = eng.handle_many([
            down(0, 0, 0, 0.0),
            move(0, 3, 2, 0.02),
            move(0, 1, -1, 0.04),
            up(0, 0.06),
        ])
        self.assertEqual(select(jitter, Click), [Click("left")])

        eng2 = Engine()
        moved = eng2.handle_many([
            down(0, 0, 0, 0.0),
            move(0, 60, 0, 0.02),
            move(0, 120, 0, 0.04),
            up(0, 0.06),
        ])
        self.assertEqual(select(moved, Click), [])
        self.assertGreater(total(moved, PointerMove, "dx"), 0)

        eng3 = Engine()
        held = eng3.handle_many([down(0, 0, 0, 0.0), up(0, 0.9)])
        self.assertEqual(select(held, Click), [])

    def test_tap_and_drag_holds_and_releases(self):
        eng = Engine()
        actions = eng.handle_many([
            down(0, 0, 0, 0.0), up(0, 0.05),
            down(0, 0, 0, 0.10),
            move(0, 60, 0, 0.12),
            move(0, 120, 0, 0.14),
            up(0, 0.16),
        ])
        self.assertEqual(select(actions, Click), [Click("left")])
        self.assertEqual(select(actions, Button),
                         [Button("left", True), Button("left", False)])
        self.assertEqual(eng.close(), [])

    def test_double_tap_and_drag_does_not_get_stuck(self):
        eng = Engine()
        actions = eng.handle_many([
            down(0, 0, 0, 0.0), up(0, 0.04),
            down(0, 0, 0, 0.10), up(0, 0.14),
            down(0, 0, 0, 0.20),
            move(0, 60, 0, 0.22),
            up(0, 0.25),
        ])
        self.assertEqual(select(actions, Click), [Click("left"), Click("left")])
        self.assertEqual(select(actions, Button),
                         [Button("left", True), Button("left", False)])
        self.assertEqual(eng.close(), [])

    def test_no_stuck_button_after_mode_switch_mid_drag(self):
        eng = Engine()
        actions = eng.handle_many([
            down(0, 0, 0, 0.0), up(0, 0.05),
            down(0, 0, 0, 0.10),
            move(0, 60, 0, 0.12),
        ])
        self.assertEqual(select(actions, Button), [Button("left", True)])
        switched = eng.set_mode("mouse")
        self.assertEqual(switched, [Button("left", False), ModeChange("mouse")])
        self.assertEqual(eng.close(), [])


class TwoFingerTests(unittest.TestCase):
    def _pair_drag(self, eng: Engine, dx0: float, dy0: float, dx1: float, dy1: float,
                   t0: float = 0.0):
        events = [
            down(0, 0, 0, t0),
            down(1, 100, 0, t0),
            move(0, dx0 / 2, dy0 / 2, t0 + 0.02),
            move(1, 100 + dx0 / 2, dy0 / 2, t0 + 0.02),
            move(0, dx0, dy0, t0 + 0.04),
            move(1, 100 + dx1, dy1, t0 + 0.04),
        ]
        return eng.handle_many(events)

    def test_scroll_direction_natural_on_and_off(self):
        natural = self._pair_drag(Engine(Config(natural_scroll=True)), 0, 40, 0, 40)
        reversed_ = self._pair_drag(Engine(Config(natural_scroll=False)), 0, 40, 0, 40)
        self.assertEqual(total(natural, Scroll, "dy"), 40)
        self.assertEqual(total(reversed_, Scroll, "dy"), -40)
        self.assertEqual(select(natural, Zoom), [])
        self.assertEqual(select(reversed_, Zoom), [])

        h_natural = self._pair_drag(Engine(Config(natural_scroll=True)), 40, 0, 40, 0)
        h_reversed = self._pair_drag(Engine(Config(natural_scroll=False)), 40, 0, 40, 0)
        self.assertEqual(total(h_natural, Scroll, "dx"), -40)
        self.assertEqual(total(h_reversed, Scroll, "dx"), 40)

    def test_resting_second_finger_does_not_hijack_pointer(self):
        eng = Engine()
        actions = eng.handle_many([
            down(0, 0, 0, 0.0),
            move(0, 60, 0, 0.05),
            down(1, 200, 200, 0.10),
            move(0, 100, 0, 0.15),
        ])
        self.assertGreater(total(actions, PointerMove, "dx"), 0)
        self.assertEqual(select(actions, Scroll), [])
        self.assertTrue(eng.touches[1].resting)

        more = eng.handle_many([
            move(1, 230, 200, 0.20),
            move(0, 120, 0, 0.25),
            move(1, 250, 200, 0.25),
            move(0, 140, 0, 0.30),
            move(1, 270, 200, 0.30),
        ])
        self.assertFalse(eng.touches[1].resting)
        self.assertEqual(total(more, Scroll, "dx"), -40)

    def test_late_resting_finger_still_allows_one_finger_tap(self):
        eng = Engine()
        actions = eng.handle_many([
            down(0, 0, 0, 0.0),
            down(1, 200, 200, 0.30),
            up(0, 0.35),
            up(1, 0.36),
        ])
        self.assertTrue(eng.touches.get(1) is None)
        self.assertEqual(select(actions, Click), [Click("left")])

    def test_palm_touch_ignored(self):
        eng = Engine()
        actions = eng.handle_many([
            down(0, 0, 0, 0.0, major=800),
            down(1, 50, 0, 0.01, major=300),
            up(0, 0.04),
            up(1, 0.05),
        ])
        self.assertEqual(select(actions, Click), [Click("left")])

    def test_two_finger_tap_right_click_in_touchpad_mode(self):
        eng = Engine()
        actions = eng.handle_many([
            down(0, 0, 0, 0.0),
            down(1, 100, 0, 0.01),
            move(0, 2, 1, 0.03),
            up(0, 0.05),
            up(1, 0.06),
        ])
        self.assertEqual(select(actions, Click), [Click("right")])

    def test_two_finger_tap_middle_click_in_mouse_mode(self):
        eng = Engine(Config(mode="mouse"))
        actions = eng.handle_many([
            down(0, 0, 0, 0.0),
            down(1, 100, 0, 0.01),
            up(0, 0.05),
            up(1, 0.06),
        ])
        self.assertEqual(select(actions, Click), [Click("middle")])


class PinchTests(unittest.TestCase):
    def test_pinch_zoom_steps_with_cooldown(self):
        eng = Engine()
        actions = eng.handle_many([
            down(0, -100, 0, 0.0),
            down(1, 100, 0, 0.0),
            move(0, -125, 0, 0.02),
            move(1, 125, 0, 0.02),
            move(0, -150, 0, 0.05),
            move(1, 150, 0, 0.05),
            move(0, -175, 0, 0.25),
            move(1, 175, 0, 0.25),
            move(0, -150, 0, 0.28),
            move(1, 150, 0, 0.28),
            move(0, -125, 0, 0.50),
            move(1, 125, 0, 0.50),
        ])
        self.assertEqual(select(actions, Zoom), [Zoom(1), Zoom(1), Zoom(-1)])
        self.assertEqual(select(actions, Scroll), [])

    def test_plain_two_finger_scroll_does_not_trigger_pinch(self):
        eng = Engine()
        actions = self._scroll_pair(eng)
        self.assertEqual(select(actions, Zoom), [])
        self.assertEqual(total(actions, Scroll, "dy"), 60)

    @staticmethod
    def _scroll_pair(eng: Engine):
        return eng.handle_many([
            down(0, -100, 0, 0.0),
            down(1, 100, 0, 0.0),
            move(0, -100, 30, 0.02),
            move(1, 100, 30, 0.02),
            move(0, -100, 60, 0.04),
            move(1, 100, 60, 0.04),
        ])

    def test_pinch_wins_only_when_distance_change_dominates_centroid(self):
        scroll_like = Engine().handle_many([
            down(0, -100, 0, 0.0),
            down(1, 100, 0, 0.0),
            move(0, -90, 10, 0.02),
            move(1, 110, 10, 0.02),
        ])
        self.assertEqual(select(scroll_like, Zoom), [])
        self.assertNotEqual(select(scroll_like, Scroll), [])

        pinch_like = Engine().handle_many([
            down(0, -100, 0, 0.0),
            down(1, 100, 0, 0.0),
            move(0, -140, 10, 0.02),
            move(1, 140, 10, 0.02),
        ])
        self.assertEqual(select(pinch_like, Zoom), [Zoom(1)])
        self.assertEqual(select(pinch_like, Scroll), [])

    def test_pinch_can_be_disabled(self):
        eng = Engine(Config(pinch_enabled=False))
        actions = eng.handle_many([
            down(0, -100, 0, 0.0),
            down(1, 100, 0, 0.0),
            move(0, -140, 0, 0.02),
            move(1, 140, 0, 0.02),
        ])
        self.assertEqual(select(actions, Zoom), [])


class ModeAndSwipeTests(unittest.TestCase):
    def test_three_finger_tap_toggles_both_ways(self):
        eng = Engine()
        to_mouse = eng.handle_many([
            down(0, 0, 0, 0.0), down(1, 100, 0, 0.0), down(2, 200, 0, 0.0),
            up(0, 0.05), up(1, 0.05), up(2, 0.05),
        ])
        self.assertEqual(select(to_mouse, ModeChange), [ModeChange("mouse")])
        self.assertEqual(eng.mode, "mouse")
        to_touchpad = eng.handle_many([
            down(0, 0, 0, 0.2), down(1, 100, 0, 0.2), down(2, 200, 0, 0.2),
            up(0, 0.25), up(1, 0.25), up(2, 0.25),
        ])
        self.assertEqual(select(to_touchpad, ModeChange), [ModeChange("touchpad")])
        self.assertEqual(eng.mode, "touchpad")

    def test_fingers_down_during_mode_switch_do_not_jump(self):
        eng = Engine()
        eng.handle_many([down(0, 0, 0, 0.0), down(1, 100, 0, 0.0), down(2, 200, 0, 0.0)])
        switched = eng.set_mode("mouse")
        self.assertEqual(switched, [ModeChange("mouse")])
        self.assertEqual(eng.touches, {})
        after = eng.handle_many([
            move(0, 200, 100, 0.10),
            move(1, 300, 100, 0.10),
            move(2, 400, 100, 0.10),
            up(0, 0.15), up(1, 0.15), up(2, 0.15),
        ])
        self.assertEqual(select(after, PointerMove), [])
        self.assertEqual(select(after, Scroll), [])
        self.assertEqual(select(after, ModeChange), [])

    def _three_finger_swipe(self, dx: float, dy: float):
        eng = Engine()
        return eng.handle_many([
            down(0, 0, 0, 0.0), down(1, 100, 0, 0.0), down(2, 200, 0, 0.0),
            move(0, dx * 0.3, dy * 0.3, 0.02),
            move(1, 100 + dx * 0.3, dy * 0.3, 0.02),
            move(2, 200 + dx * 0.3, dy * 0.3, 0.02),
            move(0, dx, dy, 0.04),
            move(1, 100 + dx, dy, 0.04),
            move(2, 200 + dx, dy, 0.04),
            move(0, dx * 1.5, dy * 1.5, 0.06),
            move(1, 100 + dx * 1.5, dy * 1.5, 0.06),
            move(2, 200 + dx * 1.5, dy * 1.5, 0.06),
            up(0, 0.08), up(1, 0.08), up(2, 0.08),
        ])

    def test_three_finger_swipes_fire_once_per_gesture(self):
        left = self._three_finger_swipe(-200, 0)
        self.assertEqual(select(left, Click), [Click("side")])
        right = self._three_finger_swipe(200, 0)
        self.assertEqual(select(right, Click), [Click("extra")])
        up = self._three_finger_swipe(0, -200)
        self.assertEqual(select(up, KeyCombo), [KeyCombo(("super",))])
        down = self._three_finger_swipe(0, 200)
        self.assertEqual(select(down, KeyCombo), [KeyCombo(("super", "d"))])

    def test_custom_action_strings(self):
        cfg = Config(actions={
            "overview": "ctrl+super",
            "show_desktop": "button:middle",
            "back": "none",
            "forward": "super+d",
        })
        up_actions = Engine(cfg).handle_many([
            down(0, 0, 0, 0.0), down(1, 100, 0, 0.0), down(2, 200, 0, 0.0),
            move(0, 0, -200, 0.02),
            move(1, 100, -200, 0.02),
            move(2, 200, -200, 0.02),
            up(0, 0.04), up(1, 0.04), up(2, 0.04),
        ])
        self.assertEqual(select(up_actions, KeyCombo), [KeyCombo(("ctrl", "super"))])
        left_actions = Engine(cfg).handle_many([
            down(0, 0, 0, 0.0), down(1, 100, 0, 0.0), down(2, 200, 0, 0.0),
            move(0, -200, 0, 0.02),
            move(1, -100, 0, 0.02),
            move(2, 0, 0, 0.02),
            up(0, 0.04), up(1, 0.04), up(2, 0.04),
        ])
        self.assertEqual(select(left_actions, Click), [])
        right_actions = Engine(cfg).handle_many([
            down(0, 0, 0, 0.0), down(1, 100, 0, 0.0), down(2, 200, 0, 0.0),
            move(0, 200, 0, 0.02),
            move(1, 300, 0, 0.02),
            move(2, 400, 0, 0.02),
            up(0, 0.04), up(1, 0.04), up(2, 0.04),
        ])
        self.assertEqual(select(right_actions, KeyCombo), [KeyCombo(("super", "d"))])
        down_actions = Engine(cfg).handle_many([
            down(0, 0, 0, 0.0), down(1, 100, 0, 0.0), down(2, 200, 0, 0.0),
            move(0, 0, 200, 0.02),
            move(1, 100, 200, 0.02),
            move(2, 200, 200, 0.02),
            up(0, 0.04), up(1, 0.04), up(2, 0.04),
        ])
        self.assertEqual(select(down_actions, Click), [Click("middle")])


class MouseModeTests(unittest.TestCase):
    def test_physical_passthrough_and_no_kernel_wheel_double_count(self):
        eng = Engine(Config(mode="mouse"))
        actions = eng.handle_many([
            PhysicalRel(7, -3, 0.01),
            PhysicalButton("left", True, 0.02),
            PhysicalButton("right", True, 0.03),
            PhysicalButton("left", False, 0.04),
            PhysicalButton("right", False, 0.05),
            WheelEvent(0, 120, 0.06),
            WheelEvent(120, 0, 0.07),
        ])
        self.assertEqual(select(actions, PointerMove), [PointerMove(7, -3)])
        self.assertEqual(select(actions, Button), [
            Button("left", True), Button("right", True),
            Button("left", False), Button("right", False),
        ])
        self.assertEqual(select(actions, Click), [])
        self.assertEqual(select(actions, Scroll), [])

        tp = Engine(Config(mode="touchpad"))
        tp_actions = tp.handle_many([
            PhysicalRel(50, 50, 0.01), WheelEvent(0, 120, 0.02),
            PhysicalButton("left", True, 0.03), PhysicalButton("left", False, 0.04),
        ])
        self.assertEqual(select(tp_actions, PointerMove), [])
        self.assertEqual(select(tp_actions, Scroll), [])
        self.assertEqual(select(tp_actions, Click), [])
        self.assertEqual(select(tp_actions, Button),
                         [Button("left", True), Button("left", False)])

    def test_one_finger_scroll_in_mouse_mode(self):
        natural = Engine(Config(mode="mouse", natural_scroll=True))
        actions = natural.handle_many([
            down(0, 0, 0, 0.0),
            move(0, 0, 30, 0.02),
            move(0, 40, 30, 0.04),
        ])
        self.assertEqual(
            select(actions, Scroll),
            [Scroll(0, 30), Scroll(-40, 0)],
        )
        self.assertEqual(select(actions, PointerMove), [])

        reversed_ = Engine(Config(mode="mouse", natural_scroll=False))
        actions2 = reversed_.handle_many([
            down(0, 0, 0, 0.0),
            move(0, 0, 30, 0.02),
            move(0, 40, 30, 0.04),
        ])
        self.assertEqual(
            select(actions2, Scroll),
            [Scroll(0, -30), Scroll(40, 0)],
        )

    def test_mouse_mode_two_finger_horizontal_swipe_back_forward(self):
        for dx, expected in ((-200, Click("side")), (200, Click("extra"))):
            with self.subTest(dx=dx):
                eng = Engine(Config(mode="mouse"))
                actions = eng.handle_many([
                    down(0, 0, 0, 0.0), down(1, 100, 0, 0.0),
                    move(0, dx, 0, 0.02),
                    move(1, 100 + dx, 0, 0.02),
                    move(0, dx * 1.5, 0, 0.04),
                    move(1, 100 + dx * 1.5, 0, 0.04),
                    up(0, 0.06), up(1, 0.06),
                ])
                self.assertEqual(select(actions, Click), [expected])

    def test_mouse_mode_three_finger_vertical_swipes(self):
        for dy, expected in ((-200, KeyCombo(("super",))), (200, KeyCombo(("super", "d")))):
            with self.subTest(dy=dy):
                eng = Engine(Config(mode="mouse"))
                actions = eng.handle_many([
                    down(0, 0, 0, 0.0), down(1, 100, 0, 0.0), down(2, 200, 0, 0.0),
                    move(0, 0, dy, 0.02),
                    move(1, 100, dy, 0.02),
                    move(2, 200, dy, 0.02),
                    up(0, 0.04), up(1, 0.04), up(2, 0.04),
                ])
                self.assertEqual(select(actions, KeyCombo), [expected])


class MiscTests(unittest.TestCase):
    def test_click_by_touch_side(self):
        on = Engine(Config(click_by_touch_side=True, right_side_fraction=0.65))
        left = on.handle_many([
            down(0, -500, 0, 0.0), PhysicalButton("left", True, 0.01),
            PhysicalButton("left", False, 0.02), up(0, 0.03),
        ])
        right = on.handle_many([
            down(0, 800, 0, 0.04), PhysicalButton("left", True, 0.05),
            PhysicalButton("left", False, 0.06), up(0, 0.07),
        ])
        self.assertEqual(select(left, Button),
                         [Button("left", True), Button("left", False)])
        self.assertEqual(select(right, Button),
                         [Button("right", True), Button("right", False)])
        self.assertEqual(
            select(on.handle_many([
                PhysicalButton("right", True, 0.08),
                PhysicalButton("right", False, 0.09),
            ]), Button),
            [Button("right", True), Button("right", False)],
        )

        off = Engine(Config(click_by_touch_side=False))
        self.assertEqual(
            select(off.handle_many([
                down(0, 800, 0, 0.0), PhysicalButton("left", True, 0.01),
                PhysicalButton("left", False, 0.02),
            ]), Button),
            [Button("left", True), Button("left", False)],
        )

    def test_physical_drag_holds_and_releases(self):
        eng = Engine()
        actions = eng.handle_many([
            PhysicalButton("left", True, 0.0),
            down(0, 0, 0, 0.01),
            move(0, 80, 20, 0.03),
            move(0, 160, 40, 0.05),
            up(0, 0.06),
            PhysicalButton("left", False, 0.07),
        ])
        self.assertEqual(select(actions, Button),
                         [Button("left", True), Button("left", False)])
        self.assertEqual(select(actions, Click), [])
        self.assertGreater(total(actions, PointerMove, "dx"), 0)
        self.assertEqual(eng.close(), [])

    def test_right_side_press_releases_right_even_if_touch_moves_or_lifts(self):
        eng = Engine(Config(click_by_touch_side=True, right_side_fraction=0.65))
        actions = eng.handle_many([
            down(0, 800, 0, 0.0),
            PhysicalButton("left", True, 0.01),
            move(0, -900, 0, 0.03),
            up(0, 0.04),
            PhysicalButton("left", False, 0.05),
        ])
        self.assertEqual(select(actions, Button),
                         [Button("right", True), Button("right", False)])
        self.assertEqual(select(actions, Click), [])

    def test_no_stuck_physical_button_on_mode_switch_and_close(self):
        eng = Engine()
        eng.handle_many([PhysicalButton("left", True, 0.0)])
        switched = eng.set_mode("mouse")
        self.assertEqual(switched, [Button("left", False), ModeChange("mouse")])
        self.assertEqual(eng.handle_many([PhysicalButton("left", False, 0.01)]), [])
        self.assertEqual(eng.close(), [])

        eng.handle_many([PhysicalButton("right", True, 0.02)])
        self.assertEqual(eng.close(), [Button("right", False)])
        self.assertEqual(eng.close(), [])

    def test_invert_x_and_invert_y(self):
        eng = Engine(Config(invert_x=True, invert_y=True, acceleration=0.0))
        actions = eng.handle_many([down(0, 0, 0, 0.0), move(0, 100, 50, 0.02)])
        self.assertEqual(select(actions, PointerMove), [PointerMove(-80, -40)])

        swipes = Engine(Config(invert_y=True))
        up_screen = swipes.handle_many([
            down(0, 0, 0, 0.0), down(1, 100, 0, 0.0), down(2, 200, 0, 0.0),
            move(0, 0, -200, 0.02),
            move(1, 100, -200, 0.02),
            move(2, 200, -200, 0.02),
            up(0, 0.04), up(1, 0.04), up(2, 0.04),
        ])
        self.assertEqual(select(up_screen, KeyCombo), [KeyCombo(("super", "d"))])


if __name__ == "__main__":
    unittest.main()


class OrientationAndToggleTests(unittest.TestCase):
    def test_horizontal_left_rotates_pointer(self):
        eng = Engine(Config(orientation="left", acceleration=0.0))
        actions = eng.handle_many([
            down(0, 0, 0, 0.0), move(0, 100, 0, 0.05), up(0, 0.1),
        ])
        # Surface +x becomes screen -y when top points left.
        self.assertEqual(total(actions, PointerMove, "dx"), 0)
        self.assertLess(total(actions, PointerMove, "dy"), 0)

    def test_horizontal_right_rotates_pointer(self):
        eng = Engine(Config(orientation="right", acceleration=0.0))
        actions = eng.handle_many([
            down(0, 0, 0, 0.0), move(0, 100, 0, 0.05), up(0, 0.1),
        ])
        self.assertEqual(total(actions, PointerMove, "dx"), 0)
        self.assertGreater(total(actions, PointerMove, "dy"), 0)

    def test_tap_toggle_off(self):
        eng = Engine(Config(tap_enabled=False))
        actions = eng.handle_many([down(0, 0, 0, 0.0), up(0, 0.1)])
        self.assertEqual(select(actions, Click), [])

    def test_three_finger_tap_toggle_off_keeps_mode(self):
        eng = Engine(Config(three_finger_tap_enabled=False))
        actions = eng.handle_many([
            down(0, -100, 0, 0.0), down(1, 0, 0, 0.0), down(2, 100, 0, 0.0),
            up(0, 0.1), up(1, 0.1), up(2, 0.1),
        ])
        self.assertEqual(select(actions, ModeChange), [])
        self.assertEqual(eng.mode, "touchpad")

    def test_scroll_toggle_off(self):
        eng = Engine(Config(mode="mouse", scroll_enabled=False))
        actions = eng.handle_many([
            down(0, 0, 0, 0.0), move(0, 0, 100, 0.05), up(0, 0.1),
        ])
        self.assertEqual(select(actions, Scroll), [])

    def test_pinch_zoom_in_mouse_mode(self):
        eng = Engine(Config(mode="mouse"))
        actions = eng.handle_many([
            down(0, -100, 0, 0.0),
            down(1, 100, 0, 0.0),
            move(0, -140, 0, 0.02),
            move(1, 140, 0, 0.02),
        ])
        self.assertEqual(select(actions, Zoom), [Zoom(1)])

    def test_set_config_reloads_live(self):
        eng = Engine(Config(sensitivity=1.0, acceleration=0.0))
        eng.set_config(Config(sensitivity=2.0, acceleration=0.0))
        actions = eng.handle_many([
            down(0, 0, 0, 0.0), move(0, 100, 0, 0.05), up(0, 0.1),
        ])
        self.assertEqual(total(actions, PointerMove, "dx"), 160)
