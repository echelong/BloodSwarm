#!/bin/sh
# Remove the BloodSwarm user installation. Downloads and settings are preserved unless --purge is given.
set -eu
PREFIX="${BLOODSWARM_PREFIX:-$HOME/.local}"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
BINDIR="$PREFIX/bin"; LIBDIR="$PREFIX/lib"; APPDIR="$DATA/applications"; ICONROOT="$DATA/icons/hicolor"
DESKTOP_DIR=$(xdg-user-dir DESKTOP 2>/dev/null || true); [ -n "$DESKTOP_DIR" ] || DESKTOP_DIR="$HOME/Desktop"

rm -f "$BINDIR/bloodswarm" "$LIBDIR/libwgpu_native.so" "$APPDIR/bloodswarm.desktop"
rm -f "$DESKTOP_DIR/bloodswarm.desktop"
rm -f "${XDG_CONFIG_HOME:-$HOME/.config}/autostart/bloodswarm.desktop"
for s in 16 32 48 128 256; do rm -f "$ICONROOT/${s}x${s}/apps/bloodswarm.png"; done
rm -f "$ICONROOT/scalable/apps/bloodswarm.svg"

# Remove only our own association lines, keeping every other handler and default intact.
for f in "${XDG_CONFIG_HOME:-$HOME/.config}/mimeapps.list" "$DATA/applications/mimeapps.list"; do
  if [ -f "$f" ] && grep -q '=bloodswarm\.desktop' "$f" 2>/dev/null; then
    tmp=$(mktemp); grep -v '=bloodswarm\.desktop' "$f" > "$tmp" || true; cat "$tmp" > "$f"; rm -f "$tmp"
  fi
done
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$APPDIR" >/dev/null 2>&1 || true
command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -f -t "$ICONROOT" >/dev/null 2>&1 || true

if [ "${1:-}" = "--purge" ]; then
  rm -rf "${XDG_CONFIG_HOME:-$HOME/.config}/bloodswarm" "${XDG_STATE_HOME:-$HOME/.local/state}/bloodswarm"
  echo "Purged BloodSwarm settings and state. Downloaded files were not touched."
else
  echo "Removed BloodSwarm. Downloaded files, settings and library state were preserved."
fi
