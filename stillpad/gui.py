"""Stillpad settings GUI (GTK 3).

Mode switching and live settings for the daemon: every change is saved to
~/.config/stillpad/config.toml and pushed to the running daemon with the
reload control command, so sliders/toggles take effect immediately.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Callable

from .config import Config, load_config, save_config

ORIENTATION_LABELS = [
    ("normal", "Normal (mouse pointing away)"),
    ("left", "Horizontal — top pointing left"),
    ("right", "Horizontal — top pointing right"),
]

SLIDERS = [
    ("sensitivity", "Pointer sensitivity", 0.2, 3.0, 0.05),
    ("scroll_scale", "Scroll speed", 0.2, 3.0, 0.05),
    ("acceleration", "Pointer acceleration", 0.0, 2.0, 0.05),
]

SWITCHES = [
    ("natural_scroll", "Natural scrolling"),
    ("tap_enabled", "Tap to click"),
    ("two_finger_tap_enabled", "Two-finger tap (right / middle click)"),
    ("three_finger_tap_enabled", "Three-finger tap switches mode"),
    ("pinch_enabled", "Pinch to zoom (both modes)"),
    ("swipe_enabled", "Three-finger swipes (back / forward / overview)"),
    ("scroll_enabled", "Scroll gestures"),
    ("click_by_touch_side", "Physical click side = right click"),
    ("notify", "Mode-change notifications"),
]

PARAM_DIR = "/sys/module/hid_magicmouse/parameters"

GESTURES_HELP = """<b>Touchpad mode</b> (mouse held stationary)
1-finger slide — move pointer
1-finger tap — left click
Tap, then touch and move — tap-and-drag
Physical click — click (right side of surface = right click)
2-finger slide — scroll
2-finger tap — right click
2-finger pinch — zoom (Ctrl+scroll)
3-finger tap — switch to mouse mode
3-finger swipe left / right — back / forward
3-finger swipe up — overview
3-finger swipe down — show desktop

<b>Mouse (stock) mode</b> (normal movement + touch gestures)
Move / click — normal mouse passthrough
1-finger slide — scroll
2-finger tap — middle click
2-finger swipe left / right — back / forward
2-finger pinch — zoom (Ctrl+scroll)
3-finger tap — switch to touchpad mode
3-finger swipe up — overview
3-finger swipe down — show desktop

<b>Tips</b>
The whole top surface is touch. Using the mouse horizontally
(Orientation setting) gives a wider swipe, like a trackpad.
Every gesture can be turned off in Settings, and swipe actions
are configurable in ~/.config/stillpad/config.toml."""


def daemon_command(request: dict[str, Any]) -> dict[str, Any] | None:
    """Send a control command; None when the daemon is not running."""
    from .cli import ControlError, send_command

    try:
        return send_command(request)
    except ControlError:
        return None


def launcher_path() -> str:
    found = shutil.which("stillpad")
    if found:
        return found
    local = Path.home() / ".local" / "bin" / "stillpad"
    return str(local) if local.exists() else "stillpad"


def start_daemon() -> None:
    """Start via the user service when available, else spawn directly."""
    result = subprocess.run(
        ["systemctl", "--user", "start", "stillpad.service"],
        capture_output=True, timeout=10,
    )
    if result.returncode != 0:
        subprocess.Popen(
            [launcher_path(), "run"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
        )


def stop_daemon() -> None:
    daemon_command({"cmd": "stop"})
    subprocess.run(
        ["systemctl", "--user", "stop", "stillpad.service"],
        capture_output=True, timeout=10,
    )


def set_kernel_emulation(enabled: bool) -> tuple[bool, str]:
    """Restore/remove kernel scroll+3-button emulation (needs pkexec)."""
    value = "Y" if enabled else "N"
    try:
        current = [
            Path(PARAM_DIR, name).read_text().strip()
            for name in ("emulate_scroll_wheel", "emulate_3button")
        ]
        if all(v == value for v in current):
            return True, ""  # already in the wanted state; no pkexec prompt
    except OSError:
        pass
    script = (
        f"echo {value} > {PARAM_DIR}/emulate_scroll_wheel; "
        f"echo {value} > {PARAM_DIR}/emulate_3button"
    )
    if not shutil.which("pkexec"):
        return False, "pkexec not found; run manually:\n" + script
    result = subprocess.run(
        ["pkexec", "sh", "-c", script], capture_output=True, text=True, timeout=120,
    )
    if result.returncode != 0:
        return False, (result.stderr or "pkexec failed").strip()
    return True, ""


def autostart_desktop_path() -> Path:
    return Path.home() / ".config" / "autostart" / "stillpad-tray.desktop"


def service_enabled() -> bool:
    result = subprocess.run(
        ["systemctl", "--user", "is-enabled", "stillpad.service"],
        capture_output=True, text=True, timeout=10,
    )
    return result.stdout.strip() == "enabled"


def autostart_enabled() -> bool:
    """Login autostart = daemon service enabled + tray entry present."""
    return autostart_desktop_path().exists() and service_enabled()


def set_autostart(enabled: bool) -> tuple[bool, str]:
    """Toggle login autostart: systemd user service + tray desktop entry."""
    action = "enable" if enabled else "disable"
    result = subprocess.run(
        ["systemctl", "--user", action, "stillpad.service"],
        capture_output=True, text=True, timeout=15,
    )
    path = autostart_desktop_path()
    try:
        if enabled:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                "[Desktop Entry]\n"
                "Type=Application\n"
                "Name=Stillpad Tray\n"
                "Comment=Stillpad Magic Mouse touchpad tray icon\n"
                f"Exec={launcher_path()} tray\n"
                "Icon=stillpad\n"
                "Terminal=false\n"
                "X-GNOME-Autostart-enabled=true\n",
                encoding="utf-8",
            )
        else:
            path.unlink(missing_ok=True)
    except OSError as exc:
        return False, str(exc)
    if result.returncode != 0:
        return False, (result.stderr or f"systemctl {action} failed").strip()
    return True, ""


class StillpadWindow:
    def __init__(self, Gtk: Any, GLib: Any, tray: bool = True) -> None:
        self.tray_enabled = tray
        self.tray: Any = None
        self.Gtk = Gtk
        self.GLib = GLib
        self.config: Config = load_config()
        self._updating = False
        self._save_timer: int | None = None

        win = Gtk.Window(title="Stillpad")
        win.set_wmclass("stillpad", "Stillpad")
        win.set_icon_name("stillpad")
        win.set_default_size(430, 640)
        win.set_border_width(14)
        win.connect("delete-event", self._on_delete)
        win.connect("destroy", Gtk.main_quit)
        self.window = win

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        win.add(root)
        root.pack_start(self._build_menubar(), False, False, 0)

        title = Gtk.Label()
        title.set_markup("<b><big>Stillpad</big></b>")
        title.set_xalign(0)
        root.pack_start(title, False, False, 0)

        self.status = Gtk.Label(label="Checking daemon…")
        self.status.set_xalign(0)
        self.status.set_line_wrap(True)
        root.pack_start(self.status, False, False, 0)

        # Mode switch
        mode_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        mode_box.get_style_context().add_class("linked")
        self.btn_touchpad = Gtk.ToggleButton(label="Touchpad mode")
        self.btn_mouse = Gtk.ToggleButton(label="Mouse (stock) mode")
        self.btn_touchpad.connect("toggled", self._on_mode_toggled, "touchpad")
        self.btn_mouse.connect("toggled", self._on_mode_toggled, "mouse")
        mode_box.pack_start(self.btn_touchpad, True, True, 0)
        mode_box.pack_start(self.btn_mouse, True, True, 0)
        root.pack_start(mode_box, False, False, 0)

        # Daemon controls
        daemon_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.btn_start = Gtk.Button(label="Start Stillpad")
        self.btn_stop = Gtk.Button(label="Stop")
        self.btn_stock = Gtk.Button(label="Off + restore stock scroll")
        self.btn_start.connect("clicked", lambda _b: self._start())
        self.btn_stop.connect("clicked", lambda _b: self._stop())
        self.btn_stock.connect("clicked", lambda _b: self._stock())
        daemon_box.pack_start(self.btn_start, True, True, 0)
        daemon_box.pack_start(self.btn_stop, True, True, 0)
        daemon_box.pack_start(self.btn_stock, True, True, 0)
        root.pack_start(daemon_box, False, False, 0)

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        root.pack_start(scroll, True, True, 0)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        scroll.add(body)

        body.pack_start(self._section("Orientation"), False, False, 0)
        self.orientation_combo = Gtk.ComboBoxText()
        for value, label in ORIENTATION_LABELS:
            self.orientation_combo.append(value, label)
        self.orientation_combo.set_active_id(self.config.orientation)
        self.orientation_combo.connect("changed", self._on_orientation)
        body.pack_start(self.orientation_combo, False, False, 0)

        body.pack_start(self._section("Pointer & scroll"), False, False, 0)
        self.slider_widgets: dict[str, Any] = {}
        for key, label, lo, hi, step in SLIDERS:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            lab = Gtk.Label(label=label)
            lab.set_xalign(0)
            lab.set_size_request(170, -1)
            scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, lo, hi, step)
            scale.set_value(float(getattr(self.config, key)))
            scale.set_digits(2)
            scale.set_hexpand(True)
            scale.connect("value-changed", self._on_slider, key)
            self.slider_widgets[key] = scale
            row.pack_start(lab, False, False, 0)
            row.pack_start(scale, True, True, 0)
            body.pack_start(row, False, False, 0)

        body.pack_start(self._section("Gestures"), False, False, 0)
        self.switch_widgets: dict[str, Any] = {}
        for key, label in SWITCHES:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            lab = Gtk.Label(label=label)
            lab.set_xalign(0)
            lab.set_line_wrap(True)
            switch = Gtk.Switch()
            switch.set_active(bool(getattr(self.config, key)))
            switch.connect("notify::active", self._on_switch, key)
            self.switch_widgets[key] = switch
            row.pack_start(lab, True, True, 0)
            row.pack_start(switch, False, False, 0)
            body.pack_start(row, False, False, 0)

        body.pack_start(self._section("Startup"), False, False, 0)
        auto_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        auto_lab = Gtk.Label(label="Start at login (daemon + tray icon)")
        auto_lab.set_xalign(0)
        auto_lab.set_line_wrap(True)
        self.autostart_switch = Gtk.Switch()
        self.autostart_switch.set_active(autostart_enabled())
        self.autostart_switch.connect("notify::active", self._on_autostart)
        auto_row.pack_start(auto_lab, True, True, 0)
        auto_row.pack_start(self.autostart_switch, False, False, 0)
        body.pack_start(auto_row, False, False, 0)

        note = Gtk.Label(
            label="Changes apply live. Mouse mode keeps 1-finger scroll, "
                  "pinch zoom and 3-finger tap; “Off + restore stock "
                  "scroll” hands everything back to the kernel."
        )
        note.set_xalign(0)
        note.set_line_wrap(True)
        body.pack_start(note, False, False, 6)

        if self.tray_enabled:
            self.tray = TrayIcon(Gtk, self)
        self._refresh_status()
        GLib.timeout_add_seconds(1, self._tick)

    def _build_menubar(self) -> Any:
        Gtk = self.Gtk
        bar = Gtk.MenuBar()
        help_item = Gtk.MenuItem(label="Help")
        help_menu = Gtk.Menu()
        gestures = Gtk.MenuItem(label="Gestures")
        gestures.connect("activate", lambda _i: self.show_gestures())
        help_menu.append(gestures)
        about = Gtk.MenuItem(label="About Stillpad")
        about.connect("activate", lambda _i: self.show_about())
        help_menu.append(about)
        help_item.set_submenu(help_menu)
        bar.append(help_item)
        return bar

    def show_gestures(self) -> None:
        Gtk = self.Gtk
        dialog = Gtk.Dialog(title="Stillpad gestures", transient_for=self.window,
                            modal=True)
        dialog.set_wmclass("stillpad", "Stillpad")
        dialog.set_icon_name("stillpad")
        dialog.add_button("Close", Gtk.ResponseType.CLOSE)
        dialog.set_default_size(420, 520)
        label = Gtk.Label()
        label.set_markup(GESTURES_HELP)
        label.set_xalign(0)
        label.set_yalign(0)
        label.set_line_wrap(True)
        label.set_margin_start(14)
        label.set_margin_end(14)
        label.set_margin_top(10)
        label.set_margin_bottom(10)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.add(label)
        dialog.get_content_area().pack_start(scroll, True, True, 0)
        dialog.show_all()
        dialog.run()
        dialog.destroy()

    def show_about(self) -> None:
        from . import __version__

        Gtk = self.Gtk
        dialog = Gtk.AboutDialog(transient_for=self.window, modal=True)
        dialog.set_program_name("Stillpad")
        dialog.set_version(__version__)
        dialog.set_comments(
            "Use an Apple Magic Mouse as a stationary touchpad on Linux, "
            "with gestures for touchpad and stock mouse modes."
        )
        dialog.set_copyright("Copyright © 2026 Darshan Saravanan")
        dialog.set_license_type(Gtk.License.MIT_X11)
        dialog.set_logo_icon_name("stillpad")
        dialog.run()
        dialog.destroy()

    # -- helpers ---------------------------------------------------------
    def _section(self, text: str) -> Any:
        lab = self.Gtk.Label()
        lab.set_markup(f"<b>{text}</b>")
        lab.set_xalign(0)
        return lab

    def _tick(self) -> bool:
        self._refresh_status()
        return True

    def _refresh_status(self) -> None:
        result = daemon_command({"cmd": "status"})
        if self.tray is not None:
            self.tray.update(result)
        self._updating = True
        try:
            if result and result.get("ok"):
                mode = result.get("mode", "?")
                self.status.set_text(
                    f"Running — {mode} mode · {result.get('device', '')}"
                )
                self.btn_touchpad.set_active(mode == "touchpad")
                self.btn_mouse.set_active(mode == "mouse")
                self.btn_start.set_sensitive(False)
                self.btn_stop.set_sensitive(True)
            else:
                self.status.set_text("Stillpad is not running.")
                self.btn_touchpad.set_active(self.config.mode == "touchpad")
                self.btn_mouse.set_active(self.config.mode == "mouse")
                self.btn_start.set_sensitive(True)
                self.btn_stop.set_sensitive(False)
        finally:
            self._updating = False

    def _save_and_reload(self) -> None:
        save_config(self.config)
        daemon_command({"cmd": "reload"})

    def _schedule_save(self) -> None:
        if self._save_timer is not None:
            self.GLib.source_remove(self._save_timer)
        self._save_timer = self.GLib.timeout_add(300, self._do_save)

    def _do_save(self) -> bool:
        self._save_timer = None
        self._save_and_reload()
        return False

    # -- callbacks -------------------------------------------------------
    def _on_mode_toggled(self, button: Any, mode: str) -> None:
        if self._updating:
            return
        if not button.get_active():
            self._refresh_status()  # clicking the active mode: keep it lit
            return
        self.config.mode = mode
        save_config(self.config)
        result = daemon_command({"cmd": "mode", "mode": mode})
        if result is None:
            self._start()
            self.GLib.timeout_add(800, self._apply_mode_later, mode)
        self._refresh_status()

    def _apply_mode_later(self, mode: str) -> bool:
        daemon_command({"cmd": "mode", "mode": mode})
        self._refresh_status()
        return False

    def _on_orientation(self, combo: Any) -> None:
        value = combo.get_active_id()
        if value:
            self.config.orientation = value
            self._schedule_save()

    def _on_slider(self, scale: Any, key: str) -> None:
        setattr(self.config, key, round(float(scale.get_value()), 3))
        self._schedule_save()

    def _on_switch(self, switch: Any, _param: Any, key: str) -> None:
        setattr(self.config, key, bool(switch.get_active()))
        self._schedule_save()

    def _start(self) -> None:
        # Kernel emulation must be off or scroll double-fires.
        def work() -> None:
            set_kernel_emulation(False)
            start_daemon()
            self.GLib.idle_add(self._refresh_status)
        threading.Thread(target=work, daemon=True).start()

    def _stop(self) -> None:
        stop_daemon()
        self._refresh_status()

    def _stock(self) -> None:
        def work() -> None:
            stop_daemon()
            ok, error = set_kernel_emulation(True)
            if not ok:
                self.GLib.idle_add(self._show_error, error)
            self.GLib.idle_add(self._refresh_status)
        threading.Thread(target=work, daemon=True).start()

    def _on_delete(self, _win: Any, _event: Any) -> bool:
        if self.tray is not None and self.tray.available:
            self.window.hide()  # close to tray; Quit lives in tray menu
            return True
        return False

    def show_window(self) -> None:
        self.window.show_all()
        self.window.present()

    def toggle_window(self) -> None:
        if self.window.get_visible():
            self.window.hide()
        else:
            self.show_window()

    def _on_autostart(self, switch: Any, _param: Any) -> None:
        if self._updating:
            return
        enabled = bool(switch.get_active())

        def work() -> None:
            ok, error = set_autostart(enabled)
            if not ok:
                self.GLib.idle_add(self._autostart_failed, error)
            if self.tray is not None:
                self.GLib.idle_add(self.tray.sync_autostart)
        threading.Thread(target=work, daemon=True).start()

    def _autostart_failed(self, error: str) -> bool:
        self._updating = True
        self.autostart_switch.set_active(autostart_enabled())
        self._updating = False
        return self._show_error(error)

    def _show_error(self, message: str) -> bool:
        dialog = self.Gtk.MessageDialog(
            transient_for=self.window, modal=True,
            message_type=self.Gtk.MessageType.ERROR,
            buttons=self.Gtk.ButtonsType.OK, text=message,
        )
        dialog.run()
        dialog.destroy()
        return False


class TrayIcon:
    """System-tray icon: AppIndicator when available, StatusIcon fallback."""

    def __init__(self, Gtk: Any, window: StillpadWindow) -> None:
        self.Gtk = Gtk
        self.window = window
        self.available = False
        self._updating = False
        self.menu = self._build_menu()
        self.indicator = None
        self.status_icon = None
        try:
            import gi

            gi.require_version("AyatanaAppIndicator3", "0.1")
            from gi.repository import AyatanaAppIndicator3 as AppIndicator

            self.indicator = AppIndicator.Indicator.new(
                "stillpad", "stillpad",
                AppIndicator.IndicatorCategory.APPLICATION_STATUS,
            )
            self.indicator.set_status(AppIndicator.IndicatorStatus.ACTIVE)
            self.indicator.set_title("Stillpad")
            self.indicator.set_menu(self.menu)
            self.available = True
        except Exception:
            try:
                self.status_icon = Gtk.StatusIcon.new_from_icon_name("stillpad")
                self.status_icon.set_tooltip_text("Stillpad")
                self.status_icon.connect("activate", lambda _i: window.toggle_window())
                self.status_icon.connect("popup-menu", self._popup)
                self.available = True
            except Exception:
                self.available = False

    def _popup(self, icon: Any, button: int, time: int) -> None:
        self.menu.popup(None, None, self.Gtk.StatusIcon.position_menu,
                        icon, button, time)

    def _build_menu(self) -> Any:
        Gtk = self.Gtk
        menu = Gtk.Menu()
        self.item_status = Gtk.MenuItem(label="Stillpad")
        self.item_status.set_sensitive(False)
        menu.append(self.item_status)
        menu.append(Gtk.SeparatorMenuItem())

        self.item_touchpad = Gtk.CheckMenuItem(label="Touchpad mode")
        self.item_mouse = Gtk.CheckMenuItem(label="Mouse (stock) mode")
        self.item_touchpad.connect("toggled", self._on_mode, "touchpad")
        self.item_mouse.connect("toggled", self._on_mode, "mouse")
        menu.append(self.item_touchpad)
        menu.append(self.item_mouse)
        menu.append(Gtk.SeparatorMenuItem())

        self.item_start = Gtk.MenuItem(label="Start Stillpad")
        self.item_start.connect("activate", lambda _i: self.window._start())
        menu.append(self.item_start)
        self.item_stop = Gtk.MenuItem(label="Stop")
        self.item_stop.connect("activate", lambda _i: self.window._stop())
        menu.append(self.item_stop)
        item_stock = Gtk.MenuItem(label="Off + restore stock scroll")
        item_stock.connect("activate", lambda _i: self.window._stock())
        menu.append(item_stock)
        menu.append(Gtk.SeparatorMenuItem())

        self.item_autostart = Gtk.CheckMenuItem(label="Start at login")
        self.item_autostart.set_active(autostart_enabled())
        self.item_autostart.connect("toggled", self._on_autostart)
        menu.append(self.item_autostart)

        item_gestures = Gtk.MenuItem(label="Gestures…")
        item_gestures.connect("activate", lambda _i: self.window.show_gestures())
        menu.append(item_gestures)
        item_settings = Gtk.MenuItem(label="Settings…")
        item_settings.connect("activate", lambda _i: self.window.show_window())
        menu.append(item_settings)
        menu.append(Gtk.SeparatorMenuItem())

        item_quit = Gtk.MenuItem(label="Quit tray")
        item_quit.connect("activate", lambda _i: Gtk.main_quit())
        menu.append(item_quit)
        menu.show_all()
        return menu

    def update(self, result: dict[str, Any] | None) -> None:
        self._updating = True
        try:
            if result and result.get("ok"):
                mode = result.get("mode", "?")
                self.item_status.set_label(f"Stillpad — {mode} mode")
                self.item_touchpad.set_active(mode == "touchpad")
                self.item_mouse.set_active(mode == "mouse")
                self.item_start.set_sensitive(False)
                self.item_stop.set_sensitive(True)
            else:
                self.item_status.set_label("Stillpad — not running")
                self.item_touchpad.set_active(False)
                self.item_mouse.set_active(False)
                self.item_start.set_sensitive(True)
                self.item_stop.set_sensitive(False)
        finally:
            self._updating = False

    def sync_autostart(self) -> bool:
        self._updating = True
        self.item_autostart.set_active(autostart_enabled())
        self._updating = False
        return False

    def _on_mode(self, item: Any, mode: str) -> None:
        if self._updating or not item.get_active():
            return
        win = self.window
        win.config.mode = mode
        save_config(win.config)
        if daemon_command({"cmd": "mode", "mode": mode}) is None:
            win._start()
            win.GLib.timeout_add(800, win._apply_mode_later, mode)
        win._refresh_status()

    def _on_autostart(self, item: Any) -> None:
        if self._updating:
            return
        enabled = bool(item.get_active())

        def work() -> None:
            ok, error = set_autostart(enabled)
            if not ok:
                self.window.GLib.idle_add(self.window._autostart_failed, error)
            self.window.GLib.idle_add(self.sync_autostart)
        threading.Thread(target=work, daemon=True).start()


def main(argv: list[str] | None = None) -> int:
    try:
        import gi

        gi.require_version("Gtk", "3.0")
        from gi.repository import GLib, Gtk
    except (ImportError, ValueError) as exc:
        print(
            "stillpad gui needs GTK 3 Python bindings; install with:\n"
            "  sudo apt install python3-gi gir1.2-gtk-3.0\n"
            f"({exc})",
            file=sys.stderr,
        )
        return 1
    # Without this the taskbar shows "main.py" (the launcher runs
    # python3 -m stillpad) and no icon.
    GLib.set_prgname("stillpad")
    GLib.set_application_name("Stillpad")
    Gtk.Window.set_default_icon_name("stillpad")
    args = list(argv or [])
    tray_only = "--tray-only" in args
    window = StillpadWindow(Gtk, GLib, tray="--no-tray" not in args)
    if tray_only and window.tray is not None and window.tray.available:
        pass  # stay hidden in the tray; Settings opens the window
    else:
        window.window.show_all()
    Gtk.main()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
