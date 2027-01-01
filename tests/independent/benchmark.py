#!/usr/bin/env python3
"""Controlled throughput benchmark: BloodSwarm download engine vs libtorrent.

Both clients run inside the same isolated client network namespace (genuine TUN
devices and user-space forwarding) and download the same 16 MiB fixture from the
same libtorrent seeder with the same upload throttle. No host network is touched.
This is a local controlled-swarm benchmark, not an internet speed claim.

Run via tests/independent/run_benchmark.sh (uses unshare -rn).
"""
import hashlib
import json
import os
import random
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from testns import TestNetwork

try:
    import libtorrent as lt
except Exception as exc:
    print(json.dumps({"ok": False, "error": f"libtorrent is required: {exc}"}))
    sys.exit(2)

REPO = Path(__file__).resolve().parents[2]
SEED_IP = "10.99.0.2"
TRACKER_IP = "10.99.0.3"
PROXY_IP = "10.99.0.4"
BS_IP = "10.99.0.1"
SEED_PORT = 6881
SIZE = int(os.environ.get("BS_BENCH_SIZE", str(16 * 1024 * 1024)))
ITERS = int(os.environ.get("BS_BENCH_ITERS", "1"))
PIECE_LEN = 262144
NAME = "bench.bin"
REF_PY = os.environ.get("BLOODSWARM_REF_PYTHON", "/tmp/refclient-venv/bin/python")


def bencode(value):
    if isinstance(value, int):
        return b"i" + str(value).encode() + b"e"
    if isinstance(value, bytes):
        return str(len(value)).encode() + b":" + value
    if isinstance(value, str):
        return bencode(value.encode())
    if isinstance(value, list):
        return b"l" + b"".join(bencode(v) for v in value) + b"e"
    if isinstance(value, dict):
        items = sorted((k.encode() if isinstance(k, str) else k, v) for k, v in value.items())
        return b"d" + b"".join(bencode(k) + bencode(v) for k, v in items) + b"e"
    raise TypeError(type(value))


def make_fixture(root: Path, tracker_url: str):
    seed_root = root / "seed_data"
    seed_root.mkdir(parents=True)
    rng = random.Random(0xB3)
    hasher = hashlib.sha256()
    pieces = b""
    path = seed_root / NAME
    remaining = SIZE
    with path.open("wb") as fh:
        while remaining > 0:
            n = PIECE_LEN if remaining > PIECE_LEN else remaining
            chunk = rng.randbytes(n)
            fh.write(chunk)
            hasher.update(chunk)
            pieces += hashlib.sha1(chunk).digest()
            remaining -= n
    info = {"length": SIZE, "name": NAME, "piece length": PIECE_LEN, "pieces": pieces}
    torrent_path = root / "bench.torrent"
    torrent_path.write_bytes(bencode({"announce": tracker_url, "info": info}))
    seed_torrent_path = root / "bench_seed.torrent"
    seed_torrent_path.write_bytes(bencode({"announce": tracker_url.replace("/announce", "/seed"), "info": info}))
    return {
        "torrent_path": str(torrent_path),
        "seed_torrent_path": str(seed_torrent_path),
        "seed_root": str(seed_root),
        "name": NAME,
        "total_size": SIZE,
        "sha256": hasher.hexdigest(),
        "pieces": SIZE // PIECE_LEN,
    }


class BenchSeeder:
    def __init__(self, manifest, upload_limit, port=SEED_PORT):
        self.manifest = manifest
        settings = {
            "listen_interfaces": f"0.0.0.0:{port}",
            "enable_dht": False,
            "enable_lsd": False,
            "enable_upnp": False,
            "enable_natpmp": False,
            "enable_outgoing_utp": False,
            "enable_incoming_utp": False,
            "allow_multiple_connections_per_ip": True,
            "upload_rate_limit": int(upload_limit),
            "local_upload_rate_limit": int(upload_limit),
            "download_rate_limit": 0,
            "local_download_rate_limit": 0,
            "alert_mask": 0,
        }
        self.session = lt.session(settings)
        params = lt.add_torrent_params()
        params.ti = lt.torrent_info(manifest.get("seed_torrent_path", manifest["torrent_path"]))
        params.save_path = manifest["seed_root"]
        params.flags |= lt.torrent_flags.seed_mode
        self.handle = self.session.add_torrent(params)
        deadline = time.time() + 10
        while time.time() < deadline:
            st = self.handle.status()
            if st.is_seeding:
                break
            time.sleep(0.05)
        st = self.handle.status()
        if not st.is_seeding:
            raise RuntimeError(f"seeder did not start: state={st.state} err={st.errc.message()}")

    def snapshot(self):
        st = self.handle.status()
        return {"total_upload": int(st.total_upload), "payload_upload": int(st.total_payload_upload),
                "num_peers": int(st.num_peers)}

    def stop(self):
        try:
            self.session.abort()
        except Exception:
            pass


class BenchProxy:
    """Plain TCP relay from the isolated client netns to the libtorrent seeder.

    libtorrent binds its listener to specific interfaces via SO_BINDTODEVICE, so
    TUN-forwarded connections reach it through this local relay. Both benchmark
    clients use the same relay and the same seeder.
    """
    def __init__(self, seed_port=SEED_PORT):
        self.seed_port = seed_port
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.listener.bind((PROXY_IP, 0))
        self.listener.listen(8)
        self.port = self.listener.getsockname()[1]
        self.running = True
        self.connections = 0
        self.c2s_bytes = 0
        self.s2c_bytes = 0
        self.first_c2s = b""
        self.first_s2c = b""
        self.log = []
        self.thread = threading.Thread(target=self._accept_loop, daemon=True)
        self.thread.start()

    def _accept_loop(self):
        self.listener.settimeout(0.3)
        while self.running:
            try:
                cs, _ = self.listener.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                ss = socket.create_connection((SEED_IP, self.seed_port), timeout=5)
            except OSError:
                cs.close()
                continue
            self.connections += 1
            cs.settimeout(None)
            ss.settimeout(None)

            def pump(a, b, direction):
                try:
                    while True:
                        data = a.recv(65536)
                        if not data:
                            break
                        if direction == "c2s":
                            self.c2s_bytes += len(data)
                            if len(self.first_c2s) < 136:
                                self.first_c2s += data[:136 - len(self.first_c2s)]
                        else:
                            self.s2c_bytes += len(data)
                            if len(self.first_s2c) < 136:
                                self.first_s2c += data[:136 - len(self.first_s2c)]
                        b.sendall(data)
                    self.log.append({"dir": direction, "event": "eof"})
                except OSError as exc:
                    self.log.append({"dir": direction, "event": "err", "err": str(exc)})
                finally:
                    try:
                        b.shutdown(socket.SHUT_WR)
                    except OSError:
                        pass

            t1 = threading.Thread(target=pump, args=(cs, ss, "c2s"), daemon=True)
            t2 = threading.Thread(target=pump, args=(ss, cs, "s2c"), daemon=True)
            t1.start()
            t2.start()

    def stop(self):
        self.running = False
        try:
            self.listener.close()
        except OSError:
            pass


class BenchTracker:
    def __init__(self, peer_port, peer_ip=PROXY_IP):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def do_GET(self):
                self.server.requests += 1
                if self.path.startswith("/seed"):
                    # Do not hand the proxy back to the seeder (avoids self-connect).
                    body = b"d8:intervali60e5:peers0:e"
                else:
                    peers = bytes(int(x) for x in peer_ip.split(".")) + struct.pack("!H", peer_port)
                    body = b"d8:intervali60e5:peers6:" + peers + b"e"
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.requests = 0
        outer = self
        Handler.server = outer
        self.server = ThreadingHTTPServer((TRACKER_IP, 0), Handler)
        self.server.requests = 0
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self):
        return f"http://{TRACKER_IP}:{self.port}/announce"

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


def parse_time_file(path: Path):
    try:
        lines = [ln.strip() for ln in path.read_text().splitlines() if ln.strip()]
        parts = lines[-1].split()
        return {"wall_s": float(parts[0]), "user_s": float(parts[1]), "sys_s": float(parts[2]), "max_rss_kb": int(parts[3])}
    except Exception as exc:
        return {"error": str(exc)}


def main():
    evidence_dir = Path(os.environ.get("BS_BENCH_DIR", tempfile.mkdtemp(prefix="bs-bench-")))
    evidence_dir.mkdir(parents=True, exist_ok=True)
    fixture_root = evidence_dir / "fixture"
    fixture_root.mkdir(exist_ok=True)
    net = TestNetwork()
    proxy = BenchProxy()
    tracker = BenchTracker(proxy.port, PROXY_IP)
    manifest = make_fixture(fixture_root, tracker.url)
    binary = REPO / "bloodswarm"
    if not binary.is_file():
        print(json.dumps({"ok": False, "error": f"release binary not found: {binary}"}))
        net.stop()
        tracker.stop()
        return 2
    helper = Path(__file__).resolve().parent / "lt_bench_client.py"
    env_base = dict(os.environ)
    results = {"benchmark": "BloodSwarm worker engine vs libtorrent reference client",
               "fixture": {"size": SIZE, "piece_length": PIECE_LEN, "pieces": manifest["pieces"], "files": 1},
               "network": "isolated user+net namespace; client TUN tun0 + alt0, server dummy0; same seeder, tracker, throttle",
               "runs": []}
    try:
        conditions = [("throttled_4MBps", 4_000_000), ("uncapped", 0)]
        run_idx = 0
        for iter_idx in range(ITERS):
          for label, limit in conditions:
            # Alternate client order each iteration.
            order = ("bloodswarm", "libtorrent") if iter_idx % 2 == 0 else ("libtorrent", "bloodswarm")
            label = f"{label}_iter{iter_idx+1}"
            run_idx += 1
            seed_port = SEED_PORT + run_idx * 8
            proxy.seed_port = seed_port
            seeder = BenchSeeder(manifest, limit, port=seed_port)
            # Give the libtorrent seeder session time to finish starting its listener.
            time.sleep(1.5)
            # BloodSwarm worker run.
            bjob = evidence_dir / f"job_{label}"
            bjob.mkdir(exist_ok=True)
            bdest = evidence_dir / f"dest_blood_{label}"
            (bjob / "request.txt").write_text("\n".join([
                "mode=download", f"dest={bdest}", "device=tun0", f"local_ip={BS_IP}",
                f"torrent_path={manifest['torrent_path']}", f"tracker={tracker.url}",
                "max_peers=8", "inactivity_ms=60000", "test_mode=1", "allow_http=1", "allow_private=1",
            ]) + "\n")
            btime = evidence_dir / f"time_blood_{label}.txt"
            benv = dict(env_base)
            benv["BLOODSWARM_TEST_HARNESS"] = "1"
            libdir = str(REPO / ".native" / "wgpu" / "lib")
            benv["LD_LIBRARY_PATH"] = libdir + (":" + env_base["LD_LIBRARY_PATH"] if env_base.get("LD_LIBRARY_PATH") else "")
            seeder_before = seeder.snapshot()
            timeout_s = max(180, int(SIZE / max(limit, 1_000_000)) + 120) if limit else max(180, int(SIZE / 5_000_000) + 120)
            def run_blood():
                return net.run_blood(
                    ["/usr/bin/time", "-f", "%e %U %S %M", "-o", str(btime), str(binary), "--bloodswarm-worker", str(bjob)],
                    benv, str(REPO), timeout=timeout_s,
                )
            def run_lt():
                return net.run_blood(
                    ["/usr/bin/time", "-f", "%e %U %S %M", "-o", str(ltime), REF_PY, str(helper),
                     manifest["torrent_path"], str(ldest), str(lresult), str(timeout_s)],
                    env_base, str(REPO), timeout=timeout_s,
                )
            ldest = evidence_dir / f"dest_libtorrent_{label}"
            lresult = evidence_dir / f"result_libtorrent_{label}.json"
            ltime = evidence_dir / f"time_libtorrent_{label}.txt"
            if order[0] == "libtorrent":
                seeder_before_lt = seeder.snapshot()
                lres = run_lt()
                seeder_after_lt = seeder.snapshot()
            seeder_before = seeder.snapshot()
            bres = run_blood()
            seeder_after = seeder.snapshot()
            bst = {}
            try:
                for ln in (bjob / "status.txt").read_text().splitlines():
                    if "=" in ln:
                        k, v = ln.split("=", 1)
                        bst[k] = v
            except Exception:
                pass
            bfile = bdest / NAME
            bsha = hashlib.sha256(bfile.read_bytes()).hexdigest() if bfile.is_file() else ""
            results["runs"].append({
                "label": label, "client": "BloodSwarm 0.3.0-alpha.2 engine (worker mode)",
                "throttle_bps": limit, "exit_code": bres.get("exit_code"),
                "status": {k: bst.get(k) for k in ("state", "elapsed_ms", "downloaded_bytes", "verified_bytes",
                                                     "total_download_bytes", "avg_speed_bps", "peak_speed_bps",
                                                     "sources_connected", "completed_reported", "file_payload_bytes_sent",
                                                     "control_bytes_sent", "tracker_status")},
                "process": parse_time_file(btime), "sha256_ok": bsha == manifest["sha256"],
                "stderr": bres.get("stderr", "")[-300:],
                "seeder_before": seeder_before, "seeder_after": seeder_after,
            })
            # libtorrent reference run, skipped here when it already ran first.
            if order[0] != "libtorrent":
                seeder_before_lt = seeder.snapshot()
                lres = run_lt()
                seeder_after_lt = seeder.snapshot()
            seeder_before = seeder_before_lt
            seeder_after = seeder_after_lt
            lj = {}
            if lresult.is_file():
                try:
                    lj = json.loads(lresult.read_text())
                except Exception:
                    pass
            lfile = ldest / NAME
            lsha = hashlib.sha256(lfile.read_bytes()).hexdigest() if lfile.is_file() else ""
            results["runs"].append({
                "label": label, "client": "libtorrent " + lt.__version__,
                "throttle_bps": limit, "exit_code": lres.get("exit_code"),
                "report": lj, "process": parse_time_file(ltime), "sha256_ok": lsha == manifest["sha256"],
                "stderr": lres.get("stderr", "")[-300:], "tracker_requests_so_far": tracker.server.requests,
                "seeder_before": seeder_before, "seeder_after": seeder_after,
            })
            seeder.stop()
            time.sleep(0.3)
        results["ok"] = all(
            r.get("exit_code") == 0 and r.get("sha256_ok") and (
                r.get("client", "").startswith("BloodSwarm") or (r.get("report") or {}).get("ok") is True
            )
            for r in results["runs"]
        )
    finally:
        try:
            net.stop()
        except Exception:
            pass
        try:
            tracker.stop()
        except Exception:
            pass
        try:
            proxy.stop()
        except Exception:
            pass
    (evidence_dir / "benchmark.json").write_text(json.dumps(results, indent=2))
    print(json.dumps(results, indent=2))
    return 0 if results.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
