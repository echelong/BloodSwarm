#!/bin/sh
set -eu
ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)"
REF_PY="${BLOODSWARM_REF_PYTHON:-/tmp/refclient-venv/bin/python}"
export BS_HASH_EVIDENCE_DIR="${BS_HASH_EVIDENCE_DIR:-/tmp/bloodswarm-hash-flow-evidence}"
mkdir -p "$BS_HASH_EVIDENCE_DIR"
exec unshare -rn "$REF_PY" "$ROOT/tests/independent/hash_flow_test.py"
