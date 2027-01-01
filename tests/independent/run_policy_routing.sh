#!/bin/sh
set -eu
ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)"
exec unshare -rn python3 "$ROOT/tests/independent/policy_routing.py"
