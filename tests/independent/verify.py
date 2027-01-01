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
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from testns import TestNetwork, DnsServer, BS_IP as TUN_BS_IP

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
DNS_IP = "10.99.0.5"
SEED_PORT = 6881
BIG_SEED_PORT = 6882
V2_SEED_PORT = 6883
HYBRID_SEED_PORT = 6884
HTTPS_TRACKER_HOST = "tracker.bloodswarm.test"
PIECE_LEN = 32768
BIG_FILES = [("big.bin", 2_000_000)]
BIG_THROTTLE_BPS = 450_000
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


def v2_merkle(leaves):
    if not leaves:
        return bytes(32)
    n = 1
    while n < len(leaves):
        n *= 2
    lvl = list(leaves) + [bytes(32)] * (n - len(leaves))
    while len(lvl) > 1:
        lvl = [hashlib.sha256(lvl[i] + lvl[i + 1]).digest() for i in range(0, len(lvl), 2)]
    return lvl[0]


def v2_piece_hashes(data: bytes, piece_length: int):
    bpp = piece_length // 16384
    roots = []
    pos = 0
    while pos < len(data):
        blocks = []
        for _ in range(bpp):
            if pos >= len(data):
                break
            blk = data[pos:pos + 16384]
            pos += len(blk)
            blocks.append(hashlib.sha256(blk).digest())
        if len(blocks) != bpp:
            if not roots:
                n = 1
                while n < len(blocks):
                    n *= 2
                blocks += [bytes(32)] * (n - len(blocks))
            else:
                blocks += [bytes(32)] * (bpp - len(blocks))
        roots.append(v2_merkle(blocks))
    return roots


def make_v2_fixture(root: Path, tracker_url: str, *, hybrid=False, name="v2swarm.bin", size=400000):
    rng = random.Random(0xB2 if hybrid else 0xA2)
    seed_root = root / "seed_data"
    seed_root.mkdir(parents=True)
    data = rng.randbytes(size)
    path = seed_root / name
    path.write_bytes(data)
    piece_roots = v2_piece_hashes(data, PIECE_LEN)
    bpp = PIECE_LEN // 16384
    pad_piece = v2_merkle([bytes(32)] * bpp)
    n = 1
    while n < len(piece_roots):
        n *= 2
    root_hash = v2_merkle(piece_roots + [pad_piece] * (n - len(piece_roots)))
    info = {
        "file tree": {name: {"": {"length": size, "pieces root": root_hash}}},
        "meta version": 2,
        "name": name,
        "piece length": PIECE_LEN,
    }
    if hybrid:
        info["length"] = size
        info["pieces"] = b"".join(hashlib.sha1(data[o:o + PIECE_LEN]).digest() for o in range(0, len(data), PIECE_LEN))
    doc = {"announce": tracker_url, "info": info, "piece layers": {root_hash: b"".join(piece_roots)}}
    torrent_path = root / "fixture.torrent"
    raw = bencode(doc)
    torrent_path.write_bytes(raw)
    info_raw = bencode(info)
    info_hash = hashlib.sha1(info_raw).hexdigest() if hybrid else hashlib.sha256(info_raw).hexdigest()
    manifest = {
        "torrent_path": str(torrent_path),
        "seed_root": str(seed_root),
        "name": name,
        "files": {name: {"size": size, "sha256": hashlib.sha256(data).hexdigest()}},
        "piece_length": PIECE_LEN,
        "total_size": size,
        "info_hash": info_hash,
        "hybrid": hybrid,
        "v2": True,
    }
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2))
    return manifest, {name: data}


def make_fixture(root: Path, tracker_url: str, files=None, name=TORRENT_NAME, announce_list=None):
    files = files or FILES
    rng = random.Random(0xB100D5 if name == TORRENT_NAME else 0xB16B16)
    seed_root = root / "seed_data"
    torrent_dir = seed_root / name
    torrent_dir.mkdir(parents=True)
    all_data = bytearray()
    expected = {}
    for rel, size in files:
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
        "name": name,
        "piece length": PIECE_LEN,
        "pieces": pieces,
        "files": [{"length": size, "path": rel.split("/")} for rel, size in files],
    }
    doc = {"announce": tracker_url, "info": info}
    if announce_list:
        doc["announce-list"] = announce_list
    torrent_path = root / "fixture.torrent"
    torrent_path.write_bytes(bencode(doc))
    manifest = {
        "torrent_path": str(torrent_path),
        "seed_root": str(seed_root),
        "name": name,
        "files": {rel: {"size": size, "sha256": hashlib.sha256(expected[rel]).hexdigest()} for rel, size in files},
        "piece_length": PIECE_LEN,
        "total_size": sum(s for _, s in files),
        "info_hash": hashlib.sha1(bencode(info)).hexdigest(),
    }
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2))
    return manifest, expected


# ---------- reference seeder (libtorrent) ----------

class ReferenceSeeder:
    def __init__(self, manifest, log_path: Path, port=SEED_PORT):
        self.manifest = manifest
        self.log_path = log_path
        self.port = port
        self.session = None
        self.handle = None
        self.stop_event = threading.Event()
        self.thread = None

    def start(self):
        settings = {
            "listen_interfaces": f"{SEED_IP}:{self.port}",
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
    def __init__(self, proxy_addr, bind_ip=None, ssl_context=None, scheme="http", url_host=None, interval=60):
        self.proxy_addr = proxy_addr
        self.records = []
        self.lock = threading.Lock()
        self.bind_ip = bind_ip or TRACKER_IP
        self.scheme = scheme
        self.url_host = url_host or self.bind_ip
        self.interval = interval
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
                is_client = peer_id.startswith(b"-BS03") or peer_id.startswith(b"-BS02")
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
                body = b"d8:intervali" + str(int(tracker.interval)).encode() + b"e5:peers" + str(len(peers)).encode() + b":" + peers + b"e"
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer((self.bind_ip, 0), Handler)
        if ssl_context is not None:
            self.server.socket = ssl_context.wrap_socket(self.server.socket, server_side=True)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self):
        return f"{self.scheme}://{self.url_host}:{self.port}/announce"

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
        self.c2s_request_pieces = []
        self.c2s_piece_payload_bytes = 0
        self.c2s_ext_handshakes = 0
        self.c2s_ut_metadata_requests = 0
        self.c2s_ut_metadata_data = 0
        self.c2s_ut_metadata_reject = 0
        self.c2s_ext_other = 0
        self.injected_metadata_requests = 0
        self.injected_unsupported_ext = 0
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
                        if len(payload) >= 4:
                            self.stats.c2s_request_pieces.append(struct.unpack("!I", payload[:4])[0])
                    if mid == MSG_EXTENDED:
                        if len(payload) == 0:
                            self.stats.c2s_ext_other += 1
                        else:
                            eid = payload[0]
                            body = payload[1:]
                            if eid == 0:
                                self.stats.c2s_ext_handshakes += 1
                            elif b"8:msg_typei0e" in body:
                                self.stats.c2s_ut_metadata_requests += 1
                            elif b"8:msg_typei1e" in body:
                                self.stats.c2s_ut_metadata_data += 1
                            elif b"8:msg_typei2e" in body:
                                self.stats.c2s_ut_metadata_reject += 1
                            else:
                                self.stats.c2s_ext_other += 1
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
    def __init__(self, inject_request=False, seed_port=SEED_PORT, inject_metadata_request=False):
        self.stats = WireStats()
        self.inject_request = inject_request
        self.inject_metadata_request = inject_metadata_request
        self.seed_port = seed_port
        self.throttle_bps = 0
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
                ss = socket.create_connection((SEED_IP, self.seed_port), timeout=5)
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

            meta_inject = {"done": False}

            def ext_frame(ext_id, body):
                payload = bytes([ext_id]) + body
                return struct.pack("!I", 1 + len(payload)) + bytes([MSG_EXTENDED]) + payload

            def pump_s2c():
                try:
                    while True:
                        data = ss.recv(65536)
                        if not data:
                            break
                        s2c_ids = s2c_parser.feed(data)
                        if self.throttle_bps > 0:
                            # Pace in small chunks so handshake/bitfield messages are
                            # not held behind a multi-megabyte burst at low rates.
                            off = 0
                            while off < len(data):
                                n = min(1024, len(data) - off)
                                time.sleep(n / float(self.throttle_bps))
                                cs.sendall(data[off:off + n])
                                off += n
                        else:
                            cs.sendall(data)
                        if self.inject_metadata_request and not meta_inject["done"] and MSG_EXTENDED in s2c_ids:
                            meta_inject["done"] = True
                            # Ask the client for metadata (ut_metadata msg_type 0) using
                            # the id the client advertised, then send an unsupported
                            # extension message. The client must never serve metadata
                            # and must not answer unsupported extensions.
                            cs.sendall(ext_frame(1, b"d8:msg_typei0e5:piecei0ee"))
                            cs.sendall(ext_frame(200, b"d3:fooi1ee"))
                            with self.stats.lock:
                                self.stats.injected_metadata_requests += 1
                                self.stats.injected_unsupported_ext += 1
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
    ipv6_packets = 0
    while off + 16 <= len(data):
        _ts, _tu, incl, _orig = struct.unpack(endian + "IIII", data[off:off + 16])
        off += 16
        pkt = data[off:off + incl]
        off += incl
        if len(pkt) < 14:
            continue
        packets += 1
        if linktype in (101, 12):
            # Raw IP (TUN devices).
            if len(pkt) < 1:
                continue
            ver = pkt[0] >> 4
            if ver == 6:
                ipv6_packets += 1
                proto_counts["ipv6"] = proto_counts.get("ipv6", 0) + 1
                continue
            if ver != 4:
                continue
            ip = pkt
        elif linktype == 1:
            ethertype = struct.unpack("!H", pkt[12:14])[0]
            if ethertype == 0x86DD:
                ipv6_packets += 1
                proto_counts["ipv6"] = proto_counts.get("ipv6", 0) + 1
                continue
            ip = pkt[14:]
        elif linktype == 276 and len(pkt) >= 20:
            # Linux cooked capture v2 (SLL2).
            ethertype = struct.unpack("!H", pkt[0:2])[0]
            if ethertype == 0x86DD:
                ipv6_packets += 1
                proto_counts["ipv6"] = proto_counts.get("ipv6", 0) + 1
                continue
            ip = pkt[20:]
        elif linktype == 113 and len(pkt) >= 16:
            ethertype = struct.unpack("!H", pkt[14:16])[0]
            if ethertype == 0x86DD:
                ipv6_packets += 1
                proto_counts["ipv6"] = proto_counts.get("ipv6", 0) + 1
                continue
            ip = pkt[16:]
        else:
            proto_counts[f"linktype-{linktype}"] = proto_counts.get(f"linktype-{linktype}", 0) + 1
            continue
        if linktype != 101 and linktype != 12 and ethertype != 0x0800:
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
            f = flows.setdefault(key, {"packets": 0, "payload_bytes": 0, "syn": 0, "synack": 0, "segments": []})
            f["packets"] += 1
            if payload > 0:
                seq = struct.unpack("!I", l4[4:8])[0]
                f["segments"].append((seq, payload))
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
    for f in flows.values():
        segs = f.pop("segments", None)
        if not segs:
            continue
        # Count unique TCP payload bytes so retransmissions are not double counted.
        segs.sort()
        total = 0
        cur_s = -1
        cur_e = -1
        for s, n in segs:
            e = s + n
            if cur_e < 0:
                cur_s, cur_e = s, e
            elif s > cur_e:
                total += cur_e - cur_s
                cur_s, cur_e = s, e
            elif e > cur_e:
                cur_e = e
        if cur_e >= 0:
            total += cur_e - cur_s
        f["payload_bytes"] = total
    udp_from_bloodswarm = sum(v["packets"] for k, v in flows.items() if k.startswith(f"udp {BS_IP}:"))
    return {
        "packets": packets,
        "linktype": linktype,
        "proto_counts": proto_counts,
        "ipv6_packets": ipv6_packets,
        "client_syn": client_syn,
        "inbound_syn_to_bloodswarm": inbound_syn,
        "udp_from_bloodswarm": udp_from_bloodswarm,
        "flows": flows,
    }


# ---------- harness runner ----------

def env_snapshot():
    return dict(os.environ)


def _blood_test_cmd(filename):
    """Use the host Blood binary in CI, or the project namespace wrapper locally."""
    override = os.environ.get("BLOODSWARM_BLOOD", "").strip()
    if override:
        return [override, "test", filename]
    wrapper = REPO / "tools" / "blood-ns.sh"
    if (REPO / ".native").is_dir() and wrapper.exists():
        return [str(wrapper), "blood", "test", filename]
    found = shutil.which("blood")
    if found:
        return [found, "test", filename]
    return [str(wrapper), "blood", "test", filename]


def _blood_cmd():
    # Dead first-tier trackers and policy revalidation can exceed the default
    # 30s Blood test-case timeout even when the download itself is healthy.
    return _blood_test_cmd("engine_ref_tests.blood") + [
        "--timeout",
        "bloodswarm.engineref.independent reference seeder download-only harness=120",
    ]


def run_worker_job(job_dir, extra_env=None, timeout=90):
    env = env_snapshot()
    env.update({
        "BLOODSWARM_WORKER_DIR": str(job_dir),
        "BLOODSWARM_WORKER_EXPECT_EXIT": "0",
        "BLOODSWARM_TEST_HARNESS": "1",
    })
    if extra_env:
        env.update(extra_env)
    try:
        res = NET.run_blood(_blood_test_cmd("worker_tests.blood"), env, str(REPO), timeout=timeout)
    except Exception as exc:
        res = {"exit_code": -1, "stdout": "", "stderr": f"worker RPC failed: {exc}", "killed": False, "elapsed_ms": 0}
    return {"exit_code": res.get("exit_code"), "stdout": res.get("stdout", "")[-4000:], "stderr": res.get("stderr", "")[-4000:], "killed": res.get("killed", False), "elapsed_ms": res.get("elapsed_ms", 0)}


NET = None


def run_harness(mode, manifest, dest, tracker_url, result_path, *, extra_peer="", select="", expect_refused=False, device="tun0", local_ip=BS_IP, expect_resume=False, progress_path="", extra_env=None, kill_after_ms=0, kill_after_pieces=0, timeout=240):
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
        "BLOODSWARM_REF_EXPECT_RESUME": "1" if expect_resume else "0",
        "BLOODSWARM_REF_PROGRESS": progress_path,
    })
    if extra_env:
        env.update(extra_env)
    try:
        res = NET.run_blood(_blood_cmd(), env, str(REPO), timeout=timeout, kill_after_ms=kill_after_ms, progress_file=progress_path, kill_after_pieces=kill_after_pieces)
    except Exception as exc:
        res = {"exit_code": -1, "stdout": "", "stderr": f"harness RPC failed: {exc}", "killed": False, "elapsed_ms": 0}
    report = None
    if result_path.exists():
        try:
            report = json.loads(result_path.read_text())
        except Exception as exc:
            report = {"parse_error": str(exc)}
    return {"exit_code": res.get("exit_code"), "stdout": res.get("stdout", "")[-4000:], "stderr": res.get("stderr", "")[-4000:], "report": report, "killed": res.get("killed", False), "elapsed_ms": res.get("elapsed_ms", 0)}


def start_harness_async(*args, **kwargs):
    holder = {}

    def work():
        try:
            holder["run"] = run_harness(*args, **kwargs)
        except Exception as exc:
            holder["error"] = repr(exc)

    t = threading.Thread(target=work, daemon=True)
    t.start()
    return t, holder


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


def final_files(root: Path):
    return {k: v for k, v in tree_files(root).items() if ".bloodswarm-partial" not in k and ".bloodswarm-staging" not in k}


def main():
    global NET
    evidence_dir = Path(os.environ.get("BS_EVIDENCE_DIR", tempfile.mkdtemp(prefix="bs-independent-")))
    evidence_dir.mkdir(parents=True, exist_ok=True)
    fixture_root = evidence_dir / "fixture"
    fixture_root.mkdir()
    big_root = evidence_dir / "fixture_big"
    big_root.mkdir()
    v2_root = evidence_dir / "fixture_v2"
    v2_root.mkdir()
    hybrid_root = evidence_dir / "fixture_hybrid"
    hybrid_root.mkdir()

    # Test-only CA and HTTPS tracker certificate for the production TLS path.
    cert_dir = evidence_dir / "certs"
    cert_dir.mkdir()
    ca_key, ca_pem = cert_dir / "ca.key", cert_dir / "ca.pem"
    srv_key, srv_csr, srv_pem = cert_dir / "tracker.key", cert_dir / "tracker.csr", cert_dir / "tracker.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(ca_key), "-out", str(ca_pem), "-days", "2", "-subj", "/CN=BloodSwarm Isolated Test CA"], check=True, capture_output=True)
    subprocess.run(["openssl", "req", "-newkey", "rsa:2048", "-nodes", "-keyout", str(srv_key), "-out", str(srv_csr), "-subj", f"/CN={HTTPS_TRACKER_HOST}"], check=True, capture_output=True)
    ext_file = cert_dir / "ext.cnf"
    ext_file.write_text(f"subjectAltName=DNS:{HTTPS_TRACKER_HOST}\n")
    subprocess.run(["openssl", "x509", "-req", "-in", str(srv_csr), "-CA", str(ca_pem), "-CAkey", str(ca_key), "-CAcreateserial", "-out", str(srv_pem), "-days", "2", "-extfile", str(ext_file)], check=True, capture_output=True)

    # Isolated tunnel network: client namespace with genuine TUN devices.
    net = TestNetwork()
    NET = net
    dns = DnsServer(records={
        ("A", HTTPS_TRACKER_HOST): TRACKER_IP,
        ("AAAA", HTTPS_TRACKER_HOST): "fd00::3",
        ("AAAA", "ipv6only.bloodswarm.test"): "fd00::3",
    })
    resolv_ok = evidence_dir / "resolv.ok"
    resolv_ok.write_text(f"nameserver {DNS_IP}\n")
    resolv_bad = evidence_dir / "resolv.bad"
    resolv_bad.write_text("nameserver 10.99.0.9\n")
    base_env = {"SSL_CERT_FILE": str(ca_pem)}

    # Proxies and trackers. The HTTP tracker serves the baseline suite; the HTTPS
    # tracker uses the test CA and hostname resolved through the bound tunnel DNS.
    proxy = Proxy(inject_request=True)
    big_proxy = Proxy(inject_request=False, seed_port=BIG_SEED_PORT)
    big_proxy.throttle_bps = BIG_THROTTLE_BPS
    meta_proxy = Proxy(inject_request=False, seed_port=SEED_PORT, inject_metadata_request=True)
    v2_proxy = Proxy(inject_request=False, seed_port=V2_SEED_PORT)
    hybrid_proxy = Proxy(inject_request=False, seed_port=HYBRID_SEED_PORT)
    tracker = Tracker((PROXY_IP, proxy.port))
    big_tracker = Tracker((PROXY_IP, big_proxy.port), bind_ip=TRACKER_IP)
    meta_tracker = Tracker((PROXY_IP, meta_proxy.port), bind_ip=TRACKER_IP)
    v2_tracker = Tracker((PROXY_IP, v2_proxy.port), bind_ip=TRACKER_IP)
    hybrid_tracker = Tracker((PROXY_IP, hybrid_proxy.port), bind_ip=TRACKER_IP)
    ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ssl_ctx.load_cert_chain(str(srv_pem), str(srv_key))
    https_tracker = Tracker((PROXY_IP, proxy.port), bind_ip=TRACKER_IP, ssl_context=ssl_ctx, scheme="https", url_host=HTTPS_TRACKER_HOST)
    manifest, expected = make_fixture(fixture_root, tracker.url)
    manifest_big, expected_big = make_fixture(big_root, big_tracker.url, files=BIG_FILES, name="bigswarm")
    tier_root = evidence_dir / "fixture_tier"
    tier_root.mkdir()
    manifest_tier, expected_tier = make_fixture(tier_root, tracker.url, announce_list=[["http://10.99.0.3:1/announce"], [tracker.url]])
    manifest_v2, expected_v2 = make_v2_fixture(v2_root, v2_tracker.url, hybrid=False, name="v2swarm.bin")
    manifest_hybrid, expected_hybrid = make_v2_fixture(hybrid_root, hybrid_tracker.url, hybrid=True, name="hybridswarm.bin")
    seeder = ReferenceSeeder(manifest, evidence_dir / "seeder_status.json")
    seeder.start()
    big_seeder = ReferenceSeeder(manifest_big, evidence_dir / "seeder_big_status.json", port=BIG_SEED_PORT)
    big_seeder.start()
    v2_seeder = ReferenceSeeder(manifest_v2, evidence_dir / "seeder_v2_status.json", port=V2_SEED_PORT)
    v2_seeder.start()
    hybrid_seeder = ReferenceSeeder(manifest_hybrid, evidence_dir / "seeder_hybrid_status.json", port=HYBRID_SEED_PORT)
    hybrid_seeder.start()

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

    def tracker_snapshot(tobj):
        with tobj.lock:
            return len(tobj.records), json.loads(json.dumps(tobj.records))

    def tracker_since(tobj, before):
        with tobj.lock:
            return json.loads(json.dumps(tobj.records[before:]))

    def parse_progress(path):
        kv = {}
        try:
            for ln in Path(path).read_text().splitlines():
                if "=" in ln:
                    k, v = ln.split("=", 1)
                    if k == "tracker_line":
                        kv.setdefault("tracker_lines", []).append(v)
                    else:
                        kv[k] = v
        except Exception:
            return None
        return kv

    def wait_progress(path, predicate, timeout=15):
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            p = parse_progress(path)
            if p is not None:
                last = p
                try:
                    if predicate(p):
                        return p
                except Exception:
                    pass
            time.sleep(0.05)
        return last

    def wait_proxy_quiet(proxy, timeout=6.0, stable_s=1.0):
        deadline = time.time() + timeout
        prev = proxy.stats.snapshot()
        stable_since = time.time()
        while time.time() < deadline:
            time.sleep(0.2)
            cur = proxy.stats.snapshot()
            same = (
                cur.get("total_c2s_bytes") == prev.get("total_c2s_bytes")
                and cur.get("total_s2c_bytes") == prev.get("total_s2c_bytes")
            )
            if same:
                if time.time() - stable_since >= stable_s:
                    return prev, cur, True
            else:
                prev = cur
                stable_since = time.time()
        cur = proxy.stats.snapshot()
        return prev, cur, (
            cur.get("total_c2s_bytes") == prev.get("total_c2s_bytes")
            and cur.get("total_s2c_bytes") == prev.get("total_s2c_bytes")
        )

    def partial_dirs(root: Path):
        return [p for p in dirs(root) if ".bloodswarm-partial" in p]

    def make_restart_env():
        return dict(base_env)

    def verify_download_scenario(name, mode, *, select="", expected_files=None, inject_expected=True):
        dest = evidence_dir / f"dest_{name}"
        res_path = evidence_dir / f"result_{name}.json"
        pbefore = proxy.stats.snapshot()
        with tracker.lock:
            tbefore = len(tracker.records)
        s_before = seeder.snapshot() if seeder else None
        alt_before = net.alt_snapshot()
        run = run_harness(mode, manifest, dest, tracker.url, res_path, select=select, expect_refused=inject_expected, extra_env=base_env)
        time.sleep(0.2)
        alt_after = net.alt_snapshot()
        pd = proxy_delta(pbefore)
        tnew = tracker_new(tbefore)
        client_ann = [r for r in tnew if r["is_bloodswarm"]]
        files = tree_files(dest)
        leftovers = partial_dirs(dest) + [p for p in dirs(dest) if ".bloodswarm-staging" in p]
        rep = run["report"] or {}
        check(f"{name}: no traffic on the alternative route", alt_after["client_packets"] == alt_before["client_packets"] and alt_after["server_packets"] == alt_before["server_packets"], alt_after)
        check(f"{name}: measured outbound control accounting", rep.get("control_bytes_sent", 0) > 0 and rep.get("control_msgs_sent", 0) > 0 and rep.get("forbidden_attempts") == 0, {k: rep.get(k) for k in ("control_bytes_sent", "control_msgs_sent", "forbidden_attempts")})
        check(f"{name}: tracker success reported with interval", "ok" in (rep.get("tracker_status") or "") and rep.get("announce_interval_s") == 60, rep.get("tracker_status"))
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
        if name == "selective":
            started = [r for r in client_ann if r["event"] == "started"]
            check(f"{name}: started left is whole-torrent remaining", bool(started) and started[0]["left"] == manifest["total_size"], {"started": started, "total_size": manifest["total_size"]})
            check(f"{name}: partial selection does not announce completed", not any(r["event"] == "completed" for r in client_ann), client_ann)
            check(f"{name}: no announce claims left=0 while unselected pieces remain", all(r["left"] > 0 for r in client_ann), client_ann)
            check(f"{name}: completed_event_reported is false", rep.get("completed_event_reported") is False, rep.get("completed_event_reported"))
        else:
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
        results[name]["alt_before"] = alt_before
        results[name]["alt_after"] = alt_after
        return results[name]

    def verify_extra_download(name, man, exp, trk, prx, sd):
        dest = evidence_dir / f"dest_{name}"
        res_path = evidence_dir / f"result_{name}.json"
        pbefore = prx.stats.snapshot()
        tidx, _ = tracker_snapshot(trk)
        alt_before = net.alt_snapshot()
        run = run_harness("complete", man, dest, trk.url, res_path, extra_env=base_env)
        time.sleep(0.2)
        alt_after = net.alt_snapshot()
        pd = prx.stats.delta(pbefore)
        tnew = tracker_since(trk, tidx)
        client_ann = [r for r in tnew if r["is_bloodswarm"]]
        files = tree_files(dest)
        leftovers = [p for p in dirs(dest) if ".bloodswarm-partial" in p or ".bloodswarm-staging" in p]
        rep = run["report"] or {}
        check(f"{name}: harness exit 0", run["exit_code"] == 0, run["stderr"][-300:] + run["stdout"][-300:])
        check(f"{name}: report ok with verified pieces", rep.get("ok") is True and rep.get("state") == 2 and rep.get("pieces_verified") == rep.get("pieces_selected") and rep.get("pieces_selected", 0) > 0, rep.get("error", rep))
        check(f"{name}: zero payload bytes sent and no listeners", rep.get("payload_sent_bytes") == 0 and rep.get("piece_msgs_sent") == 0 and rep.get("listening_sockets") == 0, {k: rep.get(k) for k in ("payload_sent_bytes", "piece_msgs_sent", "listening_sockets")})
        check(f"{name}: measured control accounting", rep.get("control_bytes_sent", 0) > 0 and rep.get("control_msgs_sent", 0) > 0 and rep.get("forbidden_attempts") == 0, {k: rep.get(k) for k in ("control_bytes_sent", "control_msgs_sent", "forbidden_attempts")})
        check(f"{name}: proxy saw only allowed download control and zero upload", pd.get("c2s_forbidden_msgs") == 0 and pd.get("c2s_piece_payload_bytes") == 0 and pd.get("c2s_disallowed_msgs") == 0, pd.get("c2s_msgs"))
        check(f"{name}: proxy relayed downloads", pd.get("s2c_piece_frames", 0) > 0 and pd.get("connections", 0) >= 1 and pd.get("c2s_request_frames", 0) > 0, {k: pd.get(k) for k in ("s2c_piece_frames", "connections", "c2s_request_frames")})
        check(f"{name}: tracker reports uploaded=0, port=0 and completed", len(client_ann) >= 2 and all(r["uploaded"] == 0 and r["port"] == 0 for r in client_ann) and any(r["event"] == "completed" and r["left"] == 0 for r in client_ann), client_ann)
        exp_names = sorted(exp)
        check(f"{name}: downloaded file set matches", sorted(files.keys()) == exp_names and all(files.get(k) == v for k, v in exp.items()), sorted(files.keys()))
        check(f"{name}: no staging leftovers", len(leftovers) == 0, leftovers)
        check(f"{name}: no traffic on the alternative route", alt_after["client_packets"] == alt_before["client_packets"] and alt_after["server_packets"] == alt_before["server_packets"], alt_after)
        results[name] = {
            "run": run, "proxy_delta": pd, "tracker_announces": tnew,
            "files": {k: {"size": len(v), "sha256": hashlib.sha256(v).hexdigest()} for k, v in files.items()},
            "seeder_before": sd.snapshot(), "seeder_after": sd.snapshot(), "staging_leftovers": leftovers,
            "checks": [c for c in checks if c["name"].startswith(name + ":")],
        }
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
        run = run_harness("restart", manifest, dest, tracker.url, res_path, extra_env=base_env)
        time.sleep(0.2)
        pd = proxy_delta(pbefore)
        tnew_restart = tracker_new(tbefore)
        after_hashes = {k: hashlib.sha256(v).hexdigest() for k, v in tree_files(dest).items()}
        rep = run["report"] or {}
        results["restart"] = {"run": run, "proxy_delta": pd, "tracker_announces": tnew_restart,
                               "files": after_hashes}
        check("restart: harness ran", run["exit_code"] == 0, run["stderr"][-300:] + run["stdout"][-300:])
        err_l = (rep.get("error") or "").lower()
        check("restart: refused overwrite before peer use", rep.get("ok") is False and ("existing" in err_l or "exists" in err_l), rep.get("error"))
        check("restart: zero peer connections", rep.get("peers_connected", 0) == 0 and pd.get("connections", 0) == 0, pd.get("connections"))
        check("restart: zero tracker contact before overwrite refusal", len(tnew_restart) == 0 and rep.get("trackers_announced", 0) == 0, tnew_restart)
        check("restart: zero outgoing payload or piece messages", rep.get("payload_sent_bytes", 0) == 0 and pd.get("c2s_piece_payload_bytes", 0) == 0 and pd.get("c2s_msgs", {}).get(str(MSG_PIECE), 0) == 0)
        check("restart: downloaded files unchanged", before_hashes == after_hashes)
        results["restart"]["checks"] = [c for c in checks if c["name"].startswith("restart:")]

        # 4. Kill-switch: non-tunnel interface carrying the default route refused.
        net.ip("route", "del", "default", "dev", "tun0", check=False)
        net.ip("route", "add", "default", "dev", "dummy0")
        try:
            pbefore = proxy.stats.snapshot()
            with tracker.lock:
                tbefore = len(tracker.records)
            res_path = evidence_dir / "result_blocked_default.json"
            run = run_harness("blocked_default", manifest, evidence_dir / "dest_blocked_default", tracker.url, res_path, device="dummy0", local_ip="", extra_env=base_env)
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
            net.ip("route", "del", "default", "dev", "dummy0", check=False)
            net.ip("route", "add", "default", "dev", "tun0", check=False)

        # 5. Kill-switch: no interface bound.
        pbefore = proxy.stats.snapshot()
        with tracker.lock:
            tbefore = len(tracker.records)
        res_path = evidence_dir / "result_blocked_nodevice.json"
        run = run_harness("blocked_nodevice", manifest, evidence_dir / "dest_blocked_nodevice", tracker.url, res_path, extra_env=base_env)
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
        run = run_harness("blocked_loopback", manifest, evidence_dir / "dest_blocked_loopback", tracker.url, res_path, device="lo", local_ip="127.0.0.1", extra_env=base_env)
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
        run = run_harness("complete", manifest, evidence_dir / "dest_blocked_bindfail", tracker.url, res_path, device="bs-no-such0", extra_env=base_env)
        pd = proxy_delta(pbefore)
        tnew = tracker_new(tbefore)
        rep = run["report"] or {}
        results["blocked_bindfail"] = {"run": run, "proxy_delta": pd, "tracker_announces": tnew}
        check("blocked_bindfail: did not complete", rep.get("ok") is False, rep.get("error"))
        check("blocked_bindfail: no tracker contact", len(tnew) == 0, tnew)
        check("blocked_bindfail: no peer connection", pd.get("connections", 0) == 0 and rep.get("peers_connected", 0) == 0)
        check("blocked_bindfail: zero payload", rep.get("payload_sent_bytes", 0) == 0)
        results["blocked_bindfail"]["checks"] = [c for c in checks if c["name"].startswith("blocked_bindfail:")]

        # 8. Interface policy matrix: virtual non-tunnel interfaces refused; genuine
        # wireguard type accepted by policy (classification of ethernet/wifi/bridge/
        # veth/dummy/tun/tap/ppp is additionally unit-tested in policy_tests.blood).
        pbefore = proxy.stats.snapshot()
        tbefore = len(tracker.records)
        alt_before = net.alt_snapshot()
        for dev in ("bridge0", "veth0", "dummy0"):
            res_path = evidence_dir / f"result_policy_{dev}.json"
            run = run_harness("attempt", manifest, evidence_dir / f"dest_policy_{dev}", tracker.url, res_path, device=dev, local_ip="", extra_env=base_env, timeout=60)
            rep = run["report"] or {}
            check(f"policy_{dev}: harness exited 0", run["exit_code"] == 0, run["stderr"][-300:] + run["stdout"][-300:])
            check(f"policy_{dev}: non-tunnel interface blocked", rep.get("state") == 0 and rep.get("ok") is False and "not a supported vpn tunnel" in (rep.get("error") or "").lower(), rep.get("error"))
            check(f"policy_{dev}: no network contact", rep.get("peers_connected", 0) == 0 and rep.get("trackers_announced", 0) == 0 and rep.get("payload_sent_bytes", 0) == 0, rep.get("error"))
        check("policy_matrix: no tracker contact for rejected interfaces", len(tracker_new(tbefore)) == 0)
        check("policy_matrix: no peer connection for rejected interfaces", proxy_delta(pbefore).get("connections", 0) == 0)
        net.ip("route", "del", "default", "dev", "tun0", check=False)
        net.ip("link", "set", "wg0", "up")
        net.ip("route", "add", "default", "dev", "wg0")
        try:
            res_path = evidence_dir / "result_policy_wg0.json"
            run = run_harness("attempt", manifest, evidence_dir / "dest_policy_wg0", "", res_path, device="wg0", local_ip="10.97.0.1", extra_env=base_env, timeout=60)
            rep = run["report"] or {}
            wg_err = (rep.get("error") or "").lower()
            check("policy_wg0: genuine wireguard tunnel accepted by policy", rep.get("state") == 3 and "not a supported vpn tunnel" not in wg_err and "does not carry a full default route" not in wg_err and "does not exist" not in wg_err, rep.get("error"))
            check("policy_wg0: no peers and zero upload", rep.get("peers_connected", 0) == 0 and rep.get("payload_sent_bytes", 0) == 0)
        finally:
            net.ip("route", "del", "default", "dev", "wg0", check=False)
            net.ip("link", "set", "wg0", "down", check=False)
            net.ip("route", "add", "default", "dev", "tun0", check=False)
        alt_after = net.alt_snapshot()
        check("policy_matrix: no alternative-route traffic", alt_after["client_packets"] == alt_before["client_packets"] and alt_after["server_packets"] == alt_before["server_packets"], alt_after)
        results["policy_matrix"] = {"alt_before": alt_before, "alt_after": alt_after}

        # 9. Tunnel interruption during an active download: protection loss must stop
        # networking immediately, keep verified pieces, and resume only after explicit recovery.
        progress = evidence_dir / "progress_tunnel_down.txt"
        res_path = evidence_dir / "result_tunnel_down.json"
        dest = evidence_dir / "dest_tunnel_down"
        alt_before = net.alt_snapshot()
        t, holder = start_harness_async("attempt", manifest_big, dest, big_tracker.url, res_path, progress_path=str(progress), extra_env={**base_env, "BLOODSWARM_REF_INACTIVITY_MS": "15000"}, timeout=90)
        p = wait_progress(progress, lambda kv: kv.get("running") == "1" and int(kv.get("pieces_verified", "0") or 0) >= 2, timeout=15)
        check("tunnel_down: transfer running with verified pieces before interruption", p is not None and p.get("running") == "1" and int(p.get("pieces_verified", "0") or 0) >= 2, p)
        net.ip("link", "set", "tun0", "down")
        t.join(timeout=40)
        run = holder.get("run", {"report": None, "stderr": holder.get("error", "")})
        rep = run.get("report") or {}
        p_after, p_after2, quiet = wait_proxy_quiet(big_proxy)
        alt_after = net.alt_snapshot()
        check("tunnel_down: protection loss detected", rep.get("state") == 6 and rep.get("protection_lost") is True and rep.get("ok") is False, rep.get("error", rep))
        check("tunnel_down: protection loss named in report", "vpn lost" in (rep.get("error") or "").lower() and "downloads paused" in (rep.get("error") or "").lower(), rep.get("error"))
        check("tunnel_down: verified pieces preserved", rep.get("pieces_verified", 0) >= 1 and rep.get("resumable") is True, rep.get("pieces_verified"))
        check("tunnel_down: zero payload and no final files", rep.get("payload_sent_bytes", 0) == 0 and rep.get("piece_msgs_sent", 0) == 0 and len(final_files(dest)) == 0, list(final_files(dest).keys()))
        check("tunnel_down: partial staging preserved", len(partial_dirs(dest)) >= 1, dirs(dest))
        check("tunnel_down: networking stopped after protection loss", quiet and p_after.get("total_c2s_bytes") == p_after2.get("total_c2s_bytes") and p_after.get("total_s2c_bytes") == p_after2.get("total_s2c_bytes"), {"c2s": [p_after.get("total_c2s_bytes"), p_after2.get("total_c2s_bytes")], "s2c": [p_after.get("total_s2c_bytes"), p_after2.get("total_s2c_bytes")]})
        check("tunnel_down: no alternative-route fallback", alt_after["client_packets"] == alt_before["client_packets"] and alt_after["server_packets"] == alt_before["server_packets"], alt_after)
        net.ip("link", "set", "tun0", "up")
        net.ip("route", "add", "default", "dev", "tun0", check=False)
        run2 = run_harness("complete", manifest_big, dest, big_tracker.url, evidence_dir / "result_tunnel_down_resume.json", expect_resume=True, extra_env={**base_env, "BLOODSWARM_REF_INACTIVITY_MS": "15000"}, timeout=120)
        rep2 = run2["report"] or {}
        files2 = tree_files(dest)
        check("tunnel_down: explicit recovery resumes and completes", rep2.get("ok") is True and rep2.get("resumed_pieces", 0) > 0 and rep2.get("resumed_bytes", 0) > 0, rep2.get("error", rep2))
        check("tunnel_down: resumed file matches", files2.get("big.bin") == expected_big["big.bin"], len(files2.get("big.bin", b"")))
        check("tunnel_down: no staging leftovers after resume", len(partial_dirs(dest)) == 0, dirs(dest))
        results["tunnel_down"] = {"run": run, "resume_run": run2, "alt_before": alt_before, "alt_after": alt_after}

        # 10. Interface replacement during an active transfer: same name, new ifindex must
        # be detected as a replacement and stop networking.
        progress = evidence_dir / "progress_replace.txt"
        res_path = evidence_dir / "result_replace.json"
        dest = evidence_dir / "dest_replace"
        t, holder = start_harness_async("attempt", manifest_big, dest, big_tracker.url, res_path, progress_path=str(progress), extra_env={**base_env, "BLOODSWARM_REF_INACTIVITY_MS": "15000"}, timeout=90)
        p = wait_progress(progress, lambda kv: kv.get("running") == "1" and int(kv.get("pieces_verified", "0") or 0) >= 2, timeout=15)
        check("replace: transfer running before interface replacement", p is not None and p.get("running") == "1", p)
        net.replace_tun()
        t.join(timeout=40)
        run = holder.get("run", {"report": None, "stderr": holder.get("error", "")})
        rep = run.get("report") or {}
        rep_err = (rep.get("error") or "").lower()
        check("replace: interface replacement detected", rep.get("state") == 6 and rep.get("protection_lost") is True and "replaced" in rep_err, rep.get("error", rep))
        check("replace: verified pieces preserved", rep.get("pieces_verified", 0) >= 1 and rep.get("resumable") is True, rep.get("pieces_verified"))
        check("replace: partial staging preserved", len(partial_dirs(dest)) >= 1 and len(final_files(dest)) == 0, dirs(dest))
        run2 = run_harness("complete", manifest_big, dest, big_tracker.url, evidence_dir / "result_replace_resume.json", expect_resume=True, extra_env={**base_env, "BLOODSWARM_REF_INACTIVITY_MS": "15000"}, timeout=120)
        rep2 = run2["report"] or {}
        check("replace: resumes and completes on the new tunnel identity", rep2.get("ok") is True and rep2.get("resumed_pieces", 0) > 0 and tree_files(dest).get("big.bin") == expected_big["big.bin"], rep2.get("error", rep2))
        results["replace"] = {"run": run, "resume_run": run2}

        # 11. Legitimate VPN def1 default routes (0.0.0.0/1 + 128.0.0.0/1) accepted;
        # removing half of the pair during a transfer is detected as protection loss.
        net.ip("route", "del", "default", "dev", "tun0")
        net.ip("route", "add", "0.0.0.0/1", "dev", "tun0")
        net.ip("route", "add", "128.0.0.0/1", "dev", "tun0")
        dest_def1 = evidence_dir / "dest_def1"
        run = run_harness("complete", manifest, dest_def1, tracker.url, evidence_dir / "result_def1.json", extra_env=base_env, timeout=120)
        rep = run["report"] or {}
        files = tree_files(dest_def1)
        check("def1: legitimate VPN def1 routes accepted", rep.get("ok") is True and rep.get("state") == 2, rep.get("error", rep))
        check("def1: downloaded files match", all(files.get(k) == v for k, v in expected.items()) and len(files) == len(expected), sorted(files.keys()))
        progress = evidence_dir / "progress_def1_loss.txt"
        dest = evidence_dir / "dest_def1_loss"
        t, holder = start_harness_async("attempt", manifest_big, dest, big_tracker.url, evidence_dir / "result_def1_loss.json", progress_path=str(progress), extra_env={**base_env, "BLOODSWARM_REF_INACTIVITY_MS": "15000"}, timeout=90)
        p = wait_progress(progress, lambda kv: kv.get("running") == "1" and int(kv.get("pieces_verified", "0") or 0) >= 2, timeout=15)
        check("def1_loss: transfer running before partial route removal", p is not None and p.get("running") == "1", p)
        net.ip("route", "del", "128.0.0.0/1", "dev", "tun0")
        t.join(timeout=40)
        rep = (holder.get("run") or {}).get("report") or {}
        check("def1_loss: incomplete route policy detected", rep.get("state") == 6 and rep.get("protection_lost") is True and "full default route" in (rep.get("error") or "").lower(), rep.get("error", rep))
        check("def1_loss: verified progress kept", rep.get("pieces_verified", 0) >= 1 and rep.get("resumable") is True, rep.get("pieces_verified"))
        net.ip("route", "del", "0.0.0.0/1", "dev", "tun0", check=False)
        net.ip("route", "add", "default", "dev", "tun0")
        run2 = run_harness("complete", manifest_big, dest, big_tracker.url, evidence_dir / "result_def1_loss_resume.json", expect_resume=True, extra_env={**base_env, "BLOODSWARM_REF_INACTIVITY_MS": "15000"}, timeout=120)
        rep2 = run2["report"] or {}
        check("def1_loss: resumes and completes after restoring default route", rep2.get("ok") is True and rep2.get("resumed_pieces", 0) > 0 and tree_files(dest).get("big.bin") == expected_big["big.bin"], rep2.get("error", rep2))
        results["def1"] = {"run": run, "loss_resume": run2}

        # 12. Route changed to an alternative interface: fail closed, zero fallback traffic.
        alt_before = net.alt_snapshot()
        progress = evidence_dir / "progress_route_alt.txt"
        dest = evidence_dir / "dest_route_alt"
        t, holder = start_harness_async("attempt", manifest_big, dest, big_tracker.url, evidence_dir / "result_route_alt.json", progress_path=str(progress), extra_env={**base_env, "BLOODSWARM_REF_INACTIVITY_MS": "15000"}, timeout=90)
        p = wait_progress(progress, lambda kv: kv.get("running") == "1" and int(kv.get("pieces_verified", "0") or 0) >= 2, timeout=15)
        check("route_alt: transfer running before route change", p is not None and p.get("running") == "1", p)
        # Pause forwarding so remote in-flight data cannot trigger kernel RSTs on a
        # closed port after the default route moves; the engine policy check must
        # still detect the route change and send nothing over the alternative path.
        net.pause_forwarding()
        net.ip("route", "del", "default", "dev", "tun0")
        net.ip("route", "add", "default", "dev", "alt0")
        t.join(timeout=40)
        rep = (holder.get("run") or {}).get("report") or {}
        alt_after = net.alt_snapshot()
        check("route_alt: route policy loss detected", rep.get("state") == 6 and rep.get("protection_lost") is True and "full default route" in (rep.get("error") or "").lower(), rep.get("error", rep))
        check("route_alt: zero traffic fell back to the alternative route", alt_after["client_packets"] == alt_before["client_packets"] and alt_after["server_packets"] == alt_before["server_packets"], alt_after)
        net.ip("route", "del", "default", "dev", "alt0", check=False)
        net.ip("route", "add", "default", "dev", "tun0")
        net.resume_forwarding()
        run2 = run_harness("complete", manifest_big, dest, big_tracker.url, evidence_dir / "result_route_alt_resume.json", expect_resume=True, extra_env={**base_env, "BLOODSWARM_REF_INACTIVITY_MS": "15000"}, timeout=120)
        rep2 = run2["report"] or {}
        check("route_alt: resumes and completes after policy restoration", rep2.get("ok") is True and rep2.get("resumed_pieces", 0) > 0 and tree_files(dest).get("big.bin") == expected_big["big.bin"], rep2.get("error", rep2))
        results["route_alt"] = {"alt_before": alt_before, "alt_after": alt_after, "resume_run": run2}

        # 12a. Tracker tier failover: first tier fails, second tier succeeds.
        tier_res = verify_extra_download("tracker_tier_failover", manifest_tier, expected_tier, tracker, proxy, seeder)
        tier_rep = (tier_res.get("run") or {}).get("report") or {}
        check("tracker_tier_failover: first tier failed and second tier succeeded", tier_rep.get("tracker_errors", 0) >= 1 and tier_rep.get("trackers_announced", 0) >= 1 and "ok" in (tier_rep.get("tracker_status") or ""), tier_rep.get("tracker_status"))

        # 12b. Pure v2 and hybrid downloads from independent libtorrent seeders.
        verify_extra_download("v2_pure", manifest_v2, expected_v2, v2_tracker, v2_proxy, v2_seeder)
        verify_extra_download("hybrid_v2", manifest_hybrid, expected_hybrid, hybrid_tracker, hybrid_proxy, hybrid_seeder)

        # 12c. Magnet metadata retrieval through the hidden background worker (BEP 9/10).
        meta_job = evidence_dir / "worker_metadata"
        meta_job.mkdir()
        magnet = f"magnet:?xt=urn:btih:{manifest['info_hash']}&dn={TORRENT_NAME}&tr={urllib.parse.quote(meta_tracker.url, safe='')}&x.pe={PROXY_IP}:{meta_proxy.port}"
        (meta_job / "request.txt").write_text("\n".join([
            "mode=metadata",
            "device=tun0",
            f"local_ip={BS_IP}",
            f"magnet={magnet}",
            f"tracker={meta_tracker.url}",
            "max_peers=8",
            "inactivity_ms=15000",
            "test_mode=1", "allow_http=1", "allow_private=1",
        ]) + "\n")
        mp_before = meta_proxy.stats.snapshot()
        mt_idx, _ = tracker_snapshot(meta_tracker)
        mrun = run_worker_job(meta_job, extra_env=base_env)
        mpd = meta_proxy.stats.delta(mp_before)
        mst = parse_progress(meta_job / "status.txt") or {}
        fetched = meta_job / "fetched.torrent"
        fetched_ok = False
        fetched_hash = ""
        if fetched.exists():
            try:
                ti = lt.torrent_info(lt.bdecode(fetched.read_bytes()))
                fetched_ok = ti.name() == TORRENT_NAME
                fetched_hash = str(ti.info_hashes().v1).lower()
            except Exception:
                fetched_ok = False
        mnew = tracker_since(meta_tracker, mt_idx)
        mclient_ann = [r for r in mnew if r["is_bloodswarm"]]
        check("magnet_metadata: worker exit 0", mrun["exit_code"] == 0, mrun["stderr"][-300:] + mrun["stdout"][-300:])
        check("magnet_metadata: verified metadata saved as torrent", mst.get("state") == "2" and mst.get("metadata_done") == "1" and int(mst.get("metadata_size", "0") or 0) > 0 and mst.get("metadata_got") == mst.get("metadata_size") and fetched_ok, {"status": mst, "fetched_ok": fetched_ok})
        check("magnet_metadata: fetched info hash matches magnet", fetched_hash == manifest["info_hash"].lower(), {"got": fetched_hash, "want": manifest["info_hash"]})
        check("magnet_metadata: wire used only BEP10 handshake and ut_metadata requests", mpd.get("connections", 0) >= 1 and mpd.get("c2s_ext_handshakes", 0) >= 1 and mpd.get("c2s_ut_metadata_requests", 0) >= 1 and mpd.get("c2s_ut_metadata_data", 0) == 0 and mpd.get("c2s_ut_metadata_reject", 0) == 0 and mpd.get("c2s_piece_payload_bytes") == 0 and mpd.get("c2s_msgs", {}).get(str(MSG_REQUEST), 0) == 0 and mpd.get("c2s_ext_other", 0) == 0, mpd)
        check("magnet_metadata: never served metadata; unsupported extension ignored", mpd.get("injected_metadata_requests", 0) >= 1 and mpd.get("injected_unsupported_ext", 0) >= 1 and int(mst.get("refused_requests", "0") or 0) >= 1 and int(mst.get("ignored_extended", "0") or 0) >= 1, {"stats": {k: mpd.get(k) for k in ("injected_metadata_requests", "injected_unsupported_ext")}, "status": mst})
        check("magnet_metadata: zero payload, no listeners, measured control bytes", int(mst.get("control_bytes_sent", "0") or 0) > 0 and mst.get("forbidden_attempts") == "0" and mst.get("file_payload_bytes_sent") == "0" and mst.get("listening_sockets") == "0", mst)
        check("magnet_metadata: tracker reports uploaded=0 and port=0", len(mclient_ann) >= 1 and all(r["uploaded"] == 0 and r["port"] == 0 for r in mclient_ann), mclient_ann)
        results["magnet_metadata"] = {"run": mrun, "status": mst, "proxy_delta": mpd, "tracker_announces": mnew}

        # 12d. Download worker: request/status files, priority scheduling, pause-safe files.
        dl_job = evidence_dir / "worker_download"
        dl_job.mkdir()
        dl_dest = evidence_dir / "dest_worker_download"
        (dl_job / "request.txt").write_text("\n".join([
            "mode=download",
            f"dest={dl_dest}",
            "device=tun0",
            f"local_ip={BS_IP}",
            f"torrent_path={manifest['torrent_path']}",
            "priority=132",
            f"tracker={tracker.url}",
            "max_peers=8",
            "inactivity_ms=30000",
            "test_mode=1", "allow_http=1", "allow_private=1",
        ]) + "\n")
        dp_before = proxy.stats.snapshot()
        dt_idx, _ = tracker_snapshot(tracker)
        drun = run_worker_job(dl_job, extra_env=base_env)
        dpd = proxy.stats.delta(dp_before)
        dst = parse_progress(dl_job / "status.txt") or {}
        dfiles = tree_files(dl_dest)
        dleft = [p for p in dirs(dl_dest) if ".bloodswarm-partial" in p or ".bloodswarm-staging" in p]
        dnew = tracker_since(tracker, dt_idx)
        dclient_ann = [r for r in dnew if r["is_bloodswarm"]]
        check("worker_download: exit 0", drun["exit_code"] == 0, drun["stderr"][-300:] + drun["stdout"][-300:])
        check("worker_download: status file reports completion", dst.get("state") == "2" and dst.get("completed_reported") == "1" and dst.get("pieces_verified") == dst.get("pieces_selected") and int(dst.get("pieces_verified", "0") or 0) > 0, dst)
        check("worker_download: zero payload upload and no listeners", dst.get("file_payload_bytes_sent") == "0" and dst.get("piece_msgs_sent") == "0" and dst.get("listening_sockets") == "0" and dst.get("forbidden_attempts") == "0", dst)
        check("worker_download: files match and no staging leftovers", sorted(dfiles.keys()) == sorted(expected.keys()) and all(dfiles.get(k) == v for k, v in expected.items()) and len(dleft) == 0, sorted(dfiles.keys()))
        check("worker_download: proxy saw allowed messages only", dpd.get("c2s_forbidden_msgs") == 0 and dpd.get("c2s_piece_payload_bytes") == 0 and dpd.get("c2s_disallowed_msgs") == 0 and dpd.get("s2c_piece_frames", 0) > 0, dpd.get("c2s_msgs"))
        req_pieces = dpd.get("c2s_request_pieces") or []
        high_first = len(req_pieces) >= 8 and all(37 <= p <= 102 for p in req_pieces[:8])
        check("worker_download: file priority schedules high-priority pieces first", high_first, req_pieces[:16])
        check("worker_download: tracker uploaded=0, port=0, completed", len(dclient_ann) >= 2 and all(r["uploaded"] == 0 and r["port"] == 0 for r in dclient_ann) and any(r["event"] == "completed" and r["left"] == 0 for r in dclient_ann), dclient_ann)
        results["worker_download"] = {"run": drun, "status": dst, "proxy_delta": dpd, "request_pieces": req_pieces[:64]}

        # 12e. Local recheck worker never contacts the network.
        rc_job = evidence_dir / "worker_recheck"
        rc_job.mkdir()
        (rc_job / "request.txt").write_text("\n".join([
            "mode=recheck",
            f"dest={dl_dest}",
            f"torrent_path={manifest['torrent_path']}",
            "priority=132",
            "device=tun0",
            f"local_ip={BS_IP}",
            "test_mode=1", "allow_http=1", "allow_private=1",
        ]) + "\n")
        rrun = run_worker_job(rc_job, extra_env=base_env)
        rst = parse_progress(rc_job / "status.txt") or {}
        check("worker_recheck: exit 0 with integrity ok", rrun["exit_code"] == 0 and rst.get("recheck") == "1" and rst.get("integrity_ok") == "1" and rst.get("pieces_verified") == rst.get("pieces_selected") and int(rst.get("pieces_selected", "0") or 0) > 0, {"run": rrun["exit_code"], "status": rst})
        results["worker_recheck"] = {"run": rrun, "status": rst}

        # 13. Production HTTPS tracker with real TLS validation and bound-route DNS.
        dns_before = len(dns.snapshot()["queries"])
        https_idx, _ = tracker_snapshot(https_tracker)
        alt_before = net.alt_snapshot()
        dest = evidence_dir / "dest_https"
        run = run_harness("complete", manifest, dest, https_tracker.url, evidence_dir / "result_https.json", extra_env={**base_env, "BLOODSWARM_TEST_RESOLV_CONF": str(resolv_ok)}, timeout=120)
        rep = run["report"] or {}
        https_new = tracker_since(https_tracker, https_idx)
        client_ann = [r for r in https_new if r["is_bloodswarm"]]
        dns_new = dns.snapshot()["queries"][dns_before:]
        files = tree_files(dest)
        alt_after = net.alt_snapshot()
        check("https_dns: production HTTPS tracker download succeeded", rep.get("ok") is True and rep.get("state") == 2, rep.get("error", rep))
        check("https_dns: downloaded files match", all(files.get(k) == v for k, v in expected.items()) and len(files) == len(expected), sorted(files.keys()))
        check("https_dns: bound DNS received A query from tunnel client", any(q["name"] == HTTPS_TRACKER_HOST and q["qtype"] == 1 and q["src"] == BS_IP for q in dns_new), dns_new)
        check("https_dns: only A queries sent (no AAAA/IPv6 lookups)", len(dns_new) > 0 and all(q["qtype"] == 1 for q in dns_new), dns_new)
        check("https_dns: HTTPS tracker got started and completed with correct accounting", any(r["event"] == "started" and r["left"] == manifest["total_size"] for r in client_ann) and any(r["event"] == "completed" and r["left"] == 0 and r["uploaded"] == 0 and r["port"] == 0 for r in client_ann), client_ann)
        check("https_dns: report shows tracker ok and measured control bytes", "ok" in (rep.get("tracker_status") or "") and rep.get("payload_sent_bytes") == 0 and rep.get("control_bytes_sent", 0) > 0, rep.get("tracker_status"))
        check("https_dns: zero IPv6 and zero alternative-route packets", net.ipv6_packets == 0 and alt_after["client_packets"] == alt_before["client_packets"] and alt_after["server_packets"] == alt_before["server_packets"], {"ipv6": net.ipv6_packets, "alt": alt_after})
        results["https_dns"] = {"run": run, "dns_queries": dns_new, "tracker_announces": https_new}

        # 14. DNS failure: no resolver fallback.
        https_idx, _ = tracker_snapshot(https_tracker)
        run = run_harness("attempt", manifest, evidence_dir / "dest_dns_fail", https_tracker.url, evidence_dir / "result_dns_fail.json", extra_env={**base_env, "BLOODSWARM_TEST_RESOLV_CONF": str(resolv_bad)}, timeout=60)
        rep = run["report"] or {}
        check("dns_failure: resolution failure fails closed", rep.get("ok") is False and rep.get("state") == 3 and rep.get("tracker_errors", 0) >= 1, rep.get("error", rep))
        check("dns_failure: no tracker or peer contact after DNS failure", len(tracker_since(https_tracker, https_idx)) == 0 and rep.get("peers_connected", 0) == 0, rep.get("error"))
        check("dns_failure: failure surfaced in tracker status", "failed" in (rep.get("tracker_status") or "").lower() or "resolve" in (rep.get("tracker_status") or "").lower(), rep.get("tracker_status"))
        results["dns_failure"] = {"run": run}

        # 15. IPv6-only tracker hostname: no AAAA lookup, fail closed over IPv4 only.
        dns_before = len(dns.snapshot()["queries"])
        ipv6_url = https_tracker.url.replace(HTTPS_TRACKER_HOST, "ipv6only.bloodswarm.test")
        run = run_harness("attempt", manifest, evidence_dir / "dest_ipv6only", ipv6_url, evidence_dir / "result_ipv6only.json", extra_env={**base_env, "BLOODSWARM_TEST_RESOLV_CONF": str(resolv_ok)}, timeout=60)
        rep = run["report"] or {}
        dns_new = dns.snapshot()["queries"][dns_before:]
        check("ipv6_only: AAAA-only host fails closed over IPv4", rep.get("ok") is False and rep.get("state") == 3 and rep.get("peers_connected", 0) == 0, rep.get("error", rep))
        check("ipv6_only: only A query made and zero IPv6 packets", any(q["name"] == "ipv6only.bloodswarm.test" and q["qtype"] == 1 for q in dns_new) and all(q["qtype"] == 1 for q in dns_new) and net.ipv6_packets == 0, {"dns": dns_new, "ipv6": net.ipv6_packets})
        results["ipv6_only"] = {"run": run, "dns_queries": dns_new}

        # 16. Forced termination (SIGKILL) mid-download, then restart with recheck.
        dest = evidence_dir / "dest_crash"
        progress = evidence_dir / "progress_crash.txt"
        run = run_harness("crash", manifest_big, dest, big_tracker.url, evidence_dir / "result_crash.json", progress_path=str(progress), kill_after_pieces=3, extra_env={**base_env, "BLOODSWARM_REF_INACTIVITY_MS": "15000"}, timeout=60)
        p = parse_progress(progress)
        check("crash_resume: process forcibly killed mid-transfer", run.get("killed") is True and run.get("exit_code") not in (0, None), {"killed": run.get("killed"), "exit": run.get("exit_code")})
        check("crash_resume: verified pieces existed before kill", p is not None and int(p.get("pieces_verified", "0") or 0) >= 3, p)
        check("crash_resume: partial staging survives crash", len(partial_dirs(dest)) >= 1 and len(final_files(dest)) == 0, dirs(dest))
        run2 = run_harness("complete", manifest_big, dest, big_tracker.url, evidence_dir / "result_crash_resume.json", expect_resume=True, extra_env={**base_env, "BLOODSWARM_REF_INACTIVITY_MS": "15000"}, timeout=120)
        rep2 = run2["report"] or {}
        files2 = tree_files(dest)
        check("crash_resume: restart rechecked existing pieces and resumed", rep2.get("ok") is True and rep2.get("resumed_pieces", 0) > 0 and rep2.get("resumed_bytes", 0) > 0, rep2.get("error", rep2))
        check("crash_resume: resumed file matches", files2.get("big.bin") == expected_big["big.bin"], len(files2.get("big.bin", b"")))
        check("crash_resume: no staging leftovers", len(partial_dirs(dest)) == 0, dirs(dest))
        results["crash_resume"] = {"run": run, "resume_run": run2}

        # 17. Network interruption (packet drop) longer than inactivity timeout: recoverable
        # stalled transfer keeps verified pieces and resumes when the network returns.
        dest = evidence_dir / "dest_stall"
        progress = evidence_dir / "progress_stall.txt"
        t, holder = start_harness_async("attempt", manifest_big, dest, big_tracker.url, evidence_dir / "result_stall.json", progress_path=str(progress), extra_env={**base_env, "BLOODSWARM_REF_INACTIVITY_MS": "2500"}, timeout=60)
        p = wait_progress(progress, lambda kv: kv.get("running") == "1" and int(kv.get("pieces_verified", "0") or 0) >= 1, timeout=15)
        check("stall_timeout: transfer running with verified pieces before outage", p is not None and p.get("running") == "1" and int(p.get("pieces_verified", "0") or 0) >= 1, p)
        net.pause_forwarding()
        t.join(timeout=30)
        net.resume_forwarding()
        rep = (holder.get("run") or {}).get("report") or {}
        check("stall_timeout: stalled transfer detected and paused", rep.get("state") == 4 and rep.get("stalled") is True and rep.get("ok") is False and "stalled" in (rep.get("error") or "").lower(), rep.get("error", rep))
        check("stall_timeout: verified pieces preserved on timeout", rep.get("pieces_verified", 0) >= 1 and rep.get("resumable") is True and len(partial_dirs(dest)) >= 1, {"pieces": rep.get("pieces_verified"), "dirs": dirs(dest)})
        check("stall_timeout: zero payload and no final files", rep.get("payload_sent_bytes", 0) == 0 and len(final_files(dest)) == 0, list(final_files(dest).keys()))
        run2 = run_harness("complete", manifest_big, dest, big_tracker.url, evidence_dir / "result_stall_resume.json", expect_resume=True, extra_env={**base_env, "BLOODSWARM_REF_INACTIVITY_MS": "15000"}, timeout=120)
        rep2 = run2["report"] or {}
        check("stall_timeout: resumes and completes after network returns", rep2.get("ok") is True and rep2.get("resumed_pieces", 0) > 0 and tree_files(dest).get("big.bin") == expected_big["big.bin"], rep2.get("error", rep2))
        results["stall_timeout"] = {"resume_run": run2}

        # 18. Suite-wide alternative-route and IPv6 monitors.
        alt_final = net.alt_snapshot()
        check("alternative_route: zero packets reached the alternative path across the suite", alt_final["client_packets"] == 0 and alt_final["server_packets"] == 0, alt_final)
        check("ipv6: zero IPv6 packets on the isolated tunnel across the suite", net.ipv6_packets == 0, net.ipv6_packets)
    finally:
        if seeder:
            seeder.stop()
        for extra_seeder in (big_seeder, v2_seeder, hybrid_seeder):
            try:
                extra_seeder.stop()
            except Exception:
                pass
        try:
            proxy_total_c2s = sum(p.stats.snapshot()["total_c2s_bytes"] for p in (proxy, big_proxy, meta_proxy, v2_proxy, hybrid_proxy))
        except Exception:
            proxy_total_c2s = 0
        for p in (proxy, big_proxy, meta_proxy, v2_proxy, hybrid_proxy):
            try:
                p.stop()
            except Exception:
                pass
        for t in (tracker, big_tracker, meta_tracker, v2_tracker, hybrid_tracker, https_tracker, dns):
            try:
                t.stop()
            except Exception:
                pass
        try:
            net.stop()
        except Exception:
            pass
        time.sleep(0.5)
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
    flows = pcap_summary.get("flows", {})
    udp_unexpected = [k for k in flows if k.startswith(f"udp {BS_IP}:") and not k.endswith(":53")]
    check("pcap: no UDP/DNS packets from BloodSwarm outside the bound DNS port", len(udp_unexpected) == 0, {"unexpected": udp_unexpected, "flows": {k: v for k, v in flows.items() if k.startswith("udp ")}})
    check("pcap: zero IPv6 packets captured", pcap_summary.get("ipv6_packets", 0) == 0, pcap_summary.get("ipv6_packets"))
    pcap_c2s_payload = sum(v.get("payload_bytes", 0) for k, v in flows.items() if k.startswith(f"{BS_IP}:") and f"->{PROXY_IP}:" in k)
    if "proxy_total_c2s" not in locals():
        proxy_total_c2s = sum(p.stats.snapshot()["total_c2s_bytes"] for p in (proxy, big_proxy, meta_proxy, v2_proxy, hybrid_proxy))
    check("pcap: client-to-proxy payload bytes match proxy count", pcap_c2s_payload == proxy_total_c2s, f"pcap={pcap_c2s_payload} proxy={proxy_total_c2s}")
    seeder_total_upload = seeder.snapshot()["total_payload_upload"] if seeder else 0
    results["summary"] = {
        "libtorrent_version": lt.__version__,
        "network_model": "client netns with genuine TUN tun0 + alt0, user-space forwarder to server-side TUN srv0/alt_srv0 in parent ns; isolated user+net namespace; no host network change",
        "checks_total": len(checks),
        "checks_passed": sum(1 for c in checks if c["pass"]),
        "checks_failed": [c for c in checks if not c["pass"]],
        "proxy_totals": {"baseline": proxy.stats.snapshot(), "throttled": big_proxy.stats.snapshot()},
        "seeder_final": seeder.snapshot() if seeder else None,
        "seeder_big_final": big_seeder.snapshot() if big_seeder else None,
        "seeder_v2_final": v2_seeder.snapshot() if v2_seeder else None,
        "seeder_hybrid_final": hybrid_seeder.snapshot() if hybrid_seeder else None,
        "https_tracker_announces": tracker_since(https_tracker, 0),
        "dns_queries": dns.snapshot()["queries"],
        "alt_monitor": net.alt_snapshot(),
        "ipv6_packets": net.ipv6_packets,
        "traffic_note": "Client upload-side payload bytes (MSG_PIECE/MSG_EXTENDED) = 0. Client REQUEST/CANCEL payloads are protocol-control fields, not file content.",
        "tunnel_note": "Isolated test TUN tunnel verification only; not a commercial VPN test. No anonymity or untraceability is claimed.",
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
