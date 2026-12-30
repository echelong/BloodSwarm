#!/bin/sh
# Phase 8 endurance/duration tests in an isolated user+network namespace.
# Uses the release worker binary and independent libtorrent reference seeder.
set -eu
ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)"
REF_PY="${BLOODSWARM_REF_PYTHON:-/tmp/refclient-venv/bin/python}"
if [ ! -x "$REF_PY" ]; then
  echo "Reference Python interpreter with libtorrent not found at $REF_PY" >&2
  exit 2
fi
export BS_ENDURANCE_DIR="${BS_ENDURANCE_DIR:-/tmp/bloodswarm-endurance}"
export BLOODSWARM_BIN="${BLOODSWARM_BIN:-$ROOT/bloodswarm}"
mkdir -p "$BS_ENDURANCE_DIR"
exec unshare -rn "$REF_PY" -u "$ROOT/tests/independent/endurance.py"
