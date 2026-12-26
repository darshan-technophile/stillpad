#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
DRY_RUN=0

usage() {
    cat <<'EOF'
Usage: ./install.sh [--dry-run]

User-level installer for Stillpad. Prints system configuration blocks and only
writes /etc files after an explicit y/N prompt. Never enables the service.
EOF
}

for arg in "$@"; do
    case "$arg" in
        --dry-run) DRY_RUN=1 ;;
        -h|--help) usage; exit 0 ;;
        *) printf 'install.sh: unknown option %s\n' "$arg" >&2; exit 2 ;;
    esac
done

LIB_DIR="${HOME}/.local/lib/stillpad"
BIN_DIR="${HOME}/.local/bin"
LAUNCHER="${BIN_DIR}/stillpad"
CONFIG_DIR="${HOME}/.config/stillpad"
CONFIG_FILE="${CONFIG_DIR}/config.toml"
SYSTEMD_DIR="${HOME}/.config/systemd/user"
SERVICE_FILE="${SYSTEMD_DIR}/stillpad.service"
APPS_DIR="${HOME}/.local/share/applications"
DESKTOP_FILE="${APPS_DIR}/stillpad.desktop"
ICON_DIR="${HOME}/.local/share/icons/hicolor/scalable/apps"
ICON_FILE="${ICON_DIR}/stillpad.svg"
UDEV_DEST="/etc/udev/rules.d/99-stillpad.rules"
MODPROBE_DEST="/etc/modprobe.d/hid-magicmouse.conf"

act() {
    if [ "$DRY_RUN" -eq 1 ]; then
        printf '[dry-run]'
        printf ' %q' "$@"
        printf '\n'
    else
        "$@"
    fi
}

write_if_changed() {
    local content="$1" dst="$2" mode="$3"
    if [ -f "$dst" ] && [ "$(cat "$dst")" = "$(printf '%s\n' "$content")" ]; then
        printf '  unchanged: %s\n' "$dst"
        return 0
    fi
    printf '  %s: %s\n' "$([ "$DRY_RUN" -eq 1 ] && echo 'would write' || echo 'write')" "$dst"
    if [ "$DRY_RUN" -eq 1 ]; then
        printf '%s\n' "$content" | sed 's/^/    | /'
    else
        printf '%s\n' "$content" > "$dst"
        chmod "$mode" "$dst"
    fi
}

install_if_changed() {
    local src="$1" dst="$2"
    if [ -f "$dst" ] && cmp -s "$src" "$dst"; then
        printf '  unchanged: %s\n' "$dst"
        return 0
    fi
    printf '  %s: %s\n' "$([ "$DRY_RUN" -eq 1 ] && echo 'would install' || echo 'install')" "$dst"
    act install -Dm644 "$src" "$dst"
}

printf 'Stillpad installer%s\n' "$([ "$DRY_RUN" -eq 1 ] && echo ' (dry run)' || echo '')"
printf 'Source: %s\n\n' "$SCRIPT_DIR"

if [ ! -d "$SCRIPT_DIR/stillpad" ] || [ ! -f "$SCRIPT_DIR/packaging/stillpad.service" ]; then
    printf 'install.sh: run from the stillpad source directory\n' >&2
    exit 1
fi

echo '== Python =='
python3 -c 'import sys; print("  python3 %d.%d.%d (%s)" % (sys.version_info[0], sys.version_info[1], sys.version_info[2], sys.executable)); sys.exit(0 if sys.version_info >= (3, 8) else 1)' || {
    echo 'install.sh: Stillpad needs Python 3.8 or newer' >&2
    exit 1
}
echo

echo '== Runtime dependency: python-evdev =='
PKG_CMD=''
if command -v apt-get >/dev/null 2>&1; then
    PKG_CMD='sudo apt-get install -y python3-evdev'
elif command -v dnf >/dev/null 2>&1; then
    PKG_CMD='sudo dnf install -y python3-evdev'
elif command -v pacman >/dev/null 2>&1; then
    PKG_CMD='sudo pacman -S --needed python-evdev'
fi
echo '  Install command for this distro (not run by this script):'
if [ -n "$PKG_CMD" ]; then
    printf '    %s\n' "$PKG_CMD"
else
    echo '    (no supported package manager detected; install python-evdev / python3-evdev manually)'
fi
if PYTHONDONTWRITEBYTECODE=1 python3 -c 'import evdev' >/dev/null 2>&1; then
    echo '  python-evdev is already importable; no install needed.'
else
    echo '  python-evdev is currently not importable.'
fi
echo

echo '== User-level installation =='
echo "  package:  ${LIB_DIR}/stillpad"
echo "  launcher: ${LAUNCHER}"
echo "  config:   ${CONFIG_FILE}"
echo "  service:  ${SERVICE_FILE} (installed, NOT enabled)"
echo "  desktop:  ${DESKTOP_FILE} (Stillpad settings GUI)"
act mkdir -p "${LIB_DIR}/stillpad" "$BIN_DIR" "$CONFIG_DIR" "$SYSTEMD_DIR" "$APPS_DIR" "$ICON_DIR"

for src in "$SCRIPT_DIR"/stillpad/*.py; do
    install_if_changed "$src" "${LIB_DIR}/stillpad/$(basename "$src")"
done

LAUNCHER_CONTENT="#!/usr/bin/env bash
set -euo pipefail
PYTHONPATH=\"\${HOME}/.local/lib/stillpad\${PYTHONPATH:+:\${PYTHONPATH}}\" exec python3 -m stillpad \"\$@\"
"
write_if_changed "$LAUNCHER_CONTENT" "$LAUNCHER" 0755

DEFAULT_TOML="$(PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$SCRIPT_DIR" \
    python3 -c 'from stillpad.config import render_default_toml; print(render_default_toml(), end="")')"
if [ -f "$CONFIG_FILE" ]; then
    printf '  keeping existing config: %s\n' "$CONFIG_FILE"
else
    write_if_changed "$DEFAULT_TOML" "$CONFIG_FILE" 0644
fi

install_if_changed "$SCRIPT_DIR/packaging/stillpad.service" "$SERVICE_FILE"
DESKTOP_CONTENT="$(sed "s|__LAUNCHER__|${LAUNCHER}|" "$SCRIPT_DIR/packaging/stillpad.desktop")"
write_if_changed "$DESKTOP_CONTENT" "$DESKTOP_FILE" 0644
install_if_changed "$SCRIPT_DIR/packaging/stillpad.svg" "$ICON_FILE"
if python3 -c 'import gi' 2>/dev/null; then
    echo '  GTK bindings found; GUI ready (stillpad gui).'
else
    echo '  GUI needs GTK bindings: sudo apt install python3-gi gir1.2-gtk-3.0'
fi
echo

echo '== System configuration (requires root) =='
echo '1) Kernel scroll/3-button emulation OFF (needed to avoid double-scrolling):'
echo "   ${MODPROBE_DEST}"
sed 's/^/   /' "$SCRIPT_DIR/packaging/hid-magicmouse.conf"
echo '   Then reconnect the mouse or reboot.'
echo
echo '2) Non-root /dev/input and /dev/uinput access:'
echo "   ${UDEV_DEST}"
sed 's/^/   /' "$SCRIPT_DIR/packaging/99-stillpad.rules"
echo '   Add your user to the input group, then log out and back in:'
printf '   sudo usermod -aG input "%s"\n' "${USER:-$(id -un)}"
echo

if [ "$DRY_RUN" -eq 1 ]; then
    echo '[dry-run] no files written, no prompts, no systemd changes.'
else
    printf 'Write the two /etc files above with sudo now? [y/N] '
    IFS= read -r reply || reply=''
    case "$reply" in
        y|Y|yes|YES)
            act sudo install -Dm644 "$SCRIPT_DIR/packaging/hid-magicmouse.conf" "$MODPROBE_DEST"
            act sudo install -Dm644 "$SCRIPT_DIR/packaging/99-stillpad.rules" "$UDEV_DEST"
            act sudo udevadm control --reload-rules
            echo '  System files written. Reconnect the mouse or reboot for the module options.'
            ;;
        *)
            echo '  Skipped system files; copy the blocks above manually.'
            ;;
    esac
fi

echo
echo '== Next steps =='
echo '  1. Reconnect the Magic Mouse (or reboot) so hid-magicmouse options take effect.'
echo '  2. Log out and back in so the input group applies.'
echo '  3. stillpad doctor'
echo '  4. stillpad run --debug    (verify axis signs and gestures on real hardware)'
echo '  5. Enable the user service when ready:'
echo '       systemctl --user daemon-reload'
echo '       systemctl --user enable --now stillpad.service'
