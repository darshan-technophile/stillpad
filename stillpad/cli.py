"""Command-line interface and Unix-socket control for Stillpad."""

from __future__ import annotations

import argparse
import json
import os
import select
import signal
import socket
import sys
from dataclasses import fields
from pathlib import Path
from typing import Any

from . import __version__
from .config import Config, ConfigError, default_config_path, load_config
from .device import (
    DeviceError,
    DeviceSession,
    Normalizer,
    VirtualMouse,
    device_fd,
    diagnose,
    notify_mode,
)
from .engine import (
    Engine,
    Event,
    ModeChange,
    PhysicalButton,
    PhysicalRel,
    TouchDown,
    TouchMove,
    TouchUp,
    WheelEvent,
)

MODPROBE_BLOCK = (
    "# /etc/modprobe.d/hid-magicmouse.conf\n"
    "options hid-magicmouse emulate_scroll_wheel=0 emulate_3button=0 report_touches=1"
)
UDEV_BLOCK = (
    '# /etc/udev/rules.d/99-stillpad.rules\n'
    'KERNEL=="uinput", GROUP="input", MODE="0660"\n'
    'SUBSYSTEM=="input", ATTRS{name}=="*Mouse*", GROUP="input", MODE="0660"'
)


class ControlError(RuntimeError):
    """Raised when daemon control over the Unix socket fails."""


class _Shutdown(Exception):
    """Internal exception raised from signal handlers to break the read loop."""


def socket_path() -> Path:
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime and os.path.isdir(runtime):
        return Path(runtime) / "stillpad.sock"
    return Path("/tmp") / f"stillpad-{os.getuid()}.sock"


def send_command(request: dict[str, Any]) -> dict[str, Any]:
    path = socket_path()
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(2.0)
    try:
        sock.connect(str(path))
    except OSError as exc:
        raise ControlError(
            f"stillpad daemon is not running (no socket at {path}); "
            "start it with 'python3 -m stillpad run'"
        ) from exc
    try:
        sock.sendall((json.dumps(request) + "\n").encode("utf-8"))
        chunks: list[bytes] = []
        while b"\n" not in b"".join(chunks):
            data = sock.recv(4096)
            if not data:
                break
            chunks.append(data)
        raw = b"".join(chunks).strip()
        if not raw:
            raise ControlError(f"no response from stillpad daemon at {path}")
        result = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError) as exc:
        raise ControlError(f"failed to talk to stillpad daemon at {path}: {exc}") from exc
    finally:
        sock.close()
    if not isinstance(result, dict):
        raise ControlError(f"invalid response from stillpad daemon at {path}")
    if not result.get("ok"):
        raise ControlError(str(result.get("error", "unknown daemon error")))
    return result


def _format_event(ev: Event) -> str:
    prefix = f"t={ev.t:.3f}"
    if isinstance(ev, TouchDown):
        return f"[{prefix}] TouchDown  slot={ev.slot} id={ev.tracking_id} x={ev.x:.0f} y={ev.y:.0f} major={ev.major:.0f}"
    if isinstance(ev, TouchMove):
        return f"[{prefix}] TouchMove  slot={ev.slot} x={ev.x:.0f} y={ev.y:.0f} major={ev.major:.0f}"
    if isinstance(ev, TouchUp):
        return f"[{prefix}] TouchUp    slot={ev.slot}"
    if isinstance(ev, PhysicalRel):
        return f"[{prefix}] PhysicalRel dx={ev.dx} dy={ev.dy}"
    if isinstance(ev, PhysicalButton):
        return f"[{prefix}] PhysicalButton {ev.button} {'DOWN' if ev.pressed else 'UP'}"
    if isinstance(ev, WheelEvent):
        return f"[{prefix}] WheelEvent dx={ev.dx} dy={ev.dy} (ignored: kernel emulation must be off)"
    return repr(ev)


def _print(text: str) -> None:
    print(text, flush=True)


class Daemon:
    """Select-driven evdev reader + virtual mouse + control socket server."""

    def __init__(self, config: Config, debug: bool = False):
        self.config = config
        self.debug = debug
        self.engine = Engine(config)
        self.mode = config.mode
        self.normalizer: Normalizer | None = None
        self.sink: VirtualMouse | None = None
        self.dev: Any = None
        self.grabbed = config.grab
        self.device_label = config.device or "auto"
        self.server: socket.socket | None = None
        self.sock = socket_path()
        self._stop_requested = False

    def _handle_actions(self, actions: list[Any]) -> None:
        for action in actions:
            if self.debug:
                _print(f"  [act] {action!r}")
            if isinstance(action, ModeChange):
                self.mode = action.mode
                _print(f"[mode] {self.mode}")
                notify_mode(self.mode, self.config.notify)
        if self.sink is not None and actions:
            self.sink.emit(actions)

    def _control_request(self, request: dict[str, Any]) -> dict[str, Any]:
        cmd = request.get("cmd")
        if cmd == "status":
            return {
                "ok": True, "mode": self.mode, "device": self.device_label,
                "grabbed": self.grabbed,
            }
        if cmd in ("toggle", "mode"):
            if cmd == "mode":
                target = request.get("mode")
                if target not in ("touchpad", "mouse"):
                    return {"ok": False, "error": f"invalid mode {target!r}"}
            else:
                target = "mouse" if self.mode == "touchpad" else "touchpad"
            self._handle_actions(self.engine.set_mode(target))
            return {"ok": True, "mode": self.mode}
        if cmd == "reload":
            try:
                config = load_config()
            except ConfigError as exc:
                return {"ok": False, "error": str(exc)}
            # Keep the live mode; GUI switches mode explicitly.
            config.mode = self.mode
            self.config = config
            self._handle_actions(self.engine.set_config(config))
            if self.sink is not None:
                self.sink.config = config
            return {"ok": True, "mode": self.mode, "reloaded": True}
        if cmd == "stop":
            self._stop_requested = True
            return {"ok": True, "stopping": True}
        return {"ok": False, "error": f"unknown command {cmd!r}"}

    def _serve_control(self) -> None:
        assert self.server is not None
        try:
            conn, _ = self.server.accept()
        except OSError:
            return
        with conn:
            conn.settimeout(2.0)
            try:
                data = b""
                while b"\n" not in data:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    data += chunk
                request = json.loads(data.decode("utf-8"))
                if not isinstance(request, dict):
                    raise ValueError("request must be an object")
                response = self._control_request(request)
            except (OSError, ValueError) as exc:
                response = {"ok": False, "error": str(exc)}
            try:
                conn.sendall((json.dumps(response) + "\n").encode("utf-8"))
            except OSError:
                pass

    def serve(self) -> int:
        def _on_signal(signum: int, _frame: Any) -> None:
            raise _Shutdown(f"received signal {signum}")

        old = {}
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            old[sig] = signal.getsignal(sig)
            signal.signal(sig, _on_signal)

        try:
            with DeviceSession(self.config.device or None, grab=self.config.grab) as dev:
                self.dev = dev
                self.device_label = getattr(dev, "path", self.config.device or "auto")
                self.normalizer = Normalizer()
                self.sink = VirtualMouse(self.config)
                self._start_server()
                _print(f"[stillpad] {self.device_label} ({getattr(dev, 'name', '?')}) "
                       f"mode={self.mode} grab={self.grabbed} debug={self.debug}")
                _print(f"[stillpad] control socket: {self.sock}")
                try:
                    self._loop()
                finally:
                    self._shutdown_actions()
                    if self.sink is not None:
                        self.sink.close()
                        self.sink = None
        except _Shutdown as exc:
            _print(f"[stillpad] {exc}; ungrabbed and exiting")
            return 0
        except (DeviceError, OSError) as exc:
            print(f"stillpad: {exc}", file=sys.stderr)
            return 1
        finally:
            self._stop_server()
            for sig, handler in old.items():
                signal.signal(sig, handler)
        return 0

    def _shutdown_actions(self) -> None:
        for action in self.engine.close():
            if self.debug:
                _print(f"  [act] {action!r}")
            if self.sink is not None:
                self.sink.emit([action])

    def _start_server(self) -> None:
        self.sock = socket_path()
        try:
            self.sock.unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            raise DeviceError(f"cannot remove stale control socket {self.sock}: {exc}") from exc
        old_umask = os.umask(0o077)
        try:
            server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                server.bind(str(self.sock))
                server.listen(8)
                server.setblocking(False)
            except OSError:
                server.close()
                raise
        finally:
            os.umask(old_umask)
        self.server = server

    def _stop_server(self) -> None:
        if self.server is not None:
            self.server.close()
            self.server = None
        try:
            self.sock.unlink()
        except OSError:
            pass

    def _loop(self) -> None:
        assert self.dev is not None and self.server is not None and self.normalizer is not None
        fd = device_fd(self.dev)
        while not self._stop_requested:
            readable, _, _ = select.select([fd, self.server.fileno()], [], [])
            if self.server.fileno() in readable:
                self._serve_control()
            if fd in readable:
                raw = self.dev.read()
                events = self.normalizer.feed_many(raw)
                for ev in events:
                    if self.debug:
                        _print(f"  [ev ] {_format_event(ev)}")
                if events:
                    self._handle_actions(self.engine.handle_many(events))


def _load(path: str | None) -> Config:
    try:
        return load_config(path)
    except ConfigError as exc:
        raise ControlError(str(exc)) from exc


def _cmd_run(args: argparse.Namespace) -> int:
    config = _load(args.config)
    if args.device:
        config.device = args.device
    if args.mode:
        config.mode = args.mode
    if args.no_grab:
        config.grab = False
    if args.debug:
        config.debug = True
    return Daemon(config, debug=config.debug).serve()


def _cmd_config(args: argparse.Namespace) -> int:
    config = _load(args.config)
    path = Path(args.config) if args.config else default_config_path()
    exists = path.exists()
    _print(f"Config file: {path} ({'loaded' if exists else 'not found — using defaults'})")
    for f in fields(config):
        if f.name == "actions":
            continue
        value = getattr(config, f.name)
        shown = json.dumps(value) if isinstance(value, str) else str(value).lower() if isinstance(value, bool) else str(value)
        _print(f"{f.name} = {shown}")
    _print("")
    _print("[actions]")
    for name, action in config.actions.items():
        if action.kind == "none":
            shown = "none"
        elif action.kind == "button":
            shown = f"button:{action.button}"
        else:
            shown = "+".join(action.keys)
        _print(f'{name} = "{shown}"')
    return 0


def _cmd_doctor(args: argparse.Namespace) -> int:
    config = _load(args.config)
    path = Path(args.config) if args.config else default_config_path()
    _print(f"Stillpad {__version__} doctor")
    _print(f"  config: {path} ({'found' if path.exists() else 'not found — defaults in use'})")
    for status, label, detail in diagnose(config):
        _print(f"  [{status:4}] {label}: {detail}")
    _print("")
    _print("Required hid-magicmouse module options (kernel scroll/3-button emulation OFF):")
    for line in MODPROBE_BLOCK.splitlines():
        _print(f"  {line}")
    _print("  Then reconnect the mouse or reboot. Doctor cannot read live kernel module")
    _print("  parameters: if scrolling double-fires, this config is not active yet.")
    _print("")
    _print("Required udev rules for non-root /dev/input and /dev/uinput access:")
    for line in UDEV_BLOCK.splitlines():
        _print(f"  {line}")
    return 0


def _cmd_status(_args: argparse.Namespace) -> int:
    result = send_command({"cmd": "status"})
    _print(f"mode={result.get('mode')} device={result.get('device')} "
           f"grabbed={result.get('grabbed')} socket={socket_path()}")
    return 0


def _cmd_toggle(_args: argparse.Namespace) -> int:
    result = send_command({"cmd": "toggle"})
    _print(f"mode={result.get('mode')}")
    return 0


def _cmd_reload(_args: argparse.Namespace) -> int:
    result = send_command({"cmd": "reload"})
    _print(f"reloaded mode={result.get('mode')}")
    return 0


def _cmd_stop(_args: argparse.Namespace) -> int:
    send_command({"cmd": "stop"})
    _print("stopping")
    return 0


def _cmd_gui(args: argparse.Namespace) -> int:
    from .gui import main as gui_main
    return gui_main(["--no-tray"] if args.no_tray else [])


def _cmd_tray(_args: argparse.Namespace) -> int:
    from .gui import main as gui_main
    return gui_main(["--tray-only"])


def _cmd_mode(args: argparse.Namespace) -> int:
    result = send_command({"cmd": "mode", "mode": args.target})
    _print(f"mode={result.get('mode')}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="stillpad",
        description="Apple Magic Mouse stationary touchpad mode for Linux",
    )
    parser.add_argument("--version", action="version", version=f"stillpad {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="grab the Magic Mouse and run the daemon")
    run.add_argument("--device", help="override input device path (e.g. /dev/input/event7)")
    run.add_argument("--mode", choices=("touchpad", "mouse"), help="initial mode")
    run.add_argument("--no-grab", action="store_true", help="do not grab the input device")
    run.add_argument("--debug", action="store_true", help="print normalized events and actions")
    run.add_argument("--config", help="config file path")
    run.set_defaults(func=_cmd_run)

    config = sub.add_parser("config", help="print effective configuration and path")
    config.add_argument("--config", help="config file path")
    config.set_defaults(func=_cmd_config)

    doctor = sub.add_parser("doctor", help="check device, capabilities and required system config")
    doctor.add_argument("--config", help="config file path")
    doctor.set_defaults(func=_cmd_doctor)

    status = sub.add_parser("status", help="query the running daemon")
    status.set_defaults(func=_cmd_status)

    toggle = sub.add_parser("toggle", help="toggle touchpad/mouse mode on the running daemon")
    toggle.set_defaults(func=_cmd_toggle)

    mode = sub.add_parser("mode", help="set the running daemon mode")
    mode.add_argument("target", choices=("touchpad", "mouse"))
    mode.set_defaults(func=_cmd_mode)

    reload_cmd = sub.add_parser("reload", help="reload config in the running daemon")
    reload_cmd.set_defaults(func=_cmd_reload)

    stop = sub.add_parser("stop", help="stop the running daemon")
    stop.set_defaults(func=_cmd_stop)

    gui = sub.add_parser("gui", help="open the Stillpad settings GUI (with tray icon)")
    gui.add_argument("--no-tray", action="store_true", help="do not show a tray icon")
    gui.set_defaults(func=_cmd_gui)

    tray = sub.add_parser("tray", help="run only the Stillpad tray icon")
    tray.set_defaults(func=_cmd_tray)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except BrokenPipeError:
        try:
            sys.stdout.close()
        except OSError:
            pass
        return 0
    except (ControlError, DeviceError) as exc:
        print(f"stillpad: {exc}", file=sys.stderr)
        return 1
