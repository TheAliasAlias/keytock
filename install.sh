#!/usr/bin/env bash
# Install or remove KeyTock for the current user (no sudo required).
#
#   ./install.sh             install into ~/.local (or $KEYTOCK_PREFIX)
#   ./install.sh --uninstall remove the app, launcher, icon and menu entry
#
# Settings in ~/.config/keytock are kept on uninstall.

set -euo pipefail

APP_ID="io.github.keytock.KeyTock"
SOURCE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PREFIX="${KEYTOCK_PREFIX:-$HOME/.local}"
DATA_DIR="$PREFIX/share/keytock"
BIN_DIR="$PREFIX/bin"
LAUNCHER="$BIN_DIR/keytock"
APPS_DIR="$PREFIX/share/applications"
DESKTOP_FILE="$APPS_DIR/$APP_ID.desktop"
ICON_ROOT="$PREFIX/share/icons/hicolor"
AUTOSTART_FILE="${XDG_CONFIG_HOME:-$HOME/.config}/autostart/$APP_ID.desktop"
TEMPLATE="$SOURCE_DIR/data/$APP_ID.desktop.in"

refresh_caches() {
    if command -v update-desktop-database >/dev/null 2>&1; then
        update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true
    fi
    if command -v gtk-update-icon-cache >/dev/null 2>&1; then
        gtk-update-icon-cache -q -t -f "$ICON_ROOT" >/dev/null 2>&1 || true
    fi
}

ICON_NAMES="keytock-mono keytock-mono-muted"
# Icon names shipped by older KeyTock versions; cleaned up so the menu/tray do
# not keep pointing at the old coloured or black-on-transparent artwork.
LEGACY_ICON_NAMES="keytock keytock-muted keytock-symbolic keytock-muted-symbolic"

_remove_icon_names() {
    local name size
    for name in "$@"; do
        rm -f "$ICON_ROOT/scalable/apps/${name}.svg"
    done
    for size in 24 32 48 64 128 256; do
        for name in "$@"; do
            rm -f "$ICON_ROOT/${size}x${size}/apps/${name}.png"
        done
    done
}

remove_icons() {
    _remove_icon_names $ICON_NAMES $LEGACY_ICON_NAMES
}

uninstall() {
    if [ -L "$LAUNCHER" ] && [ "$(readlink "$LAUNCHER")" = "$DATA_DIR/bin/keytock" ]; then
        rm -f "$LAUNCHER"
    elif [ -f "$LAUNCHER" ] && grep -q "Launcher for KeyTock" "$LAUNCHER" 2>/dev/null; then
        rm -f "$LAUNCHER"
    fi
    rm -f "$DESKTOP_FILE" "$AUTOSTART_FILE"
    remove_icons
    rm -rf "$DATA_DIR"
    refresh_caches
    echo "KeyTock was uninstalled. Your settings in ~/.config/keytock were kept."
}

if [ "${1:-}" = "--uninstall" ]; then
    uninstall
    exit 0
fi
if [ "${1:-}" = "-h" ] || [ "${1:-}" = "--help" ]; then
    sed -n '2,7p' "$0" | sed 's/^# \{0,1\}//'
    exit 0
fi

# ---------------------------------------------------------------------------
# Dependency check
# ---------------------------------------------------------------------------
if ! command -v python3 >/dev/null 2>&1; then
    echo "python3 is required but was not found." >&2
    exit 1
fi

APT_COMMAND="sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-ayatanaappindicator3-0.1 python3-xlib gstreamer1.0-plugins-base gstreamer1.0-plugins-good libpulse0"
required_missing=""
optional_missing=""
check_import() {
    local python_code="$1" package="$2" required="$3"
    if ! python3 -c "$python_code" >/dev/null 2>&1; then
        if [ "$required" = "required" ]; then
            required_missing="$required_missing $package"
        else
            optional_missing="$optional_missing $package"
        fi
    fi
}
check_import "import gi; gi.require_version('Gtk', '3.0'); from gi.repository import Gtk" "python3-gi gir1.2-gtk-3.0" "required"
check_import "import ctypes, ctypes.util; assert ctypes.util.find_library('pulse-simple')" "libpulse0 (or pipewire-pulse / pulseaudio)" "required"
check_import "import gi; gi.require_version('Gst', '1.0'); gi.require_version('GstApp', '1.0'); from gi.repository import Gst, GstApp" "gstreamer1.0-plugins-base gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0" "recommended"
check_import "import gi; gi.require_version('AyatanaAppIndicator3', '0.1'); from gi.repository import AyatanaAppIndicator3" "gir1.2-ayatanaappindicator3-0.1" "optional"
check_import "import Xlib" "python3-xlib (X11 capture fallback)" "optional"

if [ -n "$required_missing" ]; then
    echo "Required packages are missing:$required_missing" >&2
    echo "On Linux Mint / Ubuntu install them with:" >&2
    echo "  $APT_COMMAND" >&2
    exit 1
fi
if [ -n "$optional_missing" ]; then
    echo "Some recommended packages were not found:$optional_missing"
    echo "For the full feature set on Linux Mint / Ubuntu run:"
    echo "  $APT_COMMAND"
    echo
fi

# ---------------------------------------------------------------------------
# Install
# ---------------------------------------------------------------------------
mkdir -p "$DATA_DIR" "$BIN_DIR" "$APPS_DIR" "$PREFIX/share/icons/hicolor/scalable/apps"

for size in 24 32 48 64 128 256; do
    mkdir -p "$ICON_ROOT/${size}x${size}/apps"
done

rm -rf "$DATA_DIR/keytock" "$DATA_DIR/sounds" "$DATA_DIR/assets" "$DATA_DIR/bin"
cp -R "$SOURCE_DIR/keytock" "$DATA_DIR/keytock"
cp -R "$SOURCE_DIR/sounds" "$DATA_DIR/sounds"
cp -R "$SOURCE_DIR/assets" "$DATA_DIR/assets"
cp -R "$SOURCE_DIR/bin" "$DATA_DIR/bin"
cp "$SOURCE_DIR/README.md" "$SOURCE_DIR/LICENSE" "$DATA_DIR/"
find "$DATA_DIR" -type d -name "__pycache__" -prune -exec rm -rf {} + 2>/dev/null || true
find "$DATA_DIR" -type f -name "*.pyc" -delete 2>/dev/null || true
chmod +x "$DATA_DIR/bin/keytock"

# Launcher symlink. Keep any unrelated existing launcher as a backup.
if [ -e "$LAUNCHER" ] && [ ! -L "$LAUNCHER" ]; then
    backup="$LAUNCHER.bak.$(date +%s)"
    mv "$LAUNCHER" "$backup"
    echo "Existing $LAUNCHER was moved to $backup"
fi
ln -sfn "$DATA_DIR/bin/keytock" "$LAUNCHER"

# Icons: the same monochrome white glyph tile used by the tray, menu and window
_remove_icon_names $LEGACY_ICON_NAMES
for name in $ICON_NAMES; do
    cp "$SOURCE_DIR/assets/${name}.svg" "$ICON_ROOT/scalable/apps/${name}.svg"
done
for size in 24 32 48 64 128 256; do
    for name in $ICON_NAMES; do
        cp "$SOURCE_DIR/assets/${name}-${size}.png" "$ICON_ROOT/${size}x${size}/apps/${name}.png"
    done
done

# Desktop entry, written with the absolute launcher path.
if [ ! -f "$TEMPLATE" ]; then
    echo "Missing desktop entry template: $TEMPLATE" >&2
    exit 1
fi
python3 - "$TEMPLATE" "$DESKTOP_FILE" "$LAUNCHER" <<'PY'
import sys
from pathlib import Path

template, destination, launcher = sys.argv[1:4]
safe = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789/._+-=:,@%")
exec_path = launcher.replace("%", "%%")
if exec_path and all(ch in safe for ch in exec_path):
    exec_line = exec_path
else:
    escaped = "".join("\\" + ch if ch in '\\"`$' else ch for ch in exec_path)
    exec_line = f'"{escaped}"'
text = Path(template).read_text(encoding="utf-8").replace("@EXEC@", exec_line)
Path(destination).write_text(text, encoding="utf-8")
PY
chmod 644 "$DESKTOP_FILE"
refresh_caches

echo "KeyTock installed."
echo "  Launcher: $LAUNCHER"
echo "  Menu:     Search for KeyTock in the application menu (Accessories)"
echo "  Data:     $DATA_DIR"
if ! printf '%s' ":$PATH:" | grep -q ":$BIN_DIR:"; then
    echo "  Note: $BIN_DIR is not on your PATH; use the menu entry or the full path above."
fi

if [ "${XDG_SESSION_TYPE:-}" = "wayland" ] && ! id -nG | tr ' ' '\n' | grep -qx input; then
    echo
    echo "Wayland detected. One-time setup is needed before keys are heard outside KeyTock:"
    echo "  sudo usermod -aG input \"$USER\""
    echo "Then log out and log back in, and start KeyTock again."
fi
