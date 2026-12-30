"""Isolated tunnel test network for the independent verification suite.

Topology (all inside an unprivileged user+network namespace started by
run_verified_download.sh; no host network is touched):

  parent namespace (verify.py, libtorrent seeder, proxy, trackers, DNS server)
    dummy0: 10.99.0.2 (seeder), 10.99.0.3 (tracker), 10.99.0.4 (proxy),
            10.99.0.5 (DNS), 10.98.0.5 (leak monitor address)
    srv0  (TUN): route 10.99.0.1/32 dev srv0        (client side of tunnel)
    alt_srv0 (TUN): route 10.98.0.2/32 dev alt_srv0 (alternative route monitor)

  client namespace (forked child process, os.unshare(CLONE_NEWNET)):
    tun0  (genuine TUN): 10.99.0.1/32, default route dev tun0   -- selected tunnel
    alt0  (genuine TUN): 10.98.0.2/32, no route by default      -- alternative path
    dummy0 (type dummy): 172.16.0.1/24                         -- non-tunnel interface
    bridge0, veth0/veth1, wg0                                  -- classification fixtures
    lo

Raw IPv4 packets are pumped between client tun0/alt0 and the server-side TUN
devices through a socketpair, so the real Linux TCP/IP stacks run on both sides
and the BloodSwarm engine binds a real TUN device with SO_BINDTODEVICE and a
full default route. The alternative path is independently monitored: any packet
that reaches alt_srv0 increments alt_packets_client and fails the suite.
"""
import fcntl
import json
import os
import select
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

TUNSETIFF = 0x400454CA
IFF_TUN = 0x0001
IFF_NO_PI = 0x1000
CLONE_NEWNET = 0x40000000
BS_IP = "10.99.0.1"
CLIENT_ALT_IP = "10.98.0.2"
DNS_IP = "10.99.0.5"


def create_tun(name: str) -> int:
    fd = os.open("/dev/net/tun", os.O_RDWR)
    ifr = bytearray(struct.pack("16sH", name.encode()[:15], IFF_TUN | IFF_NO_PI) + b"\0" * 22)
    try:
        fcntl.ioctl(fd, TUNSETIFF, ifr, True)
    except Exception:
        os.close(fd)
        raise
    return fd


def run_ip(args, check=True):
    p = subprocess.run(["ip"] + list(args), capture_output=True, text=True)
    if check and p.returncode != 0:
        raise RuntimeError(f"ip {' '.join(args)} failed: {p.stderr.strip()}")
    return p


def disable_ipv6_netns():
    for key in ("default", "all"):
        try:
            with open(f"/proc/sys/net/ipv6/conf/{key}/disable_ipv6", "w") as f:
                f.write("1\n")
        except OSError:
            pass


def unshare_net():
    libc = None
    try:
        import ctypes
        libc = ctypes.CDLL("libc.so.6", use_errno=True)
    except Exception:
        libc = None
    if libc is not None:
        if libc.unshare(CLONE_NEWNET) != 0:
            err = ctypes.get_errno()
            raise OSError(err, os.strerror(err))
        return
    os.unshare(os.CLONE_NEWNET)


def send_frame(sock: socket.socket, tag: int, payload: bytes, lock=None):
    frame = struct.pack("!BI", tag, len(payload)) + payload
    if lock is not None:
        with lock:
            sock.sendall(frame)
    else:
        sock.sendall(frame)


def recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise EOFError("socket closed")
        buf.extend(chunk)
    return bytes(buf)


# ---------- client namespace process ----------

def client_ns_main(ctl_fd: int, data_fd: int):
    """Runs in the forked child after unshare(CLONE_NEWNET)."""
    unshare_net()
    disable_ipv6_netns()
    run_ip(["link", "set", "lo", "up"])
    state = {"tun_fd": create_tun("tun0"), "alt_fd": create_tun("alt0"), "lock": threading.Lock()}
    if os.environ.get("BS_TEST_DEBUG"):
        print("[client-ns] tun fds created", flush=True)
    run_ip(["addr", "add", BS_IP + "/32", "dev", "tun0"])
    run_ip(["link", "set", "tun0", "up"])
    run_ip(["route", "add", "default", "dev", "tun0"])
    run_ip(["addr", "add", CLIENT_ALT_IP + "/32", "dev", "alt0"])
    run_ip(["link", "set", "alt0", "up"])
    # Non-tunnel and virtual interfaces used by the policy rejection matrix.
    run_ip(["link", "add", "dummy0", "type", "dummy"])
    run_ip(["addr", "add", "172.16.0.1/24", "dev", "dummy0"])
    run_ip(["link", "set", "dummy0", "up"])
    run_ip(["link", "add", "bridge0", "type", "bridge"], check=False)
    run_ip(["link", "set", "bridge0", "up"], check=False)
    run_ip(["link", "add", "veth0", "type", "veth", "peer", "name", "veth1"], check=False)
    run_ip(["link", "set", "veth0", "up"], check=False)
    run_ip(["link", "set", "veth1", "up"], check=False)
    run_ip(["link", "add", "wg0", "type", "wireguard"], check=False)
    run_ip(["addr", "add", "10.97.0.1/32", "dev", "wg0"], check=False)

    stop = threading.Event()
    data_sock = socket.socket(fileno=data_fd)
    send_lock = threading.Lock()

    def tun_to_parent():
        while not stop.is_set():
            with state["lock"]:
                fds = [state["tun_fd"], state["alt_fd"]]
                tf, af = state["tun_fd"], state["alt_fd"]
            try:
                r, _, _ = select.select(fds, [], [], 0.05)
            except (OSError, ValueError):
                time.sleep(0.02)
                continue
            for fd in r:
                try:
                    pkt = os.read(fd, 65536)
                except (BlockingIOError, OSError):
                    continue
                if not pkt:
                    continue
                tag = 1 if fd == tf else 3
                try:
                    send_frame(data_sock, tag, pkt, send_lock)
                except OSError:
                    return

    def parent_to_tun():
        while not stop.is_set():
            try:
                tag_b = recv_exact(data_sock, 1)
                ln = struct.unpack("!I", recv_exact(data_sock, 4))[0]
                payload = recv_exact(data_sock, ln)
            except (EOFError, OSError, ValueError):
                return
            tag = tag_b[0]
            with state["lock"]:
                fd = state["tun_fd"] if tag == 2 else (state["alt_fd"] if tag == 4 else -1)
            if fd >= 0:
                try:
                    os.write(fd, payload)
                except OSError:
                    pass

    t1 = threading.Thread(target=tun_to_parent, daemon=True)
    t2 = threading.Thread(target=parent_to_tun, daemon=True)
    t1.start()
    t2.start()

    ctl_sock = socket.socket(fileno=ctl_fd)
    ctl_file = ctl_sock.makefile("rb")
    write_lock = threading.Lock()

    def reply(req_id, obj):
        payload = dict(obj)
        payload["id"] = req_id
        line = (json.dumps(payload) + "\n").encode()
        with write_lock:
            try:
                ctl_sock.sendall(line)
                if os.environ.get("BS_TEST_DEBUG"):
                    print(f"[client-ns] replied id={req_id} len={len(line)}", flush=True)
            except OSError as exc:
                if os.environ.get("BS_TEST_DEBUG"):
                    print(f"[client-ns] reply failed: {exc}", flush=True)

    def do_run(req):
        args = req.get("args", {})
        cmd = args.get("cmd")
        env = args.get("env", {})
        cwd = args.get("cwd", "/")
        timeout = float(args.get("timeout", 240))
        kill_after_ms = float(args.get("kill_after_ms", 0) or 0)
        kill_after_pieces = int(args.get("kill_after_pieces", 0) or 0)
        progress_file = args.get("progress_file", "")
        start = time.time()
        killed = False
        try:
            proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
        except Exception as exc:
            return {"exit_code": -1, "stdout": "", "stderr": f"spawn failed: {exc}", "killed": False, "elapsed_ms": 0}

        def kill_tree():
            # Kill every process in this private client network namespace except
            # this helper. The Blood CLI can spawn the test binary in a different
            # group/session, so a process-group kill alone can leave it orphaned.
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            try:
                proc.kill()
            except OSError:
                pass
            try:
                my_net = os.readlink("/proc/self/ns/net")
                me = os.getpid()
                for name in os.listdir("/proc"):
                    if not name.isdigit():
                        continue
                    p = int(name)
                    if p == me:
                        continue
                    try:
                        if os.readlink(f"/proc/{p}/ns/net") == my_net:
                            os.kill(p, signal.SIGKILL)
                    except OSError:
                        pass
            except OSError:
                pass

        while proc.poll() is None:
            elapsed = time.time() - start
            if timeout and elapsed > timeout:
                kill_tree()
                killed = True
                break
            if kill_after_ms and elapsed * 1000.0 >= kill_after_ms:
                kill_tree()
                killed = True
                break
            if kill_after_pieces and progress_file:
                try:
                    txt = Path(progress_file).read_text()
                    kv = {}
                    for ln in txt.splitlines():
                        if "=" in ln:
                            k, v = ln.split("=", 1)
                            kv[k] = v
                    if int(kv.get("pieces_verified", "0") or 0) >= kill_after_pieces and kv.get("running") == "1":
                        kill_tree()
                        killed = True
                        break
                except Exception:
                    pass
            time.sleep(0.02)
        try:
            out, err = proc.communicate(timeout=10)
        except Exception:
            kill_tree()
            out, err = proc.communicate(timeout=5)
        return {
            "exit_code": proc.returncode,
            "stdout": (out or "")[-4000:],
            "stderr": (err or "")[-4000:],
            "killed": killed,
            "elapsed_ms": int((time.time() - start) * 1000),
        }

    def do_ip(req):
        args = req.get("args", {}).get("args", [])
        p = run_ip(args, check=False)
        return {"rc": p.returncode, "out": p.stdout, "err": p.stderr}

    def do_replace_tun(req):
        p = run_ip(["link", "del", "tun0"], check=False)
        with state["lock"]:
            try:
                os.close(state["tun_fd"])
            except OSError:
                pass
            state["tun_fd"] = create_tun("tun0")
        run_ip(["addr", "add", BS_IP + "/32", "dev", "tun0"])
        run_ip(["link", "set", "tun0", "up"])
        run_ip(["route", "replace", "default", "dev", "tun0"], check=False)
        return {"ok": True, "del_rc": p.returncode}

    def do_delete_tun(req):
        p = run_ip(["link", "del", "tun0"], check=False)
        with state["lock"]:
            try:
                os.close(state["tun_fd"])
            except OSError:
                pass
            state["tun_fd"] = -1
        return {"ok": True, "del_rc": p.returncode}

    def do_state(req):
        out = {
            "link": run_ip(["-o", "link", "show"], check=False).stdout,
            "addr": run_ip(["-o", "addr", "show"], check=False).stdout,
            "route": run_ip(["route", "show"], check=False).stdout,
        }
        return out

    def handle(req):
        req_id = req.get("id")
        cmd = req.get("cmd")
        try:
            if cmd == "run":
                res = do_run(req)
            elif cmd == "ip":
                res = do_ip(req)
            elif cmd == "replace_tun":
                res = do_replace_tun(req)
            elif cmd == "delete_tun":
                res = do_delete_tun(req)
            elif cmd == "state":
                res = do_state(req)
            elif cmd == "shutdown":
                reply(req_id, {"ok": True})
                stop.set()
                return
            else:
                res = {"error": f"unknown command {cmd}"}
            reply(req_id, {"ok": True, "result": res})
        except Exception as exc:
            reply(req_id, {"ok": False, "error": repr(exc)})

    if os.environ.get("BS_TEST_DEBUG"):
        print("[client-ns] entering control loop", flush=True)
    while not stop.is_set():
        try:
            line = ctl_file.readline()
        except (OSError, ValueError):
            break
        if not line:
            break
        try:
            req = json.loads(line.decode())
        except Exception:
            continue
        threading.Thread(target=handle, args=(req,), daemon=True).start()
    stop.set()
    try:
        ctl_sock.close()
    except OSError:
        pass
    try:
        data_sock.close()
    except OSError:
        pass
    os._exit(0)


# ---------- parent-side network ----------

class TestNetwork:
    def __init__(self):
        self.alt_packets_client = 0
        self.alt_packets_server = 0
        self.alt_events = []
        self.client_pid = None
        self.running = True
        self.fwd_paused = threading.Event()  # set = drop all packets
        self.data_lock = threading.Lock()
        self.ctl_lock = threading.Lock()
        self._ctl_send_mutex = threading.Lock()
        self.pending = {}
        self.pending_cond = threading.Condition()
        self.req_next = 1
        self.tun_traffic_packets = 0
        self.tun_traffic_bytes = 0
        self.ipv6_packets = 0

        # Parent namespace server interfaces. IPv6 is disabled on the isolated
        # interfaces so kernel link-local noise cannot mask a leak check.
        disable_ipv6_netns()
        run_ip(["link", "set", "lo", "up"])
        run_ip(["link", "add", "dummy0", "type", "dummy"], check=False)
        run_ip(["link", "set", "dummy0", "up"])
        for addr in ("10.99.0.2/32", "10.99.0.3/32", "10.99.0.4/32", "10.99.0.5/32", "10.98.0.5/32"):
            run_ip(["addr", "replace", addr, "dev", "dummy0"])
        self.srv_fd = create_tun("srv0")
        run_ip(["link", "set", "srv0", "up"])
        run_ip(["route", "replace", BS_IP + "/32", "dev", "srv0"])
        self.alt_fd = create_tun("alt_srv0")
        run_ip(["link", "set", "alt_srv0", "up"])
        run_ip(["route", "replace", CLIENT_ALT_IP + "/32", "dev", "alt_srv0"])

        self.ctl_parent, ctl_child = socket.socketpair()
        self.data_parent, data_child = socket.socketpair()
        pid = os.fork()
        if pid == 0:
            # Child: close parent ends and enter the client network namespace.
            try:
                self.ctl_parent.close()
                self.data_parent.close()
                self.srv_fd = -1
                self.alt_fd = -1
                client_ns_main(ctl_child.fileno(), data_child.fileno())
            except BaseException:
                import traceback
                traceback.print_exc()
                sys.stderr.flush()
            finally:
                os._exit(1)
        self.client_pid = pid
        ctl_child.close()
        data_child.close()
        self.ctl_file = self.ctl_parent.makefile("rb")
        self.threads = []
        t = threading.Thread(target=self._forward_loop, daemon=True)
        t.start()
        self.threads.append(t)
        t = threading.Thread(target=self._ctl_reader, daemon=True)
        t.start()
        self.threads.append(t)
        # Wait for the client namespace to answer a state request.
        self.call("state", rpc_timeout=10)

    def _forward_loop(self):
        data = self.data_parent
        buf = bytearray()
        while self.running:
            try:
                r, _, _ = select.select([self.srv_fd, self.alt_fd, data], [], [], 0.05)
            except (OSError, ValueError):
                if not self.running:
                    break
                time.sleep(0.02)
                continue
            if self.srv_fd in r:
                try:
                    pkt = os.read(self.srv_fd, 65536)
                except (BlockingIOError, OSError):
                    pkt = b""
                if pkt:
                    try:
                        send_frame(data, 2, pkt, self.data_lock)
                    except OSError:
                        pass
            if self.alt_fd in r:
                try:
                    pkt = os.read(self.alt_fd, 65536)
                except (BlockingIOError, OSError):
                    pkt = b""
                if pkt:
                    self.alt_packets_server += 1
                    try:
                        send_frame(data, 4, pkt, self.data_lock)
                    except OSError:
                        pass
            if data in r:
                try:
                    chunk = data.recv(65536)
                except OSError:
                    chunk = b""
                if not chunk:
                    break
                buf.extend(chunk)
                while len(buf) >= 5:
                    tag, ln = struct.unpack("!BI", bytes(buf[:5]))
                    if len(buf) < 5 + ln:
                        break
                    payload = bytes(buf[5:5 + ln])
                    del buf[:5 + ln]
                    if tag in (1, 3):
                        if len(payload) >= 1 and (payload[0] >> 4) == 6:
                            self.ipv6_packets += 1
                        pkt_dst = socket.inet_ntoa(payload[16:20]) if len(payload) >= 20 else "?"
                        if self.fwd_paused.is_set():
                            continue
                        if tag == 1:
                            self.tun_traffic_packets += 1
                            self.tun_traffic_bytes += len(payload)
                            try:
                                os.write(self.srv_fd, payload)
                            except OSError:
                                pass
                        else:
                            self.alt_packets_client += 1
                            if len(self.alt_events) < 50:
                                src = socket.inet_ntoa(payload[12:16]) if len(payload) >= 20 else "?"
                                ihl = (payload[0] & 0x0f) * 4 if len(payload) >= 20 else 20
                                proto = payload[9] if len(payload) >= 20 else -1
                                sp = dp = -1
                                flags = 0
                                if proto == 6 and len(payload) >= ihl + 14:
                                    sp, dp = struct.unpack("!HH", payload[ihl:ihl + 4])
                                    flags = payload[ihl + 13]
                                self.alt_events.append({"src": src, "dst": pkt_dst, "bytes": len(payload), "proto": proto, "sport": sp, "dport": dp, "flags": flags})
                            try:
                                os.write(self.alt_fd, payload)
                            except OSError:
                                pass

    def _ctl_reader(self):
        while True:
            try:
                line = self.ctl_file.readline()
            except (OSError, ValueError):
                break
            if not line:
                break
            if os.environ.get("BS_TEST_DEBUG"):
                print(f"[ctl-reader] got line {line[:120]!r}", flush=True)
            try:
                msg = json.loads(line.decode())
            except Exception as exc:
                if os.environ.get("BS_TEST_DEBUG"):
                    print(f"[ctl-reader] json error: {exc!r} tail={line[-60:]!r}", flush=True)
                continue
            req_id = msg.get("id")
            with self.pending_cond:
                self.pending[req_id] = msg
                if os.environ.get("BS_TEST_DEBUG"):
                    print(f"[ctl-reader] stored id={req_id} pending={list(self.pending.keys())}", flush=True)
                self.pending_cond.notify_all()

    def call(self, op, rpc_timeout=30, **args):
        with self.ctl_lock:
            req_id = self.req_next
            self.req_next += 1
        msg = {"id": req_id, "cmd": op, "args": args}
        with self._ctl_send_mutex:
            if os.environ.get("BS_TEST_DEBUG"):
                print(f"[ctl-send] {msg}", flush=True)
            self.ctl_parent.sendall((json.dumps(msg) + "\n").encode())
        deadline = time.time() + rpc_timeout
        with self.pending_cond:
            while req_id not in self.pending:
                remaining = deadline - time.time()
                if os.environ.get("BS_TEST_DEBUG"):
                    print(f"[ctl-call] waiting id={req_id} remaining={remaining:.2f} pending={list(self.pending.keys())}", flush=True)
                if remaining <= 0:
                    raise TimeoutError(f"client namespace command {op} timed out")
                self.pending_cond.wait(min(remaining, 0.5))
            resp = self.pending.pop(req_id)
        if not resp.get("ok"):
            raise RuntimeError(f"client namespace command {op} failed: {resp.get('error')}")
        return resp.get("result")

    def run_blood(self, cmd, env, cwd, timeout=240, kill_after_ms=0, progress_file="", kill_after_pieces=0):
        return self.call(
            "run",
            rpc_timeout=timeout + 30,
            cmd=cmd,
            env=env,
            cwd=cwd,
            timeout=timeout,
            kill_after_ms=kill_after_ms,
            progress_file=progress_file,
            kill_after_pieces=kill_after_pieces,
        )

    def ip(self, *args, check=True):
        res = self.call("ip", args=list(args))
        if check and res.get("rc") != 0:
            raise RuntimeError(f"client ip {' '.join(args)} failed: {res.get('err')}")
        return res

    def replace_tun(self):
        return self.call("replace_tun", rpc_timeout=15)

    def delete_tun(self):
        return self.call("delete_tun", rpc_timeout=15)

    def state(self):
        return self.call("state", rpc_timeout=10)

    def alt_snapshot(self):
        return {"client_packets": self.alt_packets_client, "server_packets": self.alt_packets_server,
                "events": list(self.alt_events), "ipv6_packets": self.ipv6_packets}

    def pause_forwarding(self):
        self.fwd_paused.set()

    def resume_forwarding(self):
        self.fwd_paused.clear()

    def stop(self):
        self.running = False
        try:
            self.call("shutdown", rpc_timeout=5)
        except Exception:
            pass
        try:
            self.ctl_parent.close()
        except OSError:
            pass
        try:
            self.data_parent.close()
        except OSError:
            pass
        if self.client_pid:
            for _ in range(50):
                try:
                    pid, _ = os.waitpid(self.client_pid, os.WNOHANG)
                    if pid:
                        break
                except ChildProcessError:
                    break
                time.sleep(0.05)
            else:
                try:
                    os.kill(self.client_pid, 9)
                    os.waitpid(self.client_pid, 0)
                except OSError:
                    pass
        for fd in (self.srv_fd, self.alt_fd):
            if fd >= 0:
                try:
                    os.close(fd)
                except OSError:
                    pass
        for t in self.threads:
            t.join(timeout=1)


# ---------- bound-route DNS test server ----------

class DnsServer:
    def __init__(self, bind_ip=DNS_IP, records=None, port=53):
        self.records = records or {}
        self.queries = []
        self.lock = threading.Lock()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind((bind_ip, port))
        self.running = True
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    @staticmethod
    def _parse_qname(data, off):
        labels = []
        while off < len(data) and data[off] != 0:
            n = data[off]
            off += 1
            labels.append(data[off:off + n].decode(errors="replace"))
            off += n
        return ".".join(labels), off + 1

    def _loop(self):
        self.sock.settimeout(0.2)
        while self.running:
            try:
                data, addr = self.sock.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                break
            if len(data) < 12:
                continue
            qname, after = self._parse_qname(data, 12)
            if after + 4 > len(data):
                continue
            qtype, qclass = struct.unpack("!HH", data[after:after + 4])
            with self.lock:
                self.queries.append({"name": qname, "qtype": qtype, "src": addr[0], "port": addr[1], "bytes": len(data)})
            question = data[12:after + 4]
            answers = b""
            ancount = 0
            if qtype == 1:
                ip = self.records.get(("A", qname))
                if ip:
                    answers += struct.pack("!HHHIH", 0xC00C, 1, 1, 60, 4) + socket.inet_aton(ip)
                    ancount = 1
            elif qtype == 28:
                ip6 = self.records.get(("AAAA", qname))
                if ip6:
                    answers += struct.pack("!HHHIH", 0xC00C, 28, 1, 60, 16) + socket.inet_pton(socket.AF_INET6, ip6)
                    ancount = 1
            flags = 0x8180  # standard response, recursion available, no error
            hdr = data[:2] + struct.pack("!HHHHH", flags, 1, ancount, 0, 0)
            try:
                self.sock.sendto(hdr + question + answers, addr)
            except OSError:
                pass

    def snapshot(self):
        with self.lock:
            return {"queries": list(self.queries)}

    def stop(self):
        self.running = False
        try:
            self.sock.close()
        except OSError:
            pass
        self.thread.join(timeout=2)
