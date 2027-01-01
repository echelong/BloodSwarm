#!/usr/bin/env python3
"""Isolated verification of fresh bare-hash discovery and transfer.

Runs inside unshare -rn via run_hash_flow_test.sh. Uses a genuine TUN tunnel,
a libtorrent reference seeder, an outbound-only fake BEP 5 DHT node, an HTTPS
tracker and a BEP 15 UDP tracker. Shows:
  1. bare hash + public DHT discovery from an empty metadata cache, then a
     verified download of all files with zero payload sent and no listener;
  2. optional user-supplied HTTPS tracker metadata retrieval;
  3. BEP 15 UDP tracker connection + announce through the bound tunnel;
  4. duplicate-paste identity decision against the existing job/state.
"""
import hashlib
import json
import os
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify
from verify import (
    TestNetwork, Proxy, Tracker, ReferenceSeeder, make_fixture, bencode,
    BS_IP, TRACKER_IP, PROXY_IP, SEED_IP, HTTPS_TRACKER_HOST, REPO, tree_files,
)
from testns import DnsServer

OUT = Path(os.environ.get("BS_HASH_EVIDENCE_DIR", tempfile.mkdtemp(prefix="bs-hash-flow-")))
OUT.mkdir(parents=True, exist_ok=True)
CHECKS = []
DHT_RECORDS = []
UDP_RECORDS = []


def check(name, cond, detail=""):
    CHECKS.append({"name": name, "ok": bool(cond), "detail": str(detail)})
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f" :: {detail}"), flush=True)


def bdecode(data):
    def dec(i):
        c = data[i:i + 1]
        if c == b"i":
            j = data.index(b"e", i)
            return int(data[i + 1:j]), j + 1
        if c == b"l":
            i += 1
            out = []
            while data[i:i + 1] != b"e":
                v, i = dec(i)
                out.append(v)
            return out, i + 1
        if c == b"d":
            i += 1
            out = {}
            while data[i:i + 1] != b"e":
                k, i = dec(i)
                v, i = dec(i)
                out[k] = v
            return out, i + 1
        j = data.index(b":", i)
        n = int(data[i:j])
        return data[j + 1:j + 1 + n], j + 1 + n
    v, _ = dec(0)
    return v


class FakeDhtNode:
    """Outbound-only BEP 5 responder for get_peers; asserts BEP 43 ro=1."""
    def __init__(self, bind_ip, port, peer_ip, peer_port, target_hashes):
        self.bind_ip = bind_ip
        self.port = port
        self.peer = socket.inet_aton(peer_ip) + struct.pack("!H", peer_port)
        self.targets = set(target_hashes)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind((bind_ip, port))
        self.sock.settimeout(0.2)
        self.running = True
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def _loop(self):
        while self.running:
            try:
                data, addr = self.sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                msg = bdecode(data)
            except Exception:
                continue
            if msg.get(b"y") != b"q":
                continue
            rec = {
                "q": msg.get(b"q", b"").decode(errors="replace"),
                "ro": msg.get(b"ro"),
                "src": addr[0],
                "info_hash": msg.get(b"a", {}).get(b"info_hash", b"").hex(),
            }
            DHT_RECORDS.append(rec)
            if rec["q"] != "get_peers" or rec["ro"] != 1:
                continue
            ih = msg.get(b"a", {}).get(b"info_hash", b"")
            values = [self.peer] if ih.hex() in self.targets else []
            r = {b"id": os.urandom(20), b"values": values}
            resp = {b"t": msg.get(b"t", b"aa"), b"y": b"r", b"r": r}
            try:
                self.sock.sendto(bencode(resp), addr)
            except OSError:
                pass

    def stop(self):
        self.running = False
        self.sock.close()
        self.thread.join(timeout=1)


class FakeUdpTracker:
    """Minimal BEP 15 connect + announce responder returning compact peers."""
    def __init__(self, bind_ip, peer_ip, peer_port, interval=60):
        self.peer = socket.inet_aton(peer_ip) + struct.pack("!H", peer_port)
        self.interval = interval
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind((bind_ip, 0))
        self.port = self.sock.getsockname()[1]
        self.sock.settimeout(0.2)
        self.running = True
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def _loop(self):
        conn = 0x1122334455667788
        while self.running:
            try:
                data, addr = self.sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            if len(data) >= 16 and struct.unpack("!Q", data[:8])[0] == 0x41727101980:
                action, txid = struct.unpack("!II", data[8:16])
                if action == 0:
                    self.sock.sendto(struct.pack("!IIQ", 0, txid, conn), addr)
            elif len(data) >= 98:
                cid, action, txid = struct.unpack("!QII", data[:16])
                if action != 1 or cid != conn:
                    continue
                ih = data[16:36].hex()
                peer_id = data[36:56]
                downloaded, left, uploaded = struct.unpack("!QQQ", data[56:80])
                event, ip, key, num_want, port = struct.unpack("!IIIIH", data[80:98])
                UDP_RECORDS.append({
                    "src": addr[0],
                    "info_hash": ih,
                    "peer_id_prefix": peer_id[:8].decode(errors="replace"),
                    "downloaded": downloaded,
                    "left": left,
                    "uploaded": uploaded,
                    "event": event,
                    "port": port,
                })
                body = struct.pack("!IIIII", 1, txid, self.interval, 0, 1) + self.peer
                self.sock.sendto(body, addr)

    def stop(self):
        self.running = False
        self.sock.close()
        self.thread.join(timeout=1)


def parse_status(path):
    out = {}
    try:
        for ln in Path(path).read_text().splitlines():
            if "=" in ln:
                k, v = ln.split("=", 1)
                out[k] = v
    except Exception:
        return {}
    return out


def make_base(root):
    for d in ("Downloads", "cfg", "state", "data"):
        (root / d).mkdir(parents=True, exist_ok=True)


def worker_env(home, resolv_path, ca_pem):
    env = os.environ.copy()
    env.update({
        "XDG_CONFIG_HOME": str(home / "cfg"),
        "XDG_STATE_HOME": str(home / "state"),
        "XDG_DATA_HOME": str(home / "data"),
        "BLOODSWARM_WORKER_EXPECT_EXIT": "0",
        "BLOODSWARM_TEST_HARNESS": "1",
        "BLOODSWARM_TEST_RESOLV_CONF": str(resolv_path),
        "SSL_CERT_FILE": str(ca_pem),
        "LD_LIBRARY_PATH": str(REPO / ".native" / "wgpu" / "lib") + ":" + env.get("LD_LIBRARY_PATH", ""),
    })
    return env


def run_worker(net, job_dir, env, timeout=120):
    env = dict(env)
    env["BLOODSWARM_WORKER_DIR"] = str(job_dir)
    cmd = verify._blood_test_cmd("worker_tests.blood")
    res = net.run_blood(cmd, env, str(REPO), timeout=timeout)
    return res, parse_status(job_dir / "status.txt")


def main():
    net = TestNetwork()
    # Parent dummy address for the fake DHT node.
    subprocess.run(["ip", "addr", "replace", "10.99.0.6/32", "dev", "dummy0"], check=True, capture_output=True)
    cert_dir = OUT / "certs"
    cert_dir.mkdir(exist_ok=True)
    ca_key, ca_pem = cert_dir / "ca.key", cert_dir / "ca.pem"
    srv_key, srv_csr, srv_pem = cert_dir / "tracker.key", cert_dir / "tracker.csr", cert_dir / "tracker.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(ca_key), "-out", str(ca_pem), "-days", "2", "-subj", "/CN=BloodSwarm Hash Flow CA"], check=True, capture_output=True)
    subprocess.run(["openssl", "req", "-newkey", "rsa:2048", "-nodes", "-keyout", str(srv_key), "-out", str(srv_csr), "-subj", f"/CN={HTTPS_TRACKER_HOST}"], check=True, capture_output=True)
    ext = cert_dir / "ext.cnf"
    ext.write_text(f"subjectAltName=DNS:{HTTPS_TRACKER_HOST}\n")
    subprocess.run(["openssl", "x509", "-req", "-in", str(srv_csr), "-CA", str(ca_pem), "-CAkey", str(ca_key), "-CAcreateserial", "-out", str(srv_pem), "-days", "2", "-extfile", str(ext)], check=True, capture_output=True)
    ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ssl_ctx.load_cert_chain(str(srv_pem), str(srv_key))

    dns = DnsServer(records={
        ("A", HTTPS_TRACKER_HOST): TRACKER_IP,
        ("A", "router.bittorrent.com"): "10.99.0.6",
        ("A", "router.utorrent.com"): "10.99.0.6",
        ("A", "dht.transmissionbt.com"): "10.99.0.6",
    })
    proxy = Proxy(inject_request=True, seed_port=6881, inject_metadata_request=True)
    tracker = Tracker((PROXY_IP, proxy.port), bind_ip=TRACKER_IP, ssl_context=ssl_ctx, scheme="https", url_host=HTTPS_TRACKER_HOST, interval=60)
    fixture_root = OUT / "fixture"
    fixture_root.mkdir(exist_ok=True)
    manifest, expected = make_fixture(
        fixture_root, tracker.url,
        files=[("clip.bin", 450000), ("nested/notes.txt", 7000)],
        name="hashflow",
    )
    seeder = ReferenceSeeder(manifest, OUT / "seeder_status.json", port=6881)
    seeder.start()
    time.sleep(0.8)
    bare_hash = manifest["info_hash"].lower()
    dht_node = FakeDhtNode("10.99.0.6", 6881, PROXY_IP, proxy.port, {bare_hash})
    udp_tracker = FakeUdpTracker(TRACKER_IP, PROXY_IP, proxy.port, interval=60)
    resolv_path = OUT / "resolv.conf"
    resolv_path.write_text("nameserver 10.99.0.5\n")

    try:
        # 1. Fresh bare-hash DHT discovery -> metadata -> verified download.
        home1 = OUT / "home_dht"
        make_base(home1)
        env1 = worker_env(home1, resolv_path, ca_pem)
        meta1 = OUT / "job_meta_dht"
        meta1.mkdir()
        (meta1 / "request.txt").write_text("\n".join([
            "mode=metadata",
            "device=tun0",
            f"local_ip={BS_IP}",
            f"magnet=magnet:?xt=urn:btih:{bare_hash}",
            "dest=" + str(home1 / "Downloads"),
            "max_peers=8",
            "inactivity_ms=15000",
            "test_mode=1",
            "allow_private=1",
            "allow_http=0",
            "discovery=1",
            "public_confirmed=1",
        ]) + "\n")
        res1, st1 = run_worker(net, meta1, env1, timeout=120)
        fetched = meta1 / "fetched.torrent"
        check("dht: metadata worker exit 0", res1.get("exit_code") == 0, (res1.get("stderr") or "")[-500:])
        check("dht: bare hash metadata fetched from empty cache", st1.get("metadata_done") == "1" and st1.get("state") == "2" and fetched.exists() and fetched.stat().st_size > 0, st1)
        check("dht: fetched metadata hash matches bare hash", verify.hashlib.sha1(verify.bencode(bdecode(fetched.read_bytes())[b"info"])).hexdigest() == bare_hash if fetched.exists() else False, st1)
        check("dht: outbound-only BEP5 get_peers with BEP43 ro=1 from bound tunnel IP",
              len(DHT_RECORDS) >= 1 and all(r["q"] == "get_peers" and r["ro"] == 1 and r["src"] == BS_IP for r in DHT_RECORDS),
              DHT_RECORDS)
        check("dht: no announce_peer or other query methods", all(r["q"] == "get_peers" for r in DHT_RECORDS), DHT_RECORDS)
        check("dht: discovery status is reported", "public DHT discovery via VPN" in (st1.get("tracker_status") or ""), st1.get("tracker_status"))

        dest1 = home1 / "Downloads"
        dl1 = OUT / "job_download_dht"
        dl1.mkdir()
        (dl1 / "request.txt").write_text("\n".join([
            "mode=download",
            "device=tun0",
            f"local_ip={BS_IP}",
            f"torrent_path={fetched}",
            f"dest={dest1}",
            f"tracker={tracker.url}",
            "max_peers=8",
            "inactivity_ms=20000",
            "test_mode=1",
            "allow_private=1",
            "allow_http=0",
        ]) + "\n")
        res2, st2 = run_worker(net, dl1, env1, timeout=120)
        files = tree_files(dest1)
        check("hash download: worker exit 0 and completed", res2.get("exit_code") == 0 and st2.get("state") == "2" and st2.get("completed_reported") == "1", st2)
        check("hash download: all pieces verified", st2.get("pieces_verified") == st2.get("pieces_total") and int(st2.get("pieces_total", "0") or 0) > 0, st2)
        expected_hashes = {k: v["sha256"] for k, v in manifest["files"].items()}
        got_hashes = {k: hashlib.sha256(v).hexdigest() for k, v in files.items()}
        check("hash download: downloaded file bytes match fixture", got_hashes == expected_hashes, {"got": sorted(got_hashes), "want": sorted(expected_hashes)})
        check("hash download: zero payload sent, no listener", st2.get("file_payload_bytes_sent") == "0" and st2.get("listening_sockets") == "0", {k: st2.get(k) for k in ("file_payload_bytes_sent", "listening_sockets")})
        with tracker.lock:
            trecs = list(tracker.records)
        client_recs = [r for r in trecs if r["is_bloodswarm"]]
        check("https tracker: uploaded=0 and port=0 on every announce", len(client_recs) >= 1 and all(r["uploaded"] == 0 and r["port"] == 0 for r in client_recs), client_recs)
        check("https tracker: completion reported with left=0", any(r["event"] == "completed" and r["left"] == 0 for r in client_recs), client_recs)

        # 2. Optional user-supplied HTTPS tracker with a bare hash, empty cache.
        home2 = OUT / "home_https"
        make_base(home2)
        env2 = worker_env(home2, resolv_path, ca_pem)
        meta2 = OUT / "job_meta_https"
        meta2.mkdir()
        (meta2 / "request.txt").write_text("\n".join([
            "mode=metadata",
            "device=tun0",
            f"local_ip={BS_IP}",
            f"magnet=magnet:?xt=urn:btih:{bare_hash}",
            f"tracker={tracker.url}",
            "max_peers=8",
            "inactivity_ms=15000",
            "test_mode=1",
            "allow_private=1",
            "allow_http=0",
        ]) + "\n")
        res3, st3 = run_worker(net, meta2, env2, timeout=120)
        check("optional HTTPS tracker: bare hash metadata fetch succeeds", res3.get("exit_code") == 0 and st3.get("metadata_done") == "1" and (meta2 / "fetched.torrent").exists(), st3)
        check("optional HTTPS tracker: status reports HTTPS tracker", "https://" in (st3.get("tracker_status") or "") and ": ok" in (st3.get("tracker_status") or ""), st3.get("tracker_status"))

        # 3. BEP 15 UDP tracker handshake + announce through the bound tunnel.
        home3 = OUT / "home_udp"
        make_base(home3)
        env3 = worker_env(home3, resolv_path, ca_pem)
        meta3 = OUT / "job_meta_udp"
        meta3.mkdir()
        udp_url = f"udp://{TRACKER_IP}:{udp_tracker.port}/announce"
        (meta3 / "request.txt").write_text("\n".join([
            "mode=metadata",
            "device=tun0",
            f"local_ip={BS_IP}",
            f"magnet=magnet:?xt=urn:btih:{bare_hash}",
            f"tracker={udp_url}",
            "max_peers=8",
            "inactivity_ms=15000",
            "test_mode=1",
            "allow_private=1",
            "allow_http=0",
        ]) + "\n")
        res4, st4 = run_worker(net, meta3, env3, timeout=120)
        check("udp tracker: metadata fetch succeeds via BEP 15 announce", res4.get("exit_code") == 0 and st4.get("metadata_done") == "1" and (meta3 / "fetched.torrent").exists(), st4)
        check("udp tracker: announce came from bound tunnel IP", len(UDP_RECORDS) >= 1 and all(r["src"] == BS_IP for r in UDP_RECORDS), UDP_RECORDS)
        check("udp tracker: announce reports uploaded=0 and port=0", all(r["uploaded"] == 0 and r["port"] == 0 for r in UDP_RECORDS), UDP_RECORDS)
        check("udp tracker: status reports UDP ok", "udp://" in (st4.get("tracker_status") or "") and ": ok" in (st4.get("tracker_status") or ""), st4.get("tracker_status"))

        # 4. Duplicate paste identity decision through production UI helpers.
        # Use a fresh local cache path in the isolated HOME and run a focused
        # Blood test that stages identical v1/v2/hybrid job records and checks
        # duplicate identity plus local-metadata-first resolution.
        dup_job = OUT / "job_duplicate"
        dup_job.mkdir()
        (dup_job / "request.txt").write_text((meta1 / "request.txt").read_text())
        # Local metadata cache is populated for the fetched hash in home1.
        dup_env = dict(env1)
        dup_env["BLOODSWARM_HASH_TEST_ROOT"] = str(home1)
        dup_env["BLOODSWARM_HASH_TEST_META"] = str(fetched)
        ok_dup = False
        if fetched.exists():
            store = home1 / "state" / "bloodswarm" / "torrents"
            store.mkdir(parents=True, exist_ok=True)
            (store / f"{bare_hash}.torrent").write_bytes(fetched.read_bytes())
            dup_cmd = verify._blood_test_cmd("hash_flow_tests.blood")
            dres = net.run_blood(dup_cmd, dup_env, str(REPO), timeout=60)
            ok_dup = dres.get("exit_code") == 0
            check("duplicate paste: production identity/dedupe/local-metadata test passes", ok_dup, ((dres.get("stdout") or "") + (dres.get("stderr") or ""))[-1500:])
        else:
            check("duplicate paste: production identity/dedupe/local-metadata test passes", False, "no fetched metadata")
    finally:
        result = {"ok": all(c["ok"] for c in CHECKS), "checks": CHECKS}
        (OUT / "summary.json").write_text(json.dumps(result, indent=2, default=str))
        try:
            seeder.stop()
        except Exception:
            pass
        dht_node.stop()
        udp_tracker.stop()
        try:
            tracker.stop()
        except Exception:
            pass
        try:
            dns.stop()
        except Exception:
            pass
        net.stop()
    failed = [c for c in CHECKS if not c["ok"]]
    print(json.dumps({"ok": not failed, "checks": len(CHECKS), "failed": len(failed), "evidence": str(OUT)}, indent=2))
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
