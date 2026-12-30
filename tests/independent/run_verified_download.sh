#!/bin/sh
# Independent download-only verification against a reference BitTorrent seeder.
# Test dependency: libtorrent Python bindings (not used by BloodSwarm itself).
# Runs in a private user+network namespace with dummy0 only; no host network access.
set -eu
ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)"
REF_PY="${BLOODSWARM_REF_PYTHON:-/tmp/refclient-venv/bin/python}"
if [ ! -x "$REF_PY" ]; then
  echo "Reference Python interpreter with libtorrent not found at $REF_PY" >&2
  echo "Setup: python3.12 -m venv /tmp/refclient-venv && /tmp/refclient-venv/bin/pip install libtorrent" >&2
  exit 2
fi
export BS_EVIDENCE_DIR="${BS_EVIDENCE_DIR:-/tmp/bloodswarm-independent-evidence}"
mkdir -p "$BS_EVIDENCE_DIR"
exec unshare -rn "$REF_PY" "$ROOT/tests/independent/verify.py"
