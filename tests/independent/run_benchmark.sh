#!/bin/sh
# Controlled benchmark: BloodSwarm vs libtorrent in an isolated network namespace.
set -eu
ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)"
REF_PY="${BLOODSWARM_REF_PYTHON:-/tmp/refclient-venv/bin/python}"
if [ ! -x "$REF_PY" ]; then
  echo "Reference Python interpreter with libtorrent not found at $REF_PY" >&2
  exit 2
fi
export BS_BENCH_DIR="${BS_BENCH_DIR:-/tmp/bloodswarm-benchmark}"
mkdir -p "$BS_BENCH_DIR"
exec unshare -rn "$REF_PY" "$ROOT/tests/independent/benchmark.py"
