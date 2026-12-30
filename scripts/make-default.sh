#!/bin/sh
# Explicit optional action: make BloodSwarm the default handler for .torrent files and magnet links.
set -eu
echo "Previous defaults:"
echo "  application/x-bittorrent: $(xdg-mime query default application/x-bittorrent 2>/dev/null || true)"
echo "  x-scheme-handler/magnet:  $(xdg-mime query default x-scheme-handler/magnet 2>/dev/null || true)"
if ! command -v bloodswarm >/dev/null 2>&1 && [ ! -x "${BLOODSWARM_PREFIX:-$HOME/.local}/bin/bloodswarm" ]; then
  echo "Install BloodSwarm first with scripts/install.sh" >&2; exit 2
fi
xdg-mime default bloodswarm.desktop application/x-bittorrent
xdg-mime default bloodswarm.desktop x-scheme-handler/magnet
echo "New defaults:"
echo "  application/x-bittorrent: $(xdg-mime query default application/x-bittorrent 2>/dev/null || true)"
echo "  x-scheme-handler/magnet:  $(xdg-mime query default x-scheme-handler/magnet 2>/dev/null || true)"
