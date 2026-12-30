#!/bin/sh
# KDE interactive UI + production worker integration test (isolated TUN).
# Requires an active KDE Wayland session with kdotool/ydotool/spectacle and no
# other BloodSwarm window open. kdotool/ydotool/spectacle run on the host
# (Outside unshare) because their desktop D-Bus calls are blocked inside the
# unshared user namespace.
set -eu
ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)"
REF_PY="${BLOODSWARM_REF_PYTHON:-/tmp/refclient-venv/bin/python}"
if [ ! -x "$REF_PY" ]; then
  echo "Reference Python interpreter with libtorrent not found at $REF_PY" >&2
  exit 2
fi
export BS_UI_EVIDENCE_DIR="${BS_UI_EVIDENCE_DIR:-/tmp/bloodswarm-ui-test}"
mkdir -p "$BS_UI_EVIDENCE_DIR"
rm -f "$BS_UI_EVIDENCE_DIR/host_done" "$BS_UI_EVIDENCE_DIR/host_result.json" "$BS_UI_EVIDENCE_DIR/ready.json"
printf 'nameserver 198.51.100.5\n' > "$BS_UI_EVIDENCE_DIR/resolv.conf"
# Mount namespace with a test-only /etc/resolv.conf so the production worker
# (no test_mode) resolves the HTTPS tracker through the bound tunnel resolver.
unshare -rmn sh -c 'mount --bind "$1" /etc/resolv.conf && exec "$2" -u "$3"' sh "$BS_UI_EVIDENCE_DIR/resolv.conf" "$REF_PY" "$ROOT/tests/independent/ui_worker_test.py" > "$BS_UI_EVIDENCE_DIR/harness.log" 2>&1 &
HARNESS_PID=$!
set +e
python3 "$ROOT/tests/independent/ui_worker_host.py"
HOST_RC=$?
wait "$HARNESS_PID"
HARNESS_RC=$?
set -e
cat "$BS_UI_EVIDENCE_DIR/harness.log"
echo "host_rc=$HOST_RC harness_rc=$HARNESS_RC"
[ "$HOST_RC" -eq 0 ] && [ "$HARNESS_RC" -eq 0 ]
