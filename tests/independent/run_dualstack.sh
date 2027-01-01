#!/bin/sh
set -eu
ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)"
export BS_EVIDENCE_DIR="${BS_EVIDENCE_DIR:-/tmp/bloodswarm-dualstack}"
mkdir -p "$BS_EVIDENCE_DIR"
exec unshare -rn python3 "$ROOT/tests/independent/dualstack.py"
