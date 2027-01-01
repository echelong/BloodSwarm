#!/bin/sh
set -eu
ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)"
REF_PY="${BLOODSWARM_REF_PYTHON:-/tmp/refclient-venv/bin/python}"
export BS_EVIDENCE_DIR="${BS_EVIDENCE_DIR:-/tmp/bloodswarm-tracker-repro}"
mkdir -p "$BS_EVIDENCE_DIR"
exec unshare -rn "$REF_PY" "$ROOT/tests/independent/tracker_accounting_repro.py"
