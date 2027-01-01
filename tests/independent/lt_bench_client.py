#!/usr/bin/env python3
"""Reference libtorrent client used only by the controlled benchmark.

Runs inside the same isolated client network namespace as BloodSwarm and
downloads the same fixture from the same throttled libtorrent seeder.
"""
import json
import sys
import time
import libtorrent as lt

torrent_path, dest, result_path = sys.argv[1], sys.argv[2], sys.argv[3]

settings = {
    "listen_interfaces": "0.0.0.0:0",
    "enable_dht": False,
    "enable_lsd": False,
    "enable_upnp": False,
    "enable_natpmp": False,
    "enable_outgoing_utp": False,
    "enable_incoming_utp": False,
    "allow_multiple_connections_per_ip": True,
    "upload_rate_limit": 0,
    "download_rate_limit": 0,
    "alert_mask": 0,
}
session = lt.session(settings)
params = lt.add_torrent_params()
params.ti = lt.torrent_info(torrent_path)
params.save_path = dest
total = params.ti.total_size()
start = time.monotonic()
handle = session.add_torrent(params)
# The harness passes an explicit deadline. Keep a 30 s fallback only for the
# original 16 MiB smoke runs; larger fixtures need more than 30 s at 4 MB/s.
deadline = start + float(sys.argv[4]) if len(sys.argv) > 4 else start + 30.0
done = False
first_piece_at = None
while time.monotonic() < deadline:
    st = handle.status()
    if first_piece_at is None and st.total_done > 0:
        first_piece_at = time.monotonic()
    if st.total_done >= total and st.is_seeding:
        done = True
        break
    if st.total_done >= total and st.paused is False:
        # All bytes present; wait briefly for hash completion.
        time.sleep(0.1)
        st2 = handle.status()
        if st2.total_done >= total:
            done = True
            break
    time.sleep(0.01)
elapsed = time.monotonic() - start
st = handle.status()
result = {
    "client": "libtorrent " + lt.__version__,
    "ok": bool(done),
    "elapsed_ms": int(elapsed * 1000),
    "downloaded_bytes": int(st.total_done),
    "total_bytes": int(total),
    "avg_speed_bps": int(st.total_done / elapsed) if elapsed > 0 else 0,
    "payload_download": int(st.total_payload_download),
    "payload_upload": int(st.total_payload_upload),
    "state": int(st.state),
    "err": st.errc.message(),
    "num_peers": int(st.num_peers),
    "is_seeding": bool(st.is_seeding),
    "tracker_requests": int(getattr(handle, "num_known_peers", lambda: -1)()) if False else -1,
}
try:
    session.abort()
except Exception:
    pass
with open(result_path, "w") as f:
    json.dump(result, f, indent=2)
sys.exit(0 if done else 1)
