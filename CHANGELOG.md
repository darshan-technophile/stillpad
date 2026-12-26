# Changelog

## 0.4.0
- Help menu in the settings window (full gesture list, About), tray
  Gestures item.
- Window/taskbar identity fixed: shows "Stillpad" with its own icon
  instead of "main.py".

## 0.3.0
- System-tray app (AppIndicator with StatusIcon fallback), close-to-tray,
  `stillpad tray`.
- Start-at-login toggle in Settings and the tray menu (systemd user
  service + tray autostart entry).

## 0.2.0
- GTK settings GUI: touchpad/stock mode switch, start/stop, restore
  stock kernel scroll, sensitivity/scroll/acceleration sliders,
  horizontal orientation, per-gesture toggles, live config reload.
- Pinch zoom in mouse mode; Bluetooth vendor ID (`0x004c`) detection.

## 0.1.2
- Renamed Magic Mice detected by vendor/product ID + multitouch +
  relative axes instead of name.

## 0.1.1
- Python < 3.11 support (built-in TOML fallback parser).

## 0.1.0
- First release: stationary touchpad mode + mouse mode gestures,
  evdev/uinput daemon, installer, systemd user service.
