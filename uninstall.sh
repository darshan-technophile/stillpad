#!/usr/bin/env bash
set -euo pipefail

DRY_RUN=0
PURGE=0

usage() {
    cat <<'EOF'
Usage: ./uninstall.sh [--purge] [--dry-run]

Removes the user-level Stillpad installation and systemd user service.
Config is kept unless --purge is given. /etc files written with sudo are
never removed automatically.
EOF
}

for arg in "$@"; do
    case "$arg" in
        --purge) PURGE=1 ;;
        --dry-run) DRY_RUN=1 ;;
        -h|--help) usage; exit 0 ;;
        *) printf 'uninstall.sh: unknown option %s\n' "$arg" >&2; exit 2 ;;
    esac
done

LIB_DIR="${HOME}/.local/lib/stillpad"
LAUNCHER="${HOME}/.local/bin/stillpad"
CONFIG_DIR="${HOME}/.config/stillpad"
SERVICE_FILE="${HOME}/.config/systemd/user/stillpad.service"
DESKTOP_FILE="${HOME}/.local/share/applications/stillpad.desktop"
AUTOSTART_FILE="${HOME}/.config/autostart/stillpad-tray.desktop"
ICON_FILE="${HOME}/.local/share/icons/hicolor/scalable/apps/stillpad.svg"

act() {
    if [ "$DRY_RUN" -eq 1 ]; then
        printf '[dry-run]'
        printf ' %q' "$@"
        printf '\n'
    else
        "$@"
    fi
}

printf 'Stillpad uninstall%s%s\n' \
    "$([ "$PURGE" -eq 1 ] && echo ' (purge)' || echo '')" \
    "$([ "$DRY_RUN" -eq 1 ] && echo ' (dry run)' || echo '')"

if [ "$DRY_RUN" -eq 1 ]; then
    echo '[dry-run] would stop/disable stillpad.service if active'
elif command -v systemctl >/dev/null 2>&1; then
    systemctl --user stop stillpad.service 2>/dev/null || true
    systemctl --user disable stillpad.service 2>/dev/null || true
fi

for target in "$LAUNCHER" "$SERVICE_FILE" "$DESKTOP_FILE" "$AUTOSTART_FILE" "$ICON_FILE"; do
    if [ -e "$target" ]; then
        echo "  removing: $target"
        act rm -f "$target"
    else
        echo "  already absent: $target"
    fi
done

if [ -d "$LIB_DIR" ]; then
    echo "  removing: $LIB_DIR"
    act rm -rf "$LIB_DIR"
else
    echo "  already absent: $LIB_DIR"
fi

if [ "$PURGE" -eq 1 ]; then
    if [ -d "$CONFIG_DIR" ]; then
        echo "  purging config: $CONFIG_DIR"
        act rm -rf "$CONFIG_DIR"
    else
        echo "  already absent: $CONFIG_DIR"
    fi
else
    echo "  keeping config: $CONFIG_DIR (use --purge to remove)"
fi

if [ "$DRY_RUN" -eq 1 ]; then
    echo '[dry-run] would run systemctl --user daemon-reload if available'
elif command -v systemctl >/dev/null 2>&1; then
    systemctl --user daemon-reload 2>/dev/null || true
fi

echo
echo 'System-wide files written with sudo (if any) are not removed here:'
echo '  sudo rm -f /etc/modprobe.d/hid-magicmouse.conf /etc/udev/rules.d/99-stillpad.rules'
