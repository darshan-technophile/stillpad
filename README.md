<p align="center">
  <img src="packaging/stillpad.svg" width="120" alt="Stillpad icon">
</p>

<h1 align="center">Stillpad</h1>

<p align="center"><b>Use your Apple Magic Mouse as a touchpad on Linux.</b></p>

<p align="center">
  <a href="https://github.com/darshan-technophile/stillpad">github.com/darshan-technophile/stillpad</a>
</p>

Stillpad is a free, open-source **Apple Magic Mouse driver / gesture app
for Linux** (Ubuntu, Zorin, Debian, Fedora, Arch — Wayland and X11). Keep
the Magic Mouse **stationary** and slide a finger on its touch surface to
move the pointer, like a trackpad — or flip it **sideways** for a wider
swipe. In stock mouse mode it adds the gestures Linux normally misses:
smooth scrolling, pinch-to-zoom, two/three-finger taps and swipes,
back/forward and overview.

The whole top shell of a Magic Mouse is a multitouch surface; macOS only
uses it for scrolling. Stillpad unlocks all of it on Linux.

## Screenshots

| Settings | Tray menu |
| --- | --- |
| ![Stillpad settings GUI](docs/screenshots/settings.svg) | ![Stillpad tray menu](docs/screenshots/tray-menu.svg) |

| Gestures help | Horizontal mode |
| --- | --- |
| ![Stillpad gestures help](docs/screenshots/gestures-help.svg) | ![Stillpad horizontal mode](docs/screenshots/horizontal-mode.svg) |

## Features

- **Touchpad mode** — stationary mouse, finger controls the pointer
- **Mouse (stock) mode** — normal movement/clicks + touch gestures
- **Horizontal orientation** — use the mouse sideways, trackpad-style
- Pinch zoom, tap-to-click, tap-and-drag, two/three-finger taps & swipes
- GTK settings GUI + system tray icon, start-at-login, help menu
- Per-gesture toggles, sensitivity/scroll/acceleration sliders, live apply
- All Magic Mouse generations the kernel supports; renamed mice detected
- Pure Python + evdev/uinput, no compositor plugins, works on Wayland/X11

How it works: the kernel `hid-magicmouse` driver already exposes
multitouch through evdev. Stillpad grabs the physical device, translates
events in a pure Python gesture engine, and emits pointer/scroll/button
events through a `uinput` virtual mouse.

## Gestures

### Touchpad mode (default; mouse held stationary)

| Gesture | Action |
| --- | --- |
| 1-finger move | Move pointer |
| 1-finger tap | Left click |
| Tap, then touch and move quickly (tap-and-drag) | Hold left button, release on lift |
| Physical button press / hold / release | Button down / held while moving / up (physical click-and-drag) |
| Physical left press with a finger on the right side | Right button (mapped on press, released on physical release even if the finger moves or lifts; `click_by_touch_side`) |
| Physical BTN_RIGHT / BTN_MIDDLE | Right / middle button |
| 2-finger move | Smooth hi-res scroll (`natural_scroll`) |
| 2-finger tap | Right click |
| 2-finger pinch in / out | Ctrl+scroll zoom step (`pinch_enabled`) |
| 3-finger tap | Switch to mouse mode |
| 3-finger swipe left / right | Back / forward (`BTN_SIDE` / `BTN_EXTRA`) |
| 3-finger swipe up | Overview (`super`) |
| 3-finger swipe down | Show desktop (`super+d`) |

### Mouse mode (normal mouse movement + touch gestures)

| Gesture | Action |
| --- | --- |
| Physical move / button press / hold / release | Unchanged passthrough |
| 1-finger vertical / horizontal swipe | Scroll (`natural_scroll`, replaces kernel scroll emulation) |
| 2-finger tap | Middle click |
| 2-finger swipe left / right | Back / forward |
| 2-finger pinch in / out | Ctrl+scroll zoom step |
| 3-finger tap | Switch to touchpad mode |
| 3-finger swipe up | Overview (`super`) |
| 3-finger swipe down | Show desktop (`super+d`) |

Swipe actions, hold durations and distances are configurable in `[actions]`
(`overview`, `show_desktop`, `back`, `forward`): key combos such as `"super"` or
`"ctrl+super"`, mouse buttons such as `"button:side"`, or `"none"`.

Mode can also be switched from the shell with `stillpad toggle`,
`stillpad mode touchpad`, or `stillpad mode mouse`. A mode switch releases any
held button, clears touch tracking so fingers still down do not jump the
pointer, and optionally calls `notify-send` (`notify`).

### Resting-finger and palm rules

- A touch whose `ABS_MT_TOUCH_MAJOR` exceeds `palm_threshold` (default `700`,
  `ignore_palm = true`) is ignored entirely. This value is deliberately
  conservative: `ABS_MT_TOUCH_MAJOR` ranges 0..1020 and fingertip values have
  not been measured on real hardware here. Tune it with `--debug`.
- A second touch that lands more than `resting_window` (`0.15` s) after the
  first, or while the first has already moved more than `tap_distance` (`25`),
  is marked resting. It does not turn one-finger pointer movement into scroll.
  It stops being resting once it moves more than `resting_motion` (`15` units).
- Two-finger scroll requires both active touches to report movement in the same
  evdev SYN frame; the normalizer emits a same-position `TouchMove` for the
  stationary touch when only one of the two moves, so scroll stays smooth.

### Pinch vs. two-finger scroll

Within a two-finger frame the engine compares the change in distance between
the two fingers (`pinch_acc`) against accumulated centroid movement
(`pinch_cmove_acc`). Pinch is treated as dominant while
`abs(pinch_acc) >= pinch_dominance * max(pinch_cmove_acc, 1e-6)`
(`pinch_dominance = 1.5`). When dominant and `abs(pinch_acc)` reaches
`pinch_threshold` (`45`), one `Zoom` step (Ctrl+wheel notch) is emitted,
subject to `pinch_cooldown` (`0.20` s). If dominance is never reached, pinch is
suppressed for the rest of that gesture and the pair scrolls normally; a plain
two-finger scroll therefore never triggers zoom.

## Settings GUI

`stillpad gui` (or the Stillpad app in your launcher) switches between
touchpad and mouse (stock) mode, starts/stops the daemon, restores stock
kernel scroll, and edits sensitivity, scroll speed, acceleration,
orientation (normal / horizontal left / horizontal right for a sideways
mouse) and per-gesture toggles. Changes save to the config file and apply
to the running daemon immediately. Needs GTK 3 bindings
(`python3-gi gir1.2-gtk-3.0` on Debian/Ubuntu/Zorin).

Stillpad is also a tray app: the GUI shows a system-tray icon (mode
switch, start/stop, restore stock scroll, autostart, settings) and
closing the window hides it to the tray. `stillpad tray` runs just the
icon. **Start at login** (in Settings → Startup, or the tray menu)
enables the systemd user service and adds a tray autostart entry.
Tray support uses Ayatana AppIndicator when available
(`gir1.2-ayatanaappindicator3-0.1`), with a StatusIcon fallback.

## Install

Requires Python 3.8+ (no `tomllib` needed on older Pythons — a built-in
fallback config parser is used) and the distro `python3-evdev` package.

Order matters.

1. Turn off the kernel's own scroll/3-button emulation, otherwise scrolling
   double-fires. Create `/etc/modprobe.d/hid-magicmouse.conf`:

       options hid-magicmouse emulate_scroll_wheel=0 emulate_3button=0 report_touches=1

   (`./install.sh` prints this block and offers to write it with sudo after a
   `y/N` prompt.)

2. Reconnect the Magic Mouse or reboot so the module options take effect.

3. Grant non-root access to `/dev/input` and `/dev/uinput`. Create
   `/etc/udev/rules.d/99-stillpad.rules`:

       KERNEL=="uinput", GROUP="input", MODE="0660"
       SUBSYSTEM=="input", ATTRS{name}=="*Mouse*", GROUP="input", MODE="0660"

   Then add yourself to the `input` group and log out/in (or reboot):

       sudo usermod -aG input "$USER"

4. Install the user-level package. From this directory:

       ./install.sh --dry-run    # inspect everything first, changes nothing
       ./install.sh

   The installer detects `apt`/`dnf`/`pacman` and shows the exact `sudo`
   command for `python3-evdev` (apt/dnf) or `python-evdev` (pacman); it does
   not run sudo for packages. It copies the package to
   `~/.local/lib/stillpad`, writes the `~/.local/bin/stillpad` launcher
   (which sets `PYTHONPATH`), writes `~/.config/stillpad/config.toml` only if
   none exists (never overwrites), and installs
   `~/.config/systemd/user/stillpad.service`. A user-level file/launcher layout
   is used so no virtualenv or pip build is needed: the core is stdlib-only and
   the distribution's `python-evdev` package supplies the C extension.
   The installer does **not** enable the service.

5. Check the environment:

       stillpad doctor

   Doctor reports whether `python-evdev` imports, whether a Magic Mouse with
   `ABS_MT_POSITION_X` is present, whether `/dev/uinput` is writable, and
   prints the required modprobe/udev configuration. It cannot read live kernel
   module parameters: if scrolling double-fires, step 1 is not active yet.

6. Run interactively in debug mode first to verify axis signs and gestures:

       stillpad run --debug

   `--debug` prints every normalized input event (`[ev ]`) and every emitted
   action (`[act]`), which is how to confirm directions on real hardware.

7. Only after step 6 looks right, enable the systemd user service:

       systemctl --user daemon-reload
       systemctl --user enable --now stillpad.service

`./uninstall.sh` removes the package, launcher and user service, and keeps
`~/.config/stillpad`; pass `--purge` to remove the config too. Files written
under `/etc` are never removed automatically.

## Configuration

Config path: `~/.config/stillpad/config.toml` (or `$XDG_CONFIG_HOME/stillpad/config.toml`).
Print effective config with `stillpad config`. Unknown keys warn instead of
failing; invalid values raise a clear error.

| Key | Default | Meaning |
| --- | --- | --- |
| `mode` | `"touchpad"` | Initial mode (`"touchpad"` or `"mouse"`) |
| `device` | `""` | Optional `/dev/input/eventN` override; `""` auto-detects "Magic Mouse" with `ABS_MT_POSITION_X` |
| `grab` | `true` | `evdev.InputDevice.grab()` so the compositor does not double-process; always ungrabbed on exit |
| `invert_x` | `false` | Flip X axis of touch movement and swipes |
| `invert_y` | `false` | Flip Y axis of touch movement and swipes (not hardware-verified) |
| `natural_scroll` | `true` | Natural scroll direction |
| `sensitivity` | `1.0` | Overall pointer gain multiplier |
| `acceleration` | `0.6` | Extra gain as a function of speed (0 disables acceleration) |
| `pointer_scale` | `0.8` | Base pointer units per touch unit |
| `scroll_scale` | `1.0` | Hi-res wheel units per touch unit |
| `tap_distance` | `25.0` | Max touch displacement (units) for a tap |
| `tap_timeout` | `0.4` | Max duration (s) for a tap |
| `drag_time` | `0.30` | Window (s) after a tap to start tap-and-drag |
| `palm_threshold` | `700.0` | Ignore touches with `ABS_MT_TOUCH_MAJOR` above this (`0` disables) |
| `ignore_palm` | `true` | Enable palm filtering |
| `resting_motion` | `15.0` | Movement (units) that wakes a resting touch |
| `resting_window` | `0.15` | Second touch landing later than this after the first is resting |
| `pinch_enabled` | `true` | Enable pinch zoom |
| `pinch_threshold` | `45.0` | Accumulated distance change (units) per zoom step |
| `pinch_cooldown` | `0.20` | Minimum seconds between zoom steps |
| `pinch_dominance` | `1.5` | Required ratio of distance change to centroid motion for pinch to win |
| `click_by_touch_side` | `true` | Physical left click becomes right when a finger is on the right side (touchpad mode) |
| `right_side_fraction` | `0.65` | Fraction across the X range where right-side clicks begin |
| `swipe_distance` | `130.0` | Centroid travel (units) to arm a 3-finger (or mouse-mode 2-finger) swipe |
| `notify` | `true` | Best-effort `notify-send` on mode switch |
| `orientation` | `"normal"` | `"normal"`, `"left"` or `"right"` — use the mouse horizontally, top pointing left/right |
| `tap_enabled` | `true` | 1-finger tap to click (+ tap-and-drag) |
| `two_finger_tap_enabled` | `true` | 2-finger tap (right / middle click) |
| `three_finger_tap_enabled` | `true` | 3-finger tap switches mode |
| `swipe_enabled` | `true` | 2/3-finger swipes |
| `scroll_enabled` | `true` | Scroll gestures |
| `debug` | `false` | Print normalized events and actions |
| `actions.overview` | `"super"` | 3-finger swipe up |
| `actions.show_desktop` | `"super+d"` | 3-finger swipe down |
| `actions.back` | `"button:side"` | Horizontal swipe left |
| `actions.forward` | `"button:extra"` | Horizontal swipe right |

### Sensitivity, acceleration and full-swipe math

The touch surface reports `ABS_MT_POSITION_X` in about `-1100..1258`
(2358 units) and `ABS_MT_POSITION_Y` in about `-1589..2047` (3636 units).
Pointer gain per event is:

    gain = sensitivity * pointer_scale * (1 + acceleration * min(speed / 1000, 2))

where `speed` is touch units/second; with defaults `sensitivity = 1.0`,
`pointer_scale = 0.8`, `acceleration = 0.6`, gain ranges from `0.8` (slow)
up to `0.8 * (1 + 0.6 * 2) = 1.76` (2000+ units/s). A full-width X swipe
therefore produces roughly `2358 * 0.8 = 1886` px when slow and
`2358 * 1.76 = 4150` px when fast — about one crossing of a 1920 px-wide
1080p screen at moderate speed. A full-height Y swipe gives about
`3636 * 0.8 = 2909` to `3636 * 1.76 = 6399` px. Set `acceleration = 0` for
a constant `0.8` gain. Sub-unit deltas are accumulated across events, so slow
movements lose nothing to integer truncation.

Scroll uses hi-res wheel events with 120 units per wheel notch; with
`scroll_scale = 1.0`, 120 touch units of two-finger centroid travel equals one
notch. Mouse-mode one-finger scroll uses the same scale.

### Axis-flip and natural-scroll troubleshooting

Run `stillpad run --debug`, slide one finger right and down, and read the
pairs of `[ev ] TouchMove ... x=... y=...` and `[act] PointerMove(dx=..., dy=...)`:

- If horizontal pointer movement is opposite to your finger, set
  `invert_x = true`; if vertical is opposite, set `invert_y = true`.
  Note that `invert_y` also flips the up/down direction of vertical swipes.
- If two-finger (or mouse-mode one-finger) scroll feels backwards, flip
  `natural_scroll`.
- If scroll double-fires, the hid-magicmouse module options are not active
  yet (see Install steps 1-2).
- If a light touch is ignored, lower `palm_threshold` based on the `major=`
  values shown in `--debug`.

## Recovery: pointer dead / crashed

Stillpad grabs `/dev/input/eventN`; while grabbed, the compositor does not
see that device. On SIGINT, SIGTERM, SIGHUP or an exception,
`DeviceSession.__exit__` always calls `ungrab()` and `VirtualMouse.close()`
releases all virtual buttons, so the mouse returns to normal. A `SIGKILL` or
hard crash also releases the grab when the kernel closes the file descriptor.

If the pointer seems dead or a button is stuck:

- Switch to another TTY with `Ctrl+Alt+F3` (log in) and run
  `pkill -f 'stillpad run'` or `systemctl --user restart stillpad.service`.
- If a USB keyboard is available, `Alt+SysRq+F` can kill the stuck process.
- Check status/control with `stillpad status`, `stillpad toggle`,
  `stillpad mode mouse`. These talk to the daemon over a Unix socket in
  `$XDG_RUNTIME_DIR/stillpad.sock` (fallback `/tmp/stillpad-<uid>.sock`) and
  report a clear error if the daemon is not running.
- If the compositor fights the grab, run once with `stillpad run --no-grab`
  to diagnose (expect double-processing while ungrabbed).

## Wayland / X11

Stillpad reads evdev and writes a standard uinput virtual mouse, so it works
on both X11 and Wayland compositors without compositor-specific configuration;
only `/dev/input` and `/dev/uinput` access (the `input` group) is required.

## Magic Mouse USB-C (2024) caveat

The USB-C Magic Mouse (`0x0323`) needs kernel 6.16+ for `hid-magicmouse`
multitouch reporting. `stillpad doctor` checks the reported capabilities;
if `ABS_MT_POSITION_X` is missing, update the kernel first.

## Verification status

Hardware-verified on a Magic Mouse 2 (Lightning) under Zorin OS:
touchpad mode, horizontal orientation, GUI, tray and autostart.
The gesture engine is additionally covered by synthetic-event unit
tests (`python3 -m unittest discover -s tests`).
