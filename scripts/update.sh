#!/bin/sh
# Reinstall BloodSwarm from this directory or from a release tarball.
# Usage: scripts/update.sh [bloodswarm-VERSION-linux-x86_64.tar.gz]
set -eu
SELF_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
if [ $# -ge 1 ]; then
  TARBALL=$1
  TMP=$(mktemp -d)
  trap 'rm -rf "$TMP"' EXIT
  tar -xzf "$TARBALL" -C "$TMP"
  INNER=$(find "$TMP" -maxdepth 2 -name install.sh | head -n 1)
  [ -n "$INNER" ] || { echo "update.sh: install.sh not found in archive" >&2; exit 2; }
  sh "$INNER"
else
  sh "$SELF_DIR/install.sh"
fi
echo "Update complete. Settings and downloads were preserved."
