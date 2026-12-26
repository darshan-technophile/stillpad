"""Unit tests for the evdev-independent normalizer logic."""

from __future__ import annotations

import unittest
from dataclasses import dataclass
from types import SimpleNamespace

from stillpad.config import Config
from stillpad.device import Normalizer, VirtualMouse, _cap_codes
from stillpad.engine import Engine, Scroll, TouchDown, TouchMove

ECODES = SimpleNamespace(
    EV_SYN=0, SYN_REPORT=0,
    EV_ABS=3, ABS_MT_SLOT=47, ABS_MT_TRACKING_ID=57,
    ABS_MT_POSITION_X=53, ABS_MT_POSITION_Y=54, ABS_MT_TOUCH_MAJOR=48,
    EV_REL=2, REL_X=0, REL_Y=1, REL_WHEEL=8, REL_HWHEEL=6,
    REL_WHEEL_HI_RES=112, REL_HWHEEL_HI_RES=111,
    EV_KEY=1, BTN_LEFT=0x110, BTN_RIGHT=0x111, BTN_MIDDLE=0x112,
    BTN_SIDE=0x113, BTN_EXTRA=0x114,
    KEY_LEFTMETA=125, KEY_LEFTCTRL=29, KEY_LEFTALT=56, KEY_LEFTSHIFT=42,
    KEY_D=32,
)


@dataclass(frozen=True)
class RawEvent:
    type: int
    code: int
    value: int
    sec: float = 0.0

    def timestamp(self) -> float:
        return self.sec


def syn(t: float) -> RawEvent:
    return RawEvent(ECODES.EV_SYN, ECODES.SYN_REPORT, 0, t)


def slot(n: int, t: float) -> RawEvent:
    return RawEvent(ECODES.EV_ABS, ECODES.ABS_MT_SLOT, n, t)


def tid(value: int, t: float) -> RawEvent:
    return RawEvent(ECODES.EV_ABS, ECODES.ABS_MT_TRACKING_ID, value, t)


def pos_x(value: int, t: float) -> RawEvent:
    return RawEvent(ECODES.EV_ABS, ECODES.ABS_MT_POSITION_X, value, t)


def pos_y(value: int, t: float) -> RawEvent:
    return RawEvent(ECODES.EV_ABS, ECODES.ABS_MT_POSITION_Y, value, t)


def major(value: int, t: float) -> RawEvent:
    return RawEvent(ECODES.EV_ABS, ECODES.ABS_MT_TOUCH_MAJOR, value, t)


def two_down_frame(t: float) -> list[RawEvent]:
    return [
        slot(0, t), tid(1, t), pos_x(0, t), pos_y(0, t), major(300, t),
        slot(1, t), tid(2, t), pos_x(100, t), pos_y(0, t), major(300, t),
        syn(t),
    ]


class NormalizerTests(unittest.TestCase):
    def test_two_finger_frame_moving_one_touch_flushes_other(self):
        norm = Normalizer(ECODES)
        down = norm.feed_many(two_down_frame(0.0))
        self.assertEqual(down, [TouchDown(0, 1, 0.0, 0.0, 0.0, 300.0),
                                TouchDown(1, 2, 100.0, 0.0, 0.0, 300.0)])
        moved = norm.feed_many([slot(0, 0.02), pos_y(30, 0.02), syn(0.02)])
        self.assertEqual(moved, [
            TouchMove(0, 0.0, 30.0, 0.02, 300.0),
            TouchMove(1, 100.0, 0.0, 0.02, 300.0),
        ])
        self.assertEqual(norm.feed_many([syn(0.04)]), [])

    def test_two_finger_frame_both_moving_does_not_add_extra(self):
        norm = Normalizer(ECODES)
        norm.feed_many(two_down_frame(0.0))
        moved = norm.feed_many([
            slot(0, 0.02), pos_y(10, 0.02),
            slot(1, 0.02), pos_y(10, 0.02),
            syn(0.02),
        ])
        self.assertEqual(moved, [
            TouchMove(0, 0.0, 10.0, 0.02, 300.0),
            TouchMove(1, 100.0, 10.0, 0.02, 300.0),
        ])

    def test_single_active_touch_moving_is_not_duplicated(self):
        norm = Normalizer(ECODES)
        norm.feed_many([slot(0, 0.0), tid(1, 0.0), pos_x(0, 0.0), pos_y(0, 0.0), syn(0.0)])
        moved = norm.feed_many([slot(0, 0.02), pos_y(20, 0.02), syn(0.02)])
        self.assertEqual(moved, [TouchMove(0, 0.0, 20.0, 0.02, 0.0)])

    def test_flush_prevents_two_finger_scroll_stall_and_jump(self):
        norm = Normalizer(ECODES)
        eng = Engine(Config(natural_scroll=True))
        eng.handle_many(norm.feed_many(two_down_frame(0.0)))
        scrolls: list[Scroll] = []
        for i, y in enumerate((20, 40, 60), start=1):
            raw = [slot(0, i * 0.02), pos_y(y, i * 0.02), syn(i * 0.02)]
            actions = eng.handle_many(norm.feed_many(raw))
            frame_scroll = [a for a in actions if isinstance(a, Scroll)]
            self.assertEqual(frame_scroll, [Scroll(0, 10)])
            scrolls.extend(frame_scroll)
        self.assertEqual(len(scrolls), 3)
        self.assertEqual(sum(s.dy for s in scrolls), 30)


if __name__ == "__main__":
    unittest.main()


class FakeUI:
    def __init__(self):
        self.writes = []
    def write(self, etype, code, value):
        self.writes.append((etype, code, value))
    def syn(self):
        self.writes.append(("SYN",))
    def close(self):
        pass


class CapabilityAndScrollTests(unittest.TestCase):
    def test_cap_codes_handles_absinfo_tuples(self):
        # Real python-evdev: EV_ABS entries are (code, AbsInfo) tuples.
        class Dev:
            def capabilities(self, absinfo=True):
                if absinfo:
                    return {ECODES.EV_ABS: [(53, object()), (54, object())],
                            ECODES.EV_REL: [0, 1]}
                return {ECODES.EV_ABS: [53, 54], ECODES.EV_REL: [0, 1]}
        self.assertEqual(_cap_codes(Dev(), ECODES.EV_ABS), [53, 54])
        self.assertEqual(_cap_codes(Dev(), ECODES.EV_REL), [0, 1])

    def test_scroll_sign_is_wheel_signed(self):
        # Engine natural scroll: finger down -> Scroll(dy>0) -> wheel up (+).
        ui = FakeUI()
        vm = VirtualMouse(Config(), ui=ui, ecodes=ECODES)
        vm.emit([Scroll(0, 30)])
        self.assertIn((ECODES.EV_REL, ECODES.REL_WHEEL_HI_RES, 30), ui.writes)
        ui2 = FakeUI()
        vm2 = VirtualMouse(Config(), ui=ui2, ecodes=ECODES)
        vm2.emit([Scroll(-40, 0)])
        self.assertIn((ECODES.EV_REL, ECODES.REL_HWHEEL_HI_RES, -40), ui2.writes)


class FindDeviceTests(unittest.TestCase):
    def _find(self, devices):
        import sys
        from unittest.mock import patch
        import stillpad.device as device_mod

        class FakeDev:
            def __init__(self, path):
                spec = devices[path]
                self.name = spec["name"]
                self.info = SimpleNamespace(vendor=spec.get("vendor", 0),
                                            product=spec.get("product", 0))
                self._caps = spec["caps"]
                self.closed = False
            def capabilities(self, absinfo=True):
                return self._caps
            def close(self):
                self.closed = True

        fake_evdev = SimpleNamespace(ecodes=ECODES, InputDevice=FakeDev)
        with patch.dict(sys.modules, {"evdev": fake_evdev}), \
             patch.object(device_mod.glob, "glob", return_value=sorted(devices)):
            return device_mod.find_device()

    def test_renamed_magic_mouse_matches_by_vendor(self):
        mt_rel = {ECODES.EV_ABS: [(53, object())], ECODES.EV_REL: [0, 1]}
        dev = self._find({
            "/dev/input/event3": {"name": "Keyboard", "caps": {ECODES.EV_KEY: [30]}},
            "/dev/input/event9": {"name": "System Administrator’s Mouse",
                                  "vendor": 0x05AC, "product": 0x0269, "caps": mt_rel},
        })
        self.assertEqual(dev.name, "System Administrator’s Mouse")

    def test_trackpad_without_relative_axes_is_skipped(self):
        from stillpad.device import DeviceError
        with self.assertRaises(DeviceError):
            self._find({
                "/dev/input/event5": {"name": "Magic Trackpad", "vendor": 0x05AC,
                                      "caps": {ECODES.EV_ABS: [53], ECODES.EV_REL: []}},
            })
