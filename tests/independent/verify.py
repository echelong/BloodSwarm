#!/usr/bin/env python3
"""Independent verification of BloodSwarm's download-only engine.

Test dependency (not part of BloodSwarm): libtorrent 2.1.3 Python bindings run a
reference seeder. This script runs inside an isolated network namespace created by
run_verified_download.sh. All BitTorrent traffic uses private addresses on dummy0;
there is no default route.

Traffic is checked two ways:
  1. A protocol-aware TCP proxy records every peer-wire message from BloodSwarm.
  2. tcpdump captures every packet on dummy0 and a small pcap parser summarizes flows.
"""
import hashlib
import json
import os
import random
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

try:
    import libtorrent as lt
except Exception as exc:  # pragma: no cover
    print(json.dumps({"ok": False, "error": f"libtorrent is required for the independent seeder: {exc}"}))
    sys.exit(2)

REPO = Path(__file__).resolve().parents[2]
BS_IP = "10.99.0.1"
SEED_IP = "10.99.0.2"
TRACKER_IP = "10.99.0.3"
PROXY_IP = "10.99.0.4"
SEED_PORT = 6881
PIECE_LEN = 32768
FILES = [
    ("alpha.bin", 1_245_000),
    ("nested/beta.bin", 2_100_000),
    ("gamma.bin", 640_000),
]
TORRENT_NAME = "refswarm"
MSG_CHOKE, MSG_UNCHOKE, MSG_INTERESTED, MSG_NOT_INTERESTED = 0, 1, 2, 3
MSG_HAVE, MSG_BITFIELD, MSG_REQUEST, MSG_PIECE, MSG_CANCEL, MSG_EXTENDED = 4, 5, 6, 7, 8, 20
FORBIDDEN_CLIENT_IDS = {MSG_CHOKE, MSG_UNCHOKE, MSG_HAVE, MSG_BITFIELD, MSG_PIECE, MSG_EXTENDED}
ALLOWED_CLIENT_IDS = {-1, MSG_INTERESTED, MSG_NOT_INTERESTED, MSG_REQUEST, MSG_CANCEL}


# ---------- bencode helpers (fixture and tracker responses only) ----------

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
    rng = random.Random(0xB100D5)
    seed_root = root / "seed_data"
    torrent_dir = seed_root / TORRENT_NAME
    torrent_dir.mkdir(parents=True)
    all_data = bytearray()
    expected = {}
    for rel, size in FILES:
        data = rng.randbytes(size)
        path = torrent_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        expected[rel] = data
        all_data.extend(data)
    pieces = b""
    for off in range(0, len(all_data), PIECE_LEN):
        pieces += hashlib.sha1(bytes(all_data[off:off + PIECE_LEN])).digest()
    info = {
        "length": None,
        "name": TORRENT_NAME,
        "piece length": PIECE_LEN,
        "pieces": pieces,
        "files": [{"length": size, "path": rel.split("/")} for rel, size in FILES],
    }
    del info["length"]
    doc = {"announce": tracker_url, "info": info}
    torrent_path = root / "fixture.torrent"
    torrent_path.write_bytes(bencode(doc))
    manifest = {
        "torrent_path": str(torrent_path),
        "seed_root": str(seed_root),
        "files": {rel: {"size": size, "sha256": hashlib.sha256(expected[rel]).hexdigest()} for rel, size in FILES},
        "piece_length": PIECE_LEN,
        "total_size": sum(s for _, s in FILES),
        "info_hash": hashlib.sha1(bencode(info)).hexdigest(),
    }
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2))
    return manifest, expected


# ---------- reference seeder (libtorrent) ----------

class ReferenceSeeder:
    def __init__(self, manifest, log_path: Path):
        self.manifest = manifest
        self.log_path = log_path
        self.session = None
        self.handle = None
        self.stop_event = threading.Event()
        self.thread = None

    def start(self):
        settings = {
            "listen_interfaces": f"{SEED_IP}:{SEED_PORT}",
            "enable_dht": False,
            "enable_lsd": False,
            "enable_upnp": False,
            "enable_natpmp": False,
            "allow_multiple_connections_per_ip": True,
            "upload_rate_limit": 0,
            "download_rate_limit": 0,
            "alert_mask": 0,
        }
        self.session = lt.session(settings)
        params = lt.add_torrent_params()
        params.ti = lt.torrent_info(self.manifest["torrent_path"])
        params.save_path = self.manifest["seed_root"]
        params.flags |= lt.torrent_flags.seed_mode
        self.handle = self.session.add_torrent(params)
        deadline = time.time() + 10
        while time.time() < deadline:
            st = self.handle.status()
            if st.is_seeding:
                break
            time.sleep(0.1)
        st = self.handle.status()
        if not st.is_seeding:
            raise RuntimeError(f"reference libtorrent seeder did not start: state={st.state} err={st.errc.message()}")
        self.thread = threading.Thread(target=self._watch, daemon=True)
        self.thread.start()

    def _watch(self):
        # Record observed upload statistics from the reference client for evidence.
        while not self.stop_event.is_set():
            try:
                st = self.handle.status()
                self.log_path.write_text(json.dumps({
                    "libtorrent_version": lt.__version__,
                    "is_seeding": bool(st.is_seeding),
                    "num_peers": int(st.num_peers),
                    "total_upload": int(st.total_upload),
                    "total_download": int(st.total_download),
                    "total_payload_upload": int(st.total_payload_upload),
                    "total_payload_download": int(st.total_payload_download),
                }))
            except Exception:
                pass
            time.sleep(0.2)

    def snapshot(self):
        st = self.handle.status()
        return {
            "is_seeding": bool(st.is_seeding),
            "num_peers": int(st.num_peers),
            "total_upload": int(st.total_upload),
            "total_payload_upload": int(st.total_payload_upload),
            "total_download": int(st.total_download),
        }

    def stop(self):
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=2)
        if self.session:
            try:
                self.session.abort()
            except Exception:
                pass


# ---------- HTTP tracker ----------

class Tracker:
    def __init__(self, proxy_addr):
        self.proxy_addr = proxy_addr
        self.records = []
        self.lock = threading.Lock()
        tracker = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def do_GET(self):
                parsed = urllib.parse.urlsplit(self.path)
                if not parsed.path.startswith("/announce"):
                    self.send_response(404)
                    self.end_headers()
                    return
                raw = {}
                for part in parsed.query.split("&"):
                    if "=" in part:
                        k, v = part.split("=", 1)
                        raw[k] = urllib.parse.unquote_to_bytes(v)
                peer_id = raw.get("peer_id", b"")
                is_client = peer_id.startswith(b"-BS0200-")
                try:
                    uploaded = int(raw.get("uploaded", b"-1"))
                    downloaded = int(raw.get("downloaded", b"-1"))
                    left = int(raw.get("left", b"-1"))
                    port = int(raw.get("port", b"-1"))
                    event = raw.get("event", b"").decode(errors="replace")
                except ValueError:
                    uploaded = downloaded = left = port = -1
                    event = "bad-int"
                rec = {
                    "peer_id_prefix": peer_id[:8].decode(errors="replace"),
                    "is_bloodswarm": is_client,
                    "uploaded": uploaded,
                    "downloaded": downloaded,
                    "left": left,
                    "port": port,
                    "event": event,
                    "compact": raw.get("compact", b"").decode(errors="replace"),
                }
                with tracker.lock:
                    tracker.records.append(rec)
                if is_client:
                    peers = bytes(int(x) for x in tracker.proxy_addr[0].split(".")) + struct.pack("!H", tracker.proxy_addr[1])
                else:
                    peers = b""
                body = b"d8:intervali60e5:peers" + str(len(peers)).encode() + b":" + peers + b"e"
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer((TRACKER_IP, 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self):
        return f"http://{TRACKER_IP}:{self.port}/announce"

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


# ---------- protocol-aware TCP proxy ----------

def now_ns():
    return time.monotonic_ns()


class WireStats:
    def __init__(self):
        self.connections = 0
        self.c2s_msgs = {}
        self.s2c_msgs = {}
        self.c2s_payload_bytes = {}
        self.s2c_payload_bytes = {}
        self.c2s_request_frames = 0
        self.c2s_piece_payload_bytes = 0
        self.c2s_forbidden_msgs = 0
        self.c2s_forbidden_ids = []
        self.c2s_disallowed_msgs = 0
        self.c2s_control_payload_bytes = 0
        self.c2s_handshake_bytes = 0
        self.s2c_handshake_bytes = 0
        self.s2c_piece_frames = 0
        self.injected_requests = 0
        self.total_c2s_bytes = 0
        self.total_s2c_bytes = 0
        self.events = []
        self.lock = threading.Lock()

    def snapshot(self):
        with self.lock:
            return json.loads(json.dumps({k: v for k, v in self.__dict__.items() if k != "lock"}))

    def delta(self, before):
        after = self.snapshot()
        out = {}
        for k, v in after.items():
            if k == "lock":
                continue
            b = before.get(k)
            if isinstance(v, dict):
                d = {}
                for kk, vv in v.items():
                    diff = vv - (b.get(kk, 0) if isinstance(b, dict) else 0)
                    if diff:
                        d[kk] = diff
                out[k] = d
            elif isinstance(v, list):
                out[k] = v[len(b):] if isinstance(b, list) else v
            elif isinstance(v, (int, float)):
                out[k] = v - (b if isinstance(b, (int, float)) else 0)
            else:
                out[k] = v
        return out


class PeerStreamParser:
    def __init__(self, direction, stats, inject_state=None):
        self.direction = direction
        self.stats = stats
        self.buf = bytearray()
        self.handshake_done = False
        self.inject_state = inject_state

    def feed(self, data: bytes):
        parsed_ids = []
        self.buf.extend(data)
        with self.stats.lock:
            if self.direction == "c2s":
                self.stats.total_c2s_bytes += len(data)
            else:
                self.stats.total_s2c_bytes += len(data)
        if not self.handshake_done:
            if len(self.buf) < 68:
                return parsed_ids
            hs = bytes(self.buf[:68])
            del self.buf[:68]
            if hs[0] != 19 or hs[1:20] != b"BitTorrent protocol":
                return parsed_ids
            self.handshake_done = True
            with self.stats.lock:
                if self.direction == "c2s":
                    self.stats.c2s_handshake_bytes += 68
                else:
                    self.stats.s2c_handshake_bytes += 68
        while len(self.buf) >= 4:
            mlen = struct.unpack("!I", self.buf[:4])[0]
            if mlen == 0:
                del self.buf[:4]
                with self.stats.lock:
                    table = self.stats.c2s_msgs if self.direction == "c2s" else self.stats.s2c_msgs
                    table["-1"] = table.get("-1", 0) + 1
                parsed_ids.append(-1)
                continue
            if mlen > 2 * 1024 * 1024 + 64:
                break
            if len(self.buf) < 4 + mlen:
                break
            mid = self.buf[4]
            payload = bytes(self.buf[5:4 + mlen])
            del self.buf[:4 + mlen]
            parsed_ids.append(mid)
            with self.stats.lock:
                if self.direction == "c2s":
                    self.stats.c2s_msgs[str(mid)] = self.stats.c2s_msgs.get(str(mid), 0) + 1
                    self.stats.c2s_payload_bytes[str(mid)] = self.stats.c2s_payload_bytes.get(str(mid), 0) + len(payload)
                    if mid == MSG_REQUEST:
                        self.stats.c2s_request_frames += 1
                    if mid == MSG_PIECE:
                        self.stats.c2s_piece_payload_bytes += len(payload)
                    if mid in FORBIDDEN_CLIENT_IDS:
                        self.stats.c2s_forbidden_msgs += 1
                        self.stats.c2s_forbidden_ids.append(mid)
                    if mid not in ALLOWED_CLIENT_IDS:
                        self.stats.c2s_disallowed_msgs += 1
                    if mid in (MSG_REQUEST, MSG_CANCEL):
                        self.stats.c2s_control_payload_bytes += len(payload)
                else:
                    self.stats.s2c_msgs[str(mid)] = self.stats.s2c_msgs.get(str(mid), 0) + 1
                    self.stats.s2c_payload_bytes[str(mid)] = self.stats.s2c_payload_bytes.get(str(mid), 0) + len(payload)
                    if mid == MSG_PIECE:
                        self.stats.s2c_piece_frames += 1
        return parsed_ids


class Proxy:
    def __init__(self, inject_request=False):
        self.stats = WireStats()
        self.inject_request = inject_request
        self.lock = threading.Lock()
        self.clients = {}
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.listener.bind((PROXY_IP, 0))
        self.listener.listen(8)
        self.port = self.listener.getsockname()[1]
        self.running = True
        self.thread = threading.Thread(target=self._accept_loop, daemon=True)
        self.thread.start()

    def _accept_loop(self):
        self.listener.settimeout(0.5)
        while self.running:
            try:
                cs, caddr = self.listener.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                ss = socket.create_connection((SEED_IP, SEED_PORT), timeout=5)
            except OSError:
                cs.close()
                continue
            cs.settimeout(None)
            ss.settimeout(None)
            with self.stats.lock:
                self.stats.connections += 1
                self.stats.events.append({"event": "proxy_connection", "from": caddr[0]})
            inject = {"armed": bool(self.inject_request), "sent": False, "requests_seen": 0, "lock": threading.Lock()}

            def inject_frame(payload_piece=0, begin=0, length=16384):
                with inject["lock"]:
                    if not inject["armed"] or inject["sent"]:
                        return
                    inject["sent"] = True
                    mid = MSG_REQUEST
                    payload = struct.pack("!III", payload_piece, begin, length)
                    frame = struct.pack("!I", 1 + len(payload)) + bytes([mid]) + payload
                    try:
                        cs.sendall(frame)
                        with self.stats.lock:
                            self.stats.injected_requests += 1
                            self.stats.events.append({"event": "injected_request", "piece": payload_piece, "begin": begin, "length": length})
                    except OSError:
                        pass

            c2s_parser = PeerStreamParser("c2s", self.stats)
            s2c_parser = PeerStreamParser("s2c", self.stats)

            def pump_c2s():
                try:
                    while True:
                        data = cs.recv(65536)
                        if not data:
                            break
                        ids = c2s_parser.feed(data)
                        ss.sendall(data)
                        for mid in ids:
                            if mid == MSG_REQUEST:
                                with inject["lock"]:
                                    inject["requests_seen"] += 1
                        if inject["armed"]:
                            with inject["lock"]:
                                ready = (not inject["sent"]) and inject["requests_seen"] >= 2
                            if ready:
                                inject_frame(0, 0, min(16384, PIECE_LEN))
                except OSError:
                    pass
                finally:
                    try:
                        ss.shutdown(socket.SHUT_WR)
                    except OSError:
                        pass

            def pump_s2c():
                try:
                    while True:
                        data = ss.recv(65536)
                        if not data:
                            break
                        s2c_parser.feed(data)
                        cs.sendall(data)
                except OSError:
                    pass
                finally:
                    try:
                        cs.shutdown(socket.SHUT_WR)
                    except OSError:
                        pass

            t1 = threading.Thread(target=pump_c2s, daemon=True)
            t2 = threading.Thread(target=pump_s2c, daemon=True)
            t1.start()
            t2.start()
            t1.join()
            t2.join()
            try:
                cs.close()
            except OSError:
                pass
            try:
                ss.close()
            except OSError:
                pass

    def stop(self):
        self.running = False
        try:
            self.listener.close()
        except OSError:
            pass
        self.thread.join(timeout=2)


# ---------- pcap inspection ----------

def parse_pcap(path: Path):
    data = path.read_bytes()
    if len(data) < 24:
        return {"error": "short pcap", "packets": 0}
    magic = data[:4]
    if magic == b"\xd4\xc3\xb2\xa1":
        endian = "<"
    elif magic == b"\xa1\xb2\xc3\xd4":
        endian = ">"
    else:
        return {"error": f"unknown pcap magic {magic.hex()}", "packets": 0}
    linktype = struct.unpack(endian + "I", data[20:24])[0]
    off = 24
    flows = {}
    proto_counts = {}
    inbound_syn = 0
    client_syn = 0
    packets = 0
    while off + 16 <= len(data):
        _ts, _tu, incl, _orig = struct.unpack(endian + "IIII", data[off:off + 16])
        off += 16
        pkt = data[off:off + incl]
        off += incl
        if len(pkt) < 14:
            continue
        packets += 1
        if linktype == 1:
            ethertype = struct.unpack("!H", pkt[12:14])[0]
            ip = pkt[14:]
        elif linktype == 276 and len(pkt) >= 20:
            # Linux cooked capture v2 (SLL2).
            ethertype = struct.unpack("!H", pkt[0:2])[0]
            ip = pkt[20:]
        elif linktype == 113 and len(pkt) >= 16:
            ethertype = struct.unpack("!H", pkt[14:16])[0]
            ip = pkt[16:]
        else:
            proto_counts[f"linktype-{linktype}"] = proto_counts.get(f"linktype-{linktype}", 0) + 1
            continue
        if ethertype != 0x0800:
            proto_counts["non-ipv4"] = proto_counts.get("non-ipv4", 0) + 1
            continue
        if len(ip) < 20:
            continue
        ihl = (ip[0] & 0x0f) * 4
        proto = ip[9]
        src = socket.inet_ntoa(ip[12:16])
        dst = socket.inet_ntoa(ip[16:20])
        total_len = struct.unpack("!H", ip[2:4])[0]
        l4 = ip[ihl:total_len]
        if proto == 6 and len(l4) >= 20:
            sport, dport = struct.unpack("!HH", l4[:4])
            doff = (l4[12] >> 4) * 4
            flags = l4[13]
            payload = len(l4) - doff
            key = f"{src}:{sport}->{dst}:{dport}"
            f = flows.setdefault(key, {"packets": 0, "payload_bytes": 0, "syn": 0, "synack": 0})
            f["packets"] += 1
            f["payload_bytes"] += max(0, payload)
            if flags & 0x02 and not flags & 0x10:
                f["syn"] += 1
                if src == BS_IP:
                    client_syn += 1
                elif dst == BS_IP:
                    inbound_syn += 1
            if flags & 0x12 == 0x12:
                f["synack"] += 1
            proto_counts["tcp"] = proto_counts.get("tcp", 0) + 1
        elif proto == 17 and len(l4) >= 8:
            sport, dport = struct.unpack("!HH", l4[:4])
            key = f"udp {src}:{sport}->{dst}:{dport}"
            f = flows.setdefault(key, {"packets": 0, "payload_bytes": 0})
            f["packets"] += 1
            f["payload_bytes"] += max(0, len(l4) - 8)
            proto_counts["udp"] = proto_counts.get("udp", 0) + 1
        else:
            proto_counts[f"ip-proto-{proto}"] = proto_counts.get(f"ip-proto-{proto}", 0) + 1
    udp_from_bloodswarm = sum(v["packets"] for k, v in flows.items() if k.startswith(f"udp {BS_IP}:"))
    return {
        "packets": packets,
        "linktype": linktype,
        "proto_counts": proto_counts,
        "client_syn": client_syn,
        "inbound_syn_to_bloodswarm": inbound_syn,
        "udp_from_bloodswarm": udp_from_bloodswarm,
        "flows": flows,
    }


# ---------- harness runner ----------

def env_snapshot():
    return dict(os.environ)


def _blood_cmd():
    """Use the host Blood binary in CI, or the project namespace wrapper locally."""
    override = os.environ.get("BLOODSWARM_BLOOD", "").strip()
    if override:
        return [override, "test", "engine_ref_tests.blood"]
    wrapper = REPO / "tools" / "blood-ns.sh"
    if (REPO / ".native").is_dir() and wrapper.exists():
        return [str(wrapper), "blood", "test", "engine_ref_tests.blood"]
    found = shutil.which("blood")
    if found:
        return [found, "test", "engine_ref_tests.blood"]
    return [str(wrapper), "blood", "test", "engine_ref_tests.blood"]


def run_harness(mode, manifest, dest, tracker_url, result_path, *, extra_peer="", select="", expect_refused=False, device="dummy0", local_ip=BS_IP):
    env = env_snapshot()
    env.update({
        "BLOODSWARM_REF_MODE": mode,
        "BLOODSWARM_REF_TORRENT": manifest["torrent_path"],
        "BLOODSWARM_REF_DEST": str(dest),
        "BLOODSWARM_REF_TRACKER": tracker_url,
        "BLOODSWARM_REF_DEVICE": device,
        "BLOODSWARM_REF_LOCAL_IP": local_ip,
        "BLOODSWARM_REF_RESULT": str(result_path),
        "BLOODSWARM_REF_EXTRA_PEER": extra_peer,
        "BLOODSWARM_REF_SELECT": select,
        "BLOODSWARM_REF_EXPECT_REFUSED": "1" if expect_refused else "0",
    })
    proc = subprocess.run(
        _blood_cmd(),
        cwd=str(REPO), env=env, capture_output=True, text=True, timeout=240,
    )
    report = None
    if result_path.exists():
        try:
            report = json.loads(result_path.read_text())
        except Exception as exc:
            report = {"parse_error": str(exc)}
    return {"exit_code": proc.returncode, "stdout": proc.stdout[-4000:], "stderr": proc.stderr[-4000:], "report": report}


def tree_files(root: Path):
    out = {}
    if not root.exists():
        return out
    for p in sorted(root.rglob("*")):
        if p.is_file():
            out[str(p.relative_to(root))] = p.read_bytes()
    return out


def dirs(root: Path):
    return [str(p.relative_to(root)) for p in sorted(root.rglob("*")) if p.is_dir()]


def main():
    evidence_dir = Path(os.environ.get("BS_EVIDENCE_DIR", tempfile.mkdtemp(prefix="bs-independent-")))
    evidence_dir.mkdir(parents=True, exist_ok=True)
    # Network namespace with one dummy interface carrying all private test addresses.
    subprocess.run("ip link set lo up", shell=True, check=True)
    subprocess.run("ip link add dummy0 type dummy", shell=True, check=True)
    for ip in (BS_IP, SEED_IP, TRACKER_IP, PROXY_IP):
        subprocess.run(f"ip addr add {ip}/24 dev dummy0", shell=True, check=True)
    subprocess.run("ip link set dummy0 up", shell=True, check=True)
    routes_initial = subprocess.run("ip route show", shell=True, capture_output=True, text=True, check=True).stdout
    assert "default" not in routes_initial, "isolated test namespace must not have a default route"

    fixture_root = evidence_dir / "fixture"
    fixture_root.mkdir()
    tracker_holder = {}

    def tracker_url_placeholder():
        # Two-phase: generate fixture with final tracker URL after the tracker starts.
        return tracker_holder["url"]

    # Start proxy first so tracker can return its address.
    proxy_holder = {}

    class LateTracker:
        pass

    # Fixture needs tracker URL, tracker needs proxy address, proxy is independent.
    proxy_holder["proxy"] = Proxy(inject_request=True)
    tracker_holder["tracker"] = Tracker((PROXY_IP, proxy_holder["proxy"].port))
    manifest, expected = make_fixture(fixture_root, tracker_holder["tracker"].url)
    seeder = ReferenceSeeder(manifest, evidence_dir / "seeder_status.json")
    seeder.start()
    tracker = tracker_holder["tracker"]
    proxy = proxy_holder["proxy"]

    pcap_path = evidence_dir / "traffic.pcap"
    tcpdump = subprocess.Popen(
        ["tcpdump", "-Z", "root", "-i", "any", "-w", str(pcap_path), "-U", "-s", "0", "ip"],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
    )
    time.sleep(0.5)

    results = {}
    checks = []

    def check(name, cond, detail=""):
        checks.append({"name": name, "pass": bool(cond), "detail": str(detail)})
        if not cond:
            print(f"FAIL: {name}: {detail}")

    def proxy_delta(before):
        return proxy.stats.delta(before)

    def tracker_new(before_idx):
        with tracker.lock:
            return json.loads(json.dumps(tracker.records[before_idx:]))

    def verify_download_scenario(name, mode, *, select="", expected_files=None, inject_expected=True):
        dest = evidence_dir / f"dest_{name}"
        res_path = evidence_dir / f"result_{name}.json"
        pbefore = proxy.stats.snapshot()
        with tracker.lock:
            tbefore = len(tracker.records)
        s_before = seeder.snapshot() if seeder else None
        run = run_harness(mode, manifest, dest, tracker.url, res_path, select=select, expect_refused=inject_expected)
        time.sleep(0.2)
        pd = proxy_delta(pbefore)
        tnew = tracker_new(tbefore)
        client_ann = [r for r in tnew if r["is_bloodswarm"]]
        files = tree_files(dest)
        leftovers = [p for p in dirs(dest) if ".bloodswarm-staging" in p]
        rep = run["report"] or {}
        results[name] = {
            "run": run, "proxy_delta": pd, "tracker_announces": tnew,
            "files": {k: {"size": len(v), "sha256": hashlib.sha256(v).hexdigest()} for k, v in files.items()},
            "staging_leftovers": leftovers,
        }
        check(f"{name}: harness exit 0", run["exit_code"] == 0, run["stderr"][-300:] + run["stdout"][-300:])
        check(f"{name}: report ok", rep.get("ok") is True and rep.get("state") == 2, rep.get("error", rep))
        check(f"{name}: zero payload bytes sent", rep.get("payload_sent_bytes") == 0 and rep.get("piece_msgs_sent") == 0)
        check(f"{name}: no listening sockets", rep.get("listening_sockets") == 0)
        check(f"{name}: verified all selected pieces", rep.get("pieces_verified") == rep.get("pieces_selected") and rep.get("pieces_verified", 0) > 0)
        check(f"{name}: proxy saw forbidden client messages", pd.get("c2s_forbidden_msgs") == 0, pd.get("c2s_forbidden_ids"))
        check(f"{name}: proxy saw zero client PIECE", pd.get("c2s_piece_payload_bytes") == 0 and pd.get("c2s_msgs", {}).get(str(MSG_PIECE), 0) == 0)
        check(f"{name}: proxy saw no HAVE/BITFIELD/EXTENDED from client", all(pd.get("c2s_msgs", {}).get(str(i), 0) == 0 for i in (MSG_HAVE, MSG_BITFIELD, MSG_EXTENDED)))
        check(f"{name}: proxy saw only allowed client control messages", pd.get("c2s_disallowed_msgs") == 0, pd.get("c2s_msgs"))
        other_payload = {k: v for k, v in (pd.get("c2s_payload_bytes") or {}).items() if k not in (str(MSG_REQUEST), str(MSG_CANCEL))}
        check(f"{name}: zero outgoing payload bytes outside request/cancel control fields", len(other_payload) == 0, other_payload)
        check(f"{name}: client sent NOT_INTERESTED shutdown notification", (pd.get("c2s_msgs") or {}).get(str(MSG_NOT_INTERESTED), 0) >= 1, pd.get("c2s_msgs"))
        check(f"{name}: proxy saw client requests", pd.get("c2s_request_frames", 0) > 0)
        check(f"{name}: proxy relayed downloads", pd.get("s2c_piece_frames", 0) > 0 and pd.get("connections", 0) >= 1)
        if inject_expected:
            check(f"{name}: proxy injected a REQUEST for downloaded content", pd.get("injected_requests", 0) >= 1)
            check(f"{name}: engine refused injected peer request", rep.get("refused_requests", 0) >= 1, rep.get("refused_requests"))
        check(f"{name}: tracker reports uploaded=0 always", len(client_ann) >= 2 and all(r["uploaded"] == 0 for r in client_ann), client_ann)
        check(f"{name}: tracker reports port=0 (no listener)", all(r["port"] == 0 for r in client_ann))
        check(f"{name}: tracker got completed event", any(r["event"] == "completed" and r["left"] == 0 for r in client_ann), client_ann)
        if expected_files is not None:
            exp_names = sorted(expected_files)
            check(f"{name}: downloaded file set matches selection", sorted(files.keys()) == exp_names, sorted(files.keys()))
            for rel in exp_names:
                exp = expected_files[rel]
                got = files.get(rel, b"")
                check(f"{name}: file bytes match for {rel}", got == exp, f"got {len(got)} expected {len(exp)}")
            check(f"{name}: no staging leftovers", len(leftovers) == 0, leftovers)
        results[name]["seeder_before"] = s_before
        results[name]["seeder_after"] = seeder.snapshot()
        results[name]["checks"] = [c for c in checks if c["name"].startswith(name + ":")]
        return results[name]

    try:
        # 1. Complete download from the independent libtorrent seeder through the reviewed proxy.
        verify_download_scenario("complete", "complete", expected_files=expected)

        # 2. Selective download: only files 0 and 2.
        verify_download_scenario(
            "selective", "selective", select="0,2",
            expected_files={FILES[0][0]: expected[FILES[0][0]], FILES[2][0]: expected[FILES[2][0]]},
        )

        # 3. Restart with existing completed files in the destination: must not connect or serve.
        dest = evidence_dir / "dest_complete"
        before_hashes = {k: hashlib.sha256(v).hexdigest() for k, v in tree_files(dest).items()}
        pbefore = proxy.stats.snapshot()
        with tracker.lock:
            tbefore = len(tracker.records)
        res_path = evidence_dir / "result_restart.json"
        run = run_harness("restart", manifest, dest, tracker.url, res_path)
        time.sleep(0.2)
        pd = proxy_delta(pbefore)
        after_hashes = {k: hashlib.sha256(v).hexdigest() for k, v in tree_files(dest).items()}
        rep = run["report"] or {}
        results["restart"] = {"run": run, "proxy_delta": pd, "tracker_announces": tracker_new(tbefore),
                               "files": after_hashes}
        check("restart: harness ran", run["exit_code"] == 0, run["stderr"][-300:] + run["stdout"][-300:])
        err_l = (rep.get("error") or "").lower()
        check("restart: refused overwrite before peer use", rep.get("ok") is False and ("existing" in err_l or "exists" in err_l), rep.get("error"))
        check("restart: zero peer connections", rep.get("peers_connected", 0) == 0 and pd.get("connections", 0) == 0, pd.get("connections"))
        check("restart: zero outgoing payload or piece messages", rep.get("payload_sent_bytes", 0) == 0 and pd.get("c2s_piece_payload_bytes", 0) == 0 and pd.get("c2s_msgs", {}).get(str(MSG_PIECE), 0) == 0)
        check("restart: downloaded files unchanged", before_hashes == after_hashes)
        results["restart"]["checks"] = [c for c in checks if c["name"].startswith("restart:")]

        # 4. Kill-switch: default route refused.
        subprocess.run("ip route add default dev dummy0", shell=True, check=True)
        try:
            pbefore = proxy.stats.snapshot()
            with tracker.lock:
                tbefore = len(tracker.records)
            res_path = evidence_dir / "result_blocked_default.json"
            run = run_harness("blocked_default", manifest, evidence_dir / "dest_blocked_default", tracker.url, res_path)
            pd = proxy_delta(pbefore)
            tnew = tracker_new(tbefore)
            rep = run["report"] or {}
            results["blocked_default"] = {"run": run, "proxy_delta": pd, "tracker_announces": tnew}
            check("blocked_default: harness exit 0", run["exit_code"] == 0, run["stderr"][-300:] + run["stdout"][-300:])
            check("blocked_default: state blocked", rep.get("state") == 0 and rep.get("ok") is False, rep.get("error"))
            check("blocked_default: default route named in refusal", "default route" in (rep.get("error") or "").lower(), rep.get("error"))
            check("blocked_default: no tracker contact", len(tnew) == 0, tnew)
            check("blocked_default: no peer connection", pd.get("connections", 0) == 0 and rep.get("peers_connected", 0) == 0)
            check("blocked_default: zero payload", rep.get("payload_sent_bytes", 0) == 0)
            results["blocked_default"]["checks"] = [c for c in checks if c["name"].startswith("blocked_default:")]
        finally:
            subprocess.run("ip route del default dev dummy0", shell=True, check=True)

        # 5. Kill-switch: no interface bound.
        pbefore = proxy.stats.snapshot()
        with tracker.lock:
            tbefore = len(tracker.records)
        res_path = evidence_dir / "result_blocked_nodevice.json"
        run = run_harness("blocked_nodevice", manifest, evidence_dir / "dest_blocked_nodevice", tracker.url, res_path)
        pd = proxy_delta(pbefore)
        tnew = tracker_new(tbefore)
        rep = run["report"] or {}
        results["blocked_nodevice"] = {"run": run, "proxy_delta": pd, "tracker_announces": tnew}
        check("blocked_nodevice: harness exit 0", run["exit_code"] == 0, run["stderr"][-300:] + run["stdout"][-300:])
        check("blocked_nodevice: state blocked", rep.get("state") == 0 and rep.get("ok") is False, rep.get("error"))
        check("blocked_nodevice: no tracker contact", len(tnew) == 0, tnew)
        check("blocked_nodevice: no peer connection", pd.get("connections", 0) == 0 and rep.get("peers_connected", 0) == 0)
        check("blocked_nodevice: zero payload", rep.get("payload_sent_bytes", 0) == 0)
        results["blocked_nodevice"]["checks"] = [c for c in checks if c["name"].startswith("blocked_nodevice:")]

        # 6. Kill-switch: loopback interface rejected as VPN tunnel.
        pbefore = proxy.stats.snapshot()
        with tracker.lock:
            tbefore = len(tracker.records)
        res_path = evidence_dir / "result_blocked_loopback.json"
        run = run_harness("blocked_loopback", manifest, evidence_dir / "dest_blocked_loopback", tracker.url, res_path, device="lo", local_ip="127.0.0.1")
        pd = proxy_delta(pbefore)
        tnew = tracker_new(tbefore)
        rep = run["report"] or {}
        results["blocked_loopback"] = {"run": run, "proxy_delta": pd, "tracker_announces": tnew}
        check("blocked_loopback: harness exit 0", run["exit_code"] == 0, run["stderr"][-300:] + run["stdout"][-300:])
        check("blocked_loopback: loopback refused", rep.get("state") == 0 and rep.get("ok") is False, rep.get("error"))
        check("blocked_loopback: no tracker contact", len(tnew) == 0, tnew)
        check("blocked_loopback: no peer connection", pd.get("connections", 0) == 0 and rep.get("peers_connected", 0) == 0)
        results["blocked_loopback"]["checks"] = [c for c in checks if c["name"].startswith("blocked_loopback:")]

        # 7. Kill-switch: failed device bind never falls back (unknown device in isolated test mode).
        pbefore = proxy.stats.snapshot()
        with tracker.lock:
            tbefore = len(tracker.records)
        res_path = evidence_dir / "result_blocked_bindfail.json"
        run = run_harness("complete", manifest, evidence_dir / "dest_blocked_bindfail", tracker.url, res_path, device="bs-no-such0")
        pd = proxy_delta(pbefore)
        tnew = tracker_new(tbefore)
        rep = run["report"] or {}
        results["blocked_bindfail"] = {"run": run, "proxy_delta": pd, "tracker_announces": tnew}
        check("blocked_bindfail: did not complete", rep.get("ok") is False, rep.get("error"))
        check("blocked_bindfail: no tracker contact", len(tnew) == 0, tnew)
        check("blocked_bindfail: no peer connection", pd.get("connections", 0) == 0 and rep.get("peers_connected", 0) == 0)
        check("blocked_bindfail: zero payload", rep.get("payload_sent_bytes", 0) == 0)
        results["blocked_bindfail"]["checks"] = [c for c in checks if c["name"].startswith("blocked_bindfail:")]
    finally:
        if seeder:
            seeder.stop()
        proxy.stop()
        tracker.stop()
        tcpdump.send_signal(signal.SIGINT)
        try:
            tcpdump.wait(timeout=5)
        except subprocess.TimeoutExpired:
            tcpdump.kill()

    pcap_summary = parse_pcap(pcap_path) if pcap_path.exists() else {"error": "no pcap"}
    results["pcap"] = pcap_summary
    # Independent packet-level checks.
    check("pcap: capture exists and has packets", pcap_summary.get("packets", 0) > 20, pcap_summary.get("error"))
    check("pcap: no inbound connection attempts to BloodSwarm", pcap_summary.get("inbound_syn_to_bloodswarm", 0) == 0, pcap_summary.get("inbound_syn_to_bloodswarm"))
    check("pcap: BloodSwarm sent outgoing SYNs only", pcap_summary.get("client_syn", 0) > 0)
    check("pcap: no UDP/DNS packets from BloodSwarm", pcap_summary.get("udp_from_bloodswarm", 0) == 0, pcap_summary.get("udp_from_bloodswarm"))
    flows = pcap_summary.get("flows", {})
    pcap_c2s_payload = sum(v.get("payload_bytes", 0) for k, v in flows.items() if k.startswith(f"{BS_IP}:") and f"->{PROXY_IP}:" in k)
    proxy_total_c2s = proxy.stats.snapshot()["total_c2s_bytes"]
    check("pcap: client-to-proxy payload bytes match proxy count", pcap_c2s_payload == proxy_total_c2s, f"pcap={pcap_c2s_payload} proxy={proxy_total_c2s}")
    seeder_total_upload = seeder.snapshot()["total_payload_upload"] if seeder else 0
    results["summary"] = {
        "libtorrent_version": lt.__version__,
        "checks_total": len(checks),
        "checks_passed": sum(1 for c in checks if c["pass"]),
        "checks_failed": [c for c in checks if not c["pass"]],
        "proxy_totals": proxy.stats.snapshot(),
        "seeder_final": seeder.snapshot() if seeder else None,
        "traffic_note": "Client upload-side payload bytes (MSG_PIECE/MSG_EXTENDED) = 0. Client REQUEST/CANCEL payloads are protocol-control fields, not file content.",
    }
    out = {"ok": all(c["pass"] for c in checks), "checks": checks, "results": results, "summary": results["summary"]}
    (evidence_dir / "summary.json").write_text(json.dumps(out, indent=2, default=str))
    print(json.dumps({"ok": out["ok"], "checks_total": len(checks), "checks_failed": len(out["summary"]["checks_failed"]), "evidence_dir": str(evidence_dir)}, indent=2))
    if not out["ok"]:
        for c in out["summary"]["checks_failed"]:
            print("FAILED CHECK:", json.dumps(c), file=sys.stderr)
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
