#!/bin/sh
# BloodSwarm user-local installer. No root. Preserves downloads, settings and defaults.
set -eu

SELF_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
if [ -x "$SELF_DIR/bloodswarm" ] && [ -f "$SELF_DIR/packaging/bloodswarm.desktop.in" ]; then
  PKG=$SELF_DIR; BIN=$PKG/bloodswarm; ICONS=$PKG/assets/icons; LIB=$PKG/lib/libwgpu_native.so; DESK=$PKG/packaging/bloodswarm.desktop.in; SVGM=$PKG/assets/bloodswarm.svg
elif [ -f "$SELF_DIR/../packaging/bloodswarm.desktop.in" ]; then
  ROOT=$(CDPATH= cd -- "$SELF_DIR/.." && pwd)
  PKG=$ROOT; BIN=${BLOODSWARM_BIN:-$ROOT/bloodswarm}; ICONS=$ROOT/assets/icons; LIB=$ROOT/.native/wgpu/lib/libwgpu_native.so; DESK=$ROOT/packaging/bloodswarm.desktop.in; SVGM=$ROOT/assets/bloodswarm.svg
else
  echo "install.sh: cannot find the BloodSwarm package next to this script" >&2; exit 2
fi

PREFIX="${BLOODSWARM_PREFIX:-$HOME/.local}"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
BINDIR="$PREFIX/bin"
LIBDIR="$PREFIX/lib"
APPDIR="$DATA/applications"
ICONROOT="$DATA/icons/hicolor"

[ -x "$BIN" ] || { echo "install.sh: missing binary $BIN" >&2; exit 2; }
[ -f "$LIB" ] || { echo "install.sh: missing runtime library $LIB" >&2; exit 2; }

# Remember the current handlers. The desktop cache refresh can change fallback order,
# so the previous defaults are written back explicitly to keep them unchanged.
PREV_TOR=$(xdg-mime query default application/x-bittorrent 2>/dev/null || true)
PREV_MAG=$(xdg-mime query default x-scheme-handler/magnet 2>/dev/null || true)

mkdir -p "$BINDIR" "$LIBDIR" "$APPDIR" "$ICONROOT"
install -m 0755 "$BIN" "$BINDIR/bloodswarm"
install -m 0644 "$LIB" "$LIBDIR/libwgpu_native.so"

for s in 16 32 48 128 256; do
  mkdir -p "$ICONROOT/${s}x${s}/apps"
  install -m 0644 "$ICONS/bloodswarm-$s.png" "$ICONROOT/${s}x${s}/apps/bloodswarm.png"
done
mkdir -p "$ICONROOT/scalable/apps"
if [ -f "$SVGM" ]; then install -m 0644 "$SVGM" "$ICONROOT/scalable/apps/bloodswarm.svg"; fi

TMPD=$(mktemp)
trap 'rm -f "$TMPD" "$TMPL"' EXIT
sed "s|@EXEC@|$BINDIR/bloodswarm|g" "$DESK" > "$TMPD"
install -m 0644 "$TMPD" "$APPDIR/bloodswarm.desktop"
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$APPDIR" >/dev/null 2>&1 || true
if [ -n "$PREV_TOR" ] && [ "$PREV_TOR" != "bloodswarm.desktop" ]; then xdg-mime default "$PREV_TOR" application/x-bittorrent >/dev/null 2>&1 || true; fi
if [ -n "$PREV_MAG" ] && [ "$PREV_MAG" != "bloodswarm.desktop" ]; then xdg-mime default "$PREV_MAG" x-scheme-handler/magnet >/dev/null 2>&1 || true; fi
command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -f -t "$ICONROOT" >/dev/null 2>&1 || true

# Desktop launcher: one file only, unrelated shortcuts are left untouched.
DESKTOP_DIR=$(xdg-user-dir DESKTOP 2>/dev/null || true)
[ -n "$DESKTOP_DIR" ] || DESKTOP_DIR="$HOME/Desktop"
TMPL=""
if [ -d "$DESKTOP_DIR" ] && [ -w "$DESKTOP_DIR" ]; then
  TMPL=$(mktemp)
  sed "s|@EXEC@|$BINDIR/bloodswarm|g" "$DESK" > "$TMPL"
  install -m 0755 "$TMPL" "$DESKTOP_DIR/bloodswarm.desktop"
  if command -v gio >/dev/null 2>&1; then
    gio set -t string "$DESKTOP_DIR/bloodswarm.desktop" metadata::trusted true >/dev/null 2>&1 || true
  fi
  echo "Launcher: $DESKTOP_DIR/bloodswarm.desktop"
  if command -v gio >/dev/null 2>&1; then
    tval=$(gio info -a metadata::trusted "$DESKTOP_DIR/bloodswarm.desktop" 2>/dev/null | awk '/metadata::trusted/ {print $2}')
    if [ "$tval" = "true" ]; then echo "Trust: metadata::trusted=true"; else echo "Trust: set executable bit; if KDE asks, right-click the launcher and choose Allow Launching."; fi
  fi
else
  echo "Launcher: desktop folder not writable or missing; skipped"
fi

echo "Installed BloodSwarm to $BINDIR/bloodswarm"
echo "Runtime library: $LIBDIR/libwgpu_native.so"
echo "Desktop entry: $APPDIR/bloodswarm.desktop"
echo "MIME support registered for application/x-bittorrent and x-scheme-handler/magnet."
echo "Existing defaults preserved: bittorrent=${PREV_TOR:-none}, magnet=${PREV_MAG:-none}"
echo "Optional: run scripts/make-default.sh to make BloodSwarm the default handler."
