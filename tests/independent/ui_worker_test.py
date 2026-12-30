#!/usr/bin/env python3
"""Harness side of the KDE interactive integration test.

Runs inside unshare -rn: sets up isolated genuine TUN network, HTTPS tracker
(test CA), bound test DNS, libtorrent seeder, and launches the production UI
window with the fixture .torrent. The host-side driver (ui_worker_host.py)
drives the real KDE window with kdotool/ydotool because kdotool's D-Bus calls
are blocked inside the unshared user namespace. Communication is via files in
BS_UI_EVIDENCE_DIR (ready/host_done/host_result.json).
"""
import hashlib
import json
import os
import re
import signal
import ssl
import subprocess
import threading
import time
from pathlib import Path

import verify
from verify import (
    TestNetwork, Proxy, Tracker, ReferenceSeeder, make_fixture,
    BS_IP, HTTPS_TRACKER_HOST, REPO, tree_files,
)
from testns import DnsServer

# Public TEST-NET-2 addresses let the production UI worker (no test_mode) pass
# its non-private endpoint policy while still using the isolated TUN network.
PUB_SEED = "198.51.100.2"
PUB_TRACKER = "198.51.100.3"
PUB_PROXY = "198.51.100.4"
PUB_DNS = "198.51.100.5"
verify.PROXY_IP = PUB_PROXY
verify.SEED_IP = PUB_SEED

OUT = Path(os.environ.get("BS_UI_EVIDENCE_DIR", "/tmp/bs-ui-test"))
OUT.mkdir(parents=True, exist_ok=True)
BIN = Path(os.environ.get("BLOODSWARM_BIN", str(REPO / "bloodswarm")))
SHOTS = OUT / "shots"
SHOTS.mkdir(exist_ok=True)
CHECKS = []
RESULT = {}


def check(name, cond, detail=None):
    CHECKS.append({"name": name, "ok": bool(cond), "detail": detail})
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f" :: {detail}"), flush=True)


def parse_status(text):
    out = {}
    for ln in text.splitlines():
        if "=" in ln:
            k, v = ln.split("=", 1)
            out[k] = v
    return out


def read_status(base):
    files = sorted((base / "state" / "bloodswarm" / "jobs").glob("*/status.txt"))
    if not files:
        return {}, None
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return parse_status(files[0].read_text()), files[0].parent


def main():
    for p in (OUT / "host_done", OUT / "host_result.json", OUT / "ready.json"):
        try:
            p.unlink()
        except FileNotFoundError:
            pass
    net = TestNetwork()
    cert_dir = OUT / "certs"
    cert_dir.mkdir(exist_ok=True)
    ca_key, ca_pem = cert_dir / "ca.key", cert_dir / "ca.pem"
    srv_key, srv_csr, srv_pem = cert_dir / "tracker.key", cert_dir / "tracker.csr", cert_dir / "tracker.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(ca_key), "-out", str(ca_pem), "-days", "2", "-subj", "/CN=BloodSwarm UI Test CA"], check=True, capture_output=True)
    subprocess.run(["openssl", "req", "-newkey", "rsa:2048", "-nodes", "-keyout", str(srv_key), "-out", str(srv_csr), "-subj", f"/CN={HTTPS_TRACKER_HOST}"], check=True, capture_output=True)
    ext = cert_dir / "ext.cnf"
    ext.write_text(f"subjectAltName=DNS:{HTTPS_TRACKER_HOST}\n")
    subprocess.run(["openssl", "x509", "-req", "-in", str(srv_csr), "-CA", str(ca_pem), "-CAkey", str(ca_key), "-CAcreateserial", "-out", str(srv_pem), "-days", "2", "-extfile", str(ext)], check=True, capture_output=True)
    ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ssl_ctx.load_cert_chain(str(srv_pem), str(srv_key))
    # Add public TEST-NET-2 aliases to the parent dummy0 so the production
    # endpoint policy (which rejects RFC1918) allows tracker/peer connections.
    for ip in (PUB_SEED, PUB_TRACKER, PUB_PROXY, PUB_DNS):
        subprocess.run(["ip", "addr", "replace", f"{ip}/32", "dev", "dummy0"], check=True, capture_output=True)
    dns = DnsServer(bind_ip=PUB_DNS, records={("A", HTTPS_TRACKER_HOST): PUB_TRACKER})
    proxy = Proxy(inject_request=False, seed_port=7190)
    proxy.throttle_bps = 50000
    tracker = Tracker((PUB_PROXY, proxy.port), bind_ip=PUB_TRACKER, ssl_context=ssl_ctx, scheme="https", url_host=HTTPS_TRACKER_HOST, interval=15)
    fixture_root = OUT / "fixture"
    fixture_root.mkdir(exist_ok=True)
    manifest, expected = make_fixture(fixture_root, tracker.url, files=[("ui.bin", 600000)], name="uiswarm")
    seeder = ReferenceSeeder(manifest, OUT / "seeder_status.json", port=7190)
    seeder.start()
    time.sleep(0.9)

    base = OUT / "ui-home"
    for d in ("Downloads", "cfg", "state", "data"):
        (base / d).mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env.update({
        "HOME": str(base),
        "XDG_CONFIG_HOME": str(base / "cfg"),
        "XDG_STATE_HOME": str(base / "state"),
        "XDG_DATA_HOME": str(base / "data"),
        "LD_LIBRARY_PATH": str(REPO / ".native" / "wgpu" / "lib") + ":" + env.get("LD_LIBRARY_PATH", ""),
        "SSL_CERT_FILE": str(ca_pem),
    })
    holder = {}

    def run_ui():
        try:
            holder["run"] = net.run_blood([str(BIN), str(manifest["torrent_path"])], env, str(REPO), timeout=180)
        except Exception as exc:
            holder["error"] = repr(exc)

    t = threading.Thread(target=run_ui, daemon=True)
    t.start()
    try:
        # Give the UI process time to open its window, then signal the host driver.
        time.sleep(3.0)
        (OUT / "ready.json").write_text(json.dumps({"base": str(base), "torrent": manifest["torrent_path"], "expected_sha": hashlib.sha256(expected["ui.bin"]).hexdigest()}))
        deadline = time.time() + 120
        while time.time() < deadline and not (OUT / "host_done").exists():
            time.sleep(0.25)
        time.sleep(0.4)
        host = json.loads((OUT / "host_result.json").read_text()) if (OUT / "host_result.json").exists() else {"checks": [], "result": {}}
        RESULT["host"] = host.get("result", {})
        for c in host.get("checks", []):
            check(c["name"], c["ok"], c.get("detail"))
        fst, _ = read_status(base)
        RESULT["final_status"] = {k: fst.get(k) for k in ("state", "running", "pieces_verified", "pieces_selected", "verified_bytes", "total_download_bytes", "completed_reported", "file_payload_bytes_sent", "piece_msgs_sent", "listening_sockets", "tracker_status", "error")}
        final_files = tree_files(base / "Downloads")
        check("ui: completed file matches expected SHA-256 in isolated Downloads", final_files.get("ui.bin") == expected["ui.bin"], {"keys": sorted(final_files.keys()), "len": len(final_files.get("ui.bin", b""))})
        check("ui: zero payload upload across UI-driven transfer", fst.get("file_payload_bytes_sent") == "0" and fst.get("piece_msgs_sent") == "0", fst.get("file_payload_bytes_sent"))
        with tracker.lock:
            recs = list(tracker.records)
        RESULT["tracker_records"] = recs
        check("ui: tracker observed started and completed announces with uploaded=0 and port=0",
              any(r["event"] == "started" and r["uploaded"] == 0 and r["port"] == 0 for r in recs) and
              any(r["event"] == "completed" and r["uploaded"] == 0 and r["port"] == 0 for r in recs),
              recs[-8:])
        pd = proxy.stats.snapshot()
        check("ui: protocol proxy saw only allowed client messages and zero client payload bytes",
              pd.get("c2s_forbidden_msgs") == 0 and pd.get("c2s_piece_payload_bytes") == 0 and pd.get("c2s_disallowed_msgs") == 0,
              {"c2s_msgs": pd.get("c2s_msgs"), "payload": pd.get("c2s_piece_payload_bytes")})
        RESULT["proxy"] = {"c2s_msgs": pd.get("c2s_msgs"), "c2s_piece_payload_bytes": pd.get("c2s_piece_payload_bytes"), "s2c_piece_frames": pd.get("s2c_piece_frames")}
    finally:
        # Close the UI process spawned in the client namespace by PID from cmdline.
        for entry in os.listdir("/proc"):
            if not entry.isdigit():
                continue
            try:
                cmd = Path(f"/proc/{entry}/cmdline").read_bytes().split(b"\0")
            except OSError:
                continue
            if any(x == str(BIN).encode() for x in cmd) and not any(b"--bloodswarm-worker" in x for x in cmd):
                try:
                    os.kill(int(entry), signal.SIGTERM)
                except OSError:
                    pass
        t.join(timeout=5)
        try: seeder.stop()
        except Exception: pass
        try: proxy.stop()
        except Exception: pass
        try: tracker.stop()
        except Exception: pass
        try: dns.stop()
        except Exception: pass
        try: net.stop()
        except Exception: pass
    failed = [c for c in CHECKS if not c["ok"]]
    report = {"ok": len(failed) == 0, "checks": CHECKS, "failed": failed, "result": RESULT}
    (OUT / "ui_worker.json").write_text(json.dumps(report, indent=2, default=str))
    print(f"UI_WORKER {len(CHECKS) - len(failed)}/{len(CHECKS)} checks passed", flush=True)
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
