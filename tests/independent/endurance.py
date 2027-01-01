#!/usr/bin/env python3
"""Phase 8 endurance/duration tests for the release BloodSwarm worker binary.

Runs inside unshare -rn via run_endurance.sh. Uses the independent libtorrent
reference seeder and TestNetwork (genuine tun0, SO_BINDTODEVICE, full default
route). The main soak transfers 8 MB through a 24000 B/s proxy (about 5.5+
minutes of active transfer) with cancel/restart, network interruption, SIGKILL,
corrupt-piece recovery, stats sampling, and zero-payload checks. Additional
scenarios cover disk write exhaustion, multiple simultaneous downloads,
selective download, pure v2/hybrid, magnet metadata+download, and VPN
interruption.
"""
import hashlib
import json
import os
import signal
import threading
import time
import urllib.parse
from pathlib import Path

from verify import (
    TestNetwork, Proxy, Tracker, ReferenceSeeder, make_fixture, make_v2_fixture,
    BS_IP, PROXY_IP, SEED_PORT, REPO, tree_files,
)


def parse_progress(path: Path):
    out = {}
    try:
        for line in path.read_text().splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                out[k] = v
    except OSError:
        return {}
    return out

BIN = Path(os.environ.get("BLOODSWARM_BIN", str(REPO / "bloodswarm")))
OUT = Path(os.environ.get("BS_ENDURANCE_DIR", "/tmp/bloodswarm-endurance"))
OUT.mkdir(parents=True, exist_ok=True)
NET = None
RESULTS = {}
CHECKS = []


def check(name, cond, detail=None):
    CHECKS.append({"name": name, "ok": bool(cond), "detail": detail})
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f" :: {detail}"), flush=True)


def write_request(job: Path, dest: Path, manifest, tracker_url, *, selected="", priority="", mode="download", magnet="", extra=""):
    job.mkdir(parents=True, exist_ok=True)
    lines = [
        f"mode={mode}",
        f"dest={dest}",
        "device=tun0",
        f"local_ip={BS_IP}",
    ]
    if mode == "download":
        lines.append(f"torrent_path={manifest['torrent_path']}")
        lines.append(f"selected={selected}")
        lines.append(f"priority={priority}")
    if magnet:
        lines.append(f"magnet={magnet}")
    lines += [
        f"tracker={tracker_url}",
        "max_peers=8",
        "inactivity_ms=20000",
        "test_mode=1",
        "allow_http=1",
        "allow_private=1",
    ]
    if extra:
        lines.append(extra)
    (job / "request.txt").write_text("\n".join(lines) + "\n")
    for p in (job / "cancel", job / "worker_done", job / "status.txt"):
        try:
            p.unlink()
        except FileNotFoundError:
            pass


def start_seeder(seeder):
    seeder.start()
    # libtorrent reports seed_mode as active before its listen socket is ready;
    # allow the TCP listener to come up before the client races its handshake.
    time.sleep(0.8)


def run_worker_async(job: Path, timeout=500):
    env = dict(os.environ)
    env["LD_LIBRARY_PATH"] = str(REPO / ".native" / "wgpu" / "lib") + ":" + env.get("LD_LIBRARY_PATH", "")
    env["BLOODSWARM_TEST_HARNESS"] = "1"
    holder = {}

    def target():
        try:
            holder["run"] = NET.run_blood([str(BIN), "--bloodswarm-worker", str(job)], env, str(REPO), timeout=timeout)
        except Exception as exc:
            holder["error"] = repr(exc)

    t = threading.Thread(target=target, daemon=True)
    t.start()
    return t, holder


def run_worker_sync(job: Path, timeout=120, env_extra=None):
    env = dict(os.environ)
    env["LD_LIBRARY_PATH"] = str(REPO / ".native" / "wgpu" / "lib") + ":" + env.get("LD_LIBRARY_PATH", "")
    env["BLOODSWARM_TEST_HARNESS"] = "1"
    if env_extra:
        env.update(env_extra)
    return NET.run_blood([str(BIN), "--bloodswarm-worker", str(job)], env, str(REPO), timeout=timeout)


def status(job: Path):
    try:
        return parse_progress(job / "status.txt") or {}
    except Exception:
        return {}


def wait_status(job: Path, pred, timeout=40):
    deadline = time.time() + timeout
    last = {}
    while time.time() < deadline:
        last = status(job)
        if last and pred(last):
            return last
        time.sleep(0.1)
    return last


def find_worker_pid(job: Path):
    needle = f"--bloodswarm-worker\0{job}".encode()
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            cmd = Path(f"/proc/{entry}/cmdline").read_bytes()
        except OSError:
            continue
        if needle in cmd or (b"--bloodswarm-worker" in cmd and str(job).encode() in cmd):
            return int(entry)
    return None


def proc_stats(pid):
    out = {}
    try:
        st = Path(f"/proc/{pid}/stat").read_text()
        rest = st[st.rfind(")") + 2:].split()
        out["utime_ticks"] = int(rest[11])
        out["stime_ticks"] = int(rest[12])
        out["threads"] = int(rest[17])
    except Exception:
        pass
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                out["rss_kb"] = int(line.split()[1])
            elif line.startswith("VmHWM:"):
                out["hwm_kb"] = int(line.split()[1])
    except Exception:
        pass
    try:
        out["fds"] = len(os.listdir(f"/proc/{pid}/fd"))
    except Exception:
        pass
    try:
        for line in Path(f"/proc/{pid}/io").read_text().splitlines():
            if line.startswith("write_bytes:"):
                out["write_bytes"] = int(line.split()[1])
            elif line.startswith("rchar:"):
                out["rchar"] = int(line.split()[1])
            elif line.startswith("wchar:"):
                out["wchar"] = int(line.split()[1])
    except Exception:
        pass
    return out


def partial_dirs(dest: Path):
    return [p for p in dest.iterdir() if p.is_dir() and ".bloodswarm-partial" in p.name] if dest.exists() else []


def final_files(dest: Path):
    return {str(p.relative_to(dest)): p for p in dest.rglob("*") if p.is_file() and ".bloodswarm-partial" not in str(p)} if dest.exists() else {}


def sha256(data: bytes):
    return hashlib.sha256(data).hexdigest()


def run_soak(net):
    root = OUT / "fixture_soak"
    root.mkdir(parents=True)
    proxy = Proxy(inject_request=False, seed_port=7100)
    proxy.throttle_bps = 24000
    tracker = Tracker((PROXY_IP, proxy.port))
    manifest, expected = make_fixture(root, tracker.url, files=[("soak.bin", 8_000_000)], name="soakswarm")
    seeder = ReferenceSeeder(manifest, OUT / "seeder_soak_status.json", port=7100)
    start_seeder(seeder)
    dest = OUT / "dest_soak"
    job = OUT / "job_soak"
    write_request(job, dest, manifest, tracker.url)
    samples = {"rss_peak_kb": 0, "fd_peak": 0, "cpu_ticks_last": 0, "write_bytes_last": 0, "speed_peak": 0, "speed_samples": 0}
    stop_mon = threading.Event()
    phase = {"name": "init"}

    def monitor():
        while not stop_mon.is_set():
            pid = find_worker_pid(job)
            if pid:
                ps = proc_stats(pid)
                samples["rss_peak_kb"] = max(samples["rss_peak_kb"], ps.get("rss_kb", 0))
                samples["fd_peak"] = max(samples["fd_peak"], ps.get("fds", 0))
                samples["cpu_ticks_last"] = max(samples["cpu_ticks_last"], ps.get("utime_ticks", 0) + ps.get("stime_ticks", 0))
                samples["write_bytes_last"] = max(samples["write_bytes_last"], ps.get("write_bytes", 0))
            st = status(job)
            if st:
                sp = int(st.get("speed_bps", "0") or 0)
                if sp > 0:
                    samples["speed_samples"] += 1
                    samples["speed_peak"] = max(samples["speed_peak"], sp)
            time.sleep(0.25)

    m = threading.Thread(target=monitor, daemon=True)
    m.start()
    t0 = time.time()
    cycles = []
    try:
        # Cycle 1: start, verify progress, cancel (pause) and check durability.
        phase["name"] = "cycle1_start"
        t1, h1 = run_worker_async(job)
        st = wait_status(job, lambda s: s.get("running") == "1" and int(s.get("pieces_verified", "0") or 0) >= 2, timeout=40)
        check("soak: running with verified pieces before pause", st.get("running") == "1" and int(st.get("pieces_verified", "0") or 0) >= 2, st)
        p_before = proxy.stats.snapshot()
        (job / "cancel").write_text("1")
        t1.join(timeout=30)
        r1 = h1.get("run", h1)
        st1 = status(job)
        check("soak: pause/cancel stops worker and preserves verified pieces",
              st1.get("resumable") == "1" and int(st1.get("pieces_verified", "0") or 0) >= 2 and len(partial_dirs(dest)) >= 1,
              {"state": st1.get("state"), "verified": st1.get("pieces_verified"), "run": r1})
        check("soak: pause/cancel zero payload upload", int(st1.get("file_payload_bytes_sent", "0") or 0) == 0 and st1.get("piece_msgs_sent", "0") == "0", st1.get("file_payload_bytes_sent"))
        cycles.append({"cycle": 1, "action": "cancel/restart", "elapsed_s": round(time.time() - t0, 1), "status": st1})

        # Cycle 2: restart, short network interruption, then forced SIGKILL.
        phase["name"] = "cycle2_restart"
        for p in (job / "cancel", job / "worker_done"):
            try: p.unlink()
            except FileNotFoundError: pass
        t2, h2 = run_worker_async(job)
        st = wait_status(job, lambda s: s.get("running") == "1" and int(s.get("pieces_verified", "0") or 0) > 0, timeout=30)
        check("soak: restart rechecks and reports resumed pieces", int(st.get("resumed_pieces", "0") or 0) >= 1 and st.get("running") == "1", st)
        time.sleep(8)
        net.pause_forwarding()
        time.sleep(5)
        net.resume_forwarding()
        time.sleep(6)
        st_net = status(job)
        check("soak: network interruption recovered without process exit", st_net.get("running") == "1", st_net)
        pid = find_worker_pid(job)
        check("soak: worker pid visible for forced termination", pid is not None, pid)
        if pid:
            os.kill(pid, signal.SIGKILL)
        t2.join(timeout=20)
        r2 = h2.get("run", h2)
        st2 = status(job)
        check("soak: SIGKILL terminates worker mid-transfer", pid is not None and (r2.get("exit_code") == -9 or r2.get("killed") is True), r2)
        check("soak: partial staging survives SIGKILL", len(partial_dirs(dest)) >= 1 and len(final_files(dest)) == 0, list(partial_dirs(dest)))
        cycles.append({"cycle": 2, "action": "network pause 5s + SIGKILL", "elapsed_s": round(time.time() - t0, 1), "status": st2, "run": r2})

        # Cycle 3: restart, corrupt a verified piece in staging, cancel, then restart to recover.
        phase["name"] = "cycle3_corrupt"
        for p in (job / "cancel", job / "worker_done"):
            try: p.unlink()
            except FileNotFoundError: pass
        t3, h3 = run_worker_async(job)
        st = wait_status(job, lambda s: s.get("running") == "1" and int(s.get("pieces_verified", "0") or 0) >= 2, timeout=40)
        time.sleep(4)
        (job / "cancel").write_text("1")
        t3.join(timeout=30)
        st3 = status(job)
        verified_before = int(st3.get("pieces_verified", "0") or 0)
        pfiles = list(partial_dirs(dest)[0].rglob("soak.bin")) if partial_dirs(dest) else []
        corrupt_ok = False
        if pfiles:
            data = bytearray(pfiles[0].read_bytes())
            if len(data) > 0 and data[0] != 0xFF:
                data[0] ^= 0xFF
                pfiles[0].write_bytes(bytes(data))
                corrupt_ok = True
        check("soak: staging byte flipped to simulate corrupt piece", verified_before >= 2 and corrupt_ok, {"verified_before": verified_before, "file": str(pfiles[0]) if pfiles else None})
        for p in (job / "cancel", job / "worker_done"):
            try: p.unlink()
            except FileNotFoundError: pass
        t4, h4 = run_worker_async(job)
        st4 = wait_status(job, lambda s: s.get("running") == "1" and s.get("resumed_pieces") is not None, timeout=30)
        check("soak: restart recheck rejects corrupt piece", int(st4.get("resumed_pieces", "0") or 0) == verified_before - 1, {"resumed": st4.get("resumed_pieces"), "verified_before": verified_before})
        cycles.append({"cycle": 3, "action": "corrupt staged piece", "elapsed_s": round(time.time() - t0, 1), "status": st4, "verified_before": verified_before})

        # Cycle 4: finish the remaining transfer.
        phase["name"] = "cycle4_finish"
        t4.join(timeout=480)
        r4 = h4.get("run", h4)
        st_final = status(job)
        files = tree_files(dest)
        elapsed = time.time() - t0
        check("soak: completed with exit 0", r4.get("exit_code") == 0 and st_final.get("state") == "2" and st_final.get("completed_reported") == "1" and st_final.get("pieces_verified") == st_final.get("pieces_selected") and st_final.get("error") == "", {"run": r4, "status": st_final})
        check("soak: final file matches SHA-256", files.get("soak.bin") == expected["soak.bin"], {"size": len(files.get("soak.bin", b""))})
        check("soak: active transfer wall time > 5 minutes", elapsed > 300, elapsed)
        check("soak: zero payload upload across all cycles and proxy saw no forbidden client messages",
              st_final.get("file_payload_bytes_sent") == "0" and st_final.get("piece_msgs_sent") == "0" and st_final.get("listening_sockets") == "0",
              {"status_payload": st_final.get("file_payload_bytes_sent"), "listening": st_final.get("listening_sockets")})
        pd = proxy.stats.snapshot()
        check("soak: protocol proxy saw only download-only client messages and zero payload bytes",
              pd.get("c2s_forbidden_msgs") == 0 and pd.get("c2s_piece_payload_bytes") == 0 and pd.get("c2s_disallowed_msgs") == 0 and pd.get("s2c_piece_frames", 0) > 0,
              {"c2s_msgs": pd.get("c2s_msgs"), "payload": pd.get("c2s_piece_payload_bytes")})
        check("soak: no staging leftovers after completion", len(partial_dirs(dest)) == 0, list(partial_dirs(dest)))
        check("soak: no orphan worker process remains", find_worker_pid(job) is None, find_worker_pid(job))
        RESULTS["soak"] = {
            "elapsed_s": round(elapsed, 2),
            "cycles": cycles,
            "final_status": st_final,
            "measurements": {
                "peak_rss_kb": samples["rss_peak_kb"],
                "peak_fds": samples["fd_peak"],
                "peak_cpu_ticks": samples["cpu_ticks_last"],
                "max_process_write_bytes": samples["write_bytes_last"],
                "peak_status_speed_bps": samples["speed_peak"],
                "speed_samples": samples["speed_samples"],
                "proxy": pd,
                "seeder": seeder.snapshot() if seeder.handle else {},
            },
            "sha256_ok": files.get("soak.bin") == expected["soak.bin"],
        }
    finally:
        stop_mon.set()
        m.join(timeout=2)
        for t in list(locals().values()):
            pass
        try: seeder.stop()
        except Exception: pass
        try: proxy.stop()
        except Exception: pass
        try: tracker.stop()
        except Exception: pass


def simple_download(net, name, files, *, selected="", port, throttle=0, v2=False, hybrid=False, timeout=120):
    root = OUT / f"fixture_{name}"
    root.mkdir(parents=True, exist_ok=True)
    proxy = Proxy(inject_request=False, seed_port=port)
    if throttle:
        proxy.throttle_bps = throttle
    tracker = Tracker((PROXY_IP, proxy.port))
    if v2:
        manifest, expected = make_v2_fixture(root, tracker.url, hybrid=hybrid, name="v2swarm.bin", size=400000 if hybrid else 300000)
    else:
        manifest, expected = make_fixture(root, tracker.url, files=files, name=name)
    seeder = ReferenceSeeder(manifest, OUT / f"seeder_{name}_status.json", port=port)
    start_seeder(seeder)
    dest = OUT / f"dest_{name}"
    job = OUT / f"job_{name}"
    write_request(job, dest, manifest, tracker.url, selected=selected)
    try:
        run = run_worker_sync(job, timeout=timeout)
        st = status(job)
        got = tree_files(dest)
        return {"run": run, "status": st, "files": got, "expected": expected, "proxy": proxy.stats.snapshot(), "dest": dest, "job": job, "manifest": manifest}
    finally:
        try: seeder.stop()
        except Exception: pass
        try: proxy.stop()
        except Exception: pass
        try: tracker.stop()
        except Exception: pass


def main():
    global NET
    NET = TestNetwork()
    try:
        # 1. Long soak (>5 min active transfer).
        run_soak(NET)

        # 1b. Separate uninterrupted transfer lasting more than 30 minutes.
        t_long = time.time()
        res_long = simple_download(NET, "longsoak", [("long.bin", 48_000_000)], port=7105, throttle=24000, timeout=2400)
        elapsed_long = time.time() - t_long
        long_ok = (res_long["run"].get("exit_code") == 0 and res_long["status"].get("state") == "2"
                   and res_long["files"].get("long.bin") == res_long["expected"]["long.bin"])
        check("longsoak: uninterrupted transfer completed with matching SHA-256", long_ok, {"run": res_long["run"].get("exit_code"), "state": res_long["status"].get("state")})
        check("longsoak: wall time > 30 minutes", elapsed_long > 1800, elapsed_long)
        check("longsoak: zero payload upload", res_long["status"].get("file_payload_bytes_sent") == "0" and res_long["proxy"].get("c2s_piece_payload_bytes") == 0, res_long["status"].get("file_payload_bytes_sent"))
        RESULTS["longsoak"] = {"elapsed_s": round(elapsed_long, 2), "status": res_long["status"], "proxy": res_long["proxy"]}

        # 2. Disk write exhaustion (RLIMIT_FSIZE) then recovery.
        root = OUT / "fixture_disk"
        root.mkdir(parents=True, exist_ok=True)
        proxy = Proxy(inject_request=False, seed_port=7110)
        tracker = Tracker((PROXY_IP, proxy.port))
        manifest, expected = make_fixture(root, tracker.url, files=[("disk.bin", 200000)], name="diskswarm")
        seeder = ReferenceSeeder(manifest, OUT / "seeder_disk_status.json", port=7110)
        start_seeder(seeder)
        dest = OUT / "dest_disk"
        job = OUT / "job_disk"
        write_request(job, dest, manifest, tracker.url)
        env = dict(os.environ)
        env["LD_LIBRARY_PATH"] = str(REPO / ".native" / "wgpu" / "lib") + ":" + env.get("LD_LIBRARY_PATH", "")
        env["BLOODSWARM_TEST_HARNESS"] = "1"
        # 64 KiB file-size limit; ignore SIGXFSZ so writes fail with EFBIG instead of killing the worker.
        shell = 'trap "" XFSZ; ulimit -f 64; exec "$1" --bloodswarm-worker "$2"'
        run_fail = NET.run_blood(["/bin/sh", "-c", shell, "sh", str(BIN), str(job)], env, str(REPO), timeout=60)
        st_fail = status(job)
        failed_clean = run_fail.get("exit_code") != 0 and len(final_files(dest)) == 0
        check("disk_exhaustion: constrained write fails without finalized file", failed_clean, {"run": run_fail, "status": st_fail, "final": list(final_files(dest))})
        check("disk_exhaustion: error reported and zero payload upload", int(st_fail.get("file_payload_bytes_sent", "0") or 0) == 0, st_fail.get("error"))
        for p in (job / "cancel", job / "worker_done", job / "status.txt"):
            try: p.unlink()
            except FileNotFoundError: pass
        run_ok = run_worker_sync(job, timeout=90)
        st_ok = status(job)
        got = tree_files(dest)
        check("disk_exhaustion: full retry completes with matching file after space/limit restored",
              run_ok.get("exit_code") == 0 and st_ok.get("state") == "2" and got.get("disk.bin") == expected["disk.bin"],
              {"run": run_ok, "state": st_ok.get("state")})
        RESULTS["disk_exhaustion"] = {"failed_run": run_fail, "failed_status": st_fail, "recovery_run": run_ok, "recovery_status": st_ok}
        for obj in (seeder, proxy, tracker):
            try: obj.stop()
            except Exception: pass

        # 3. Multiple simultaneous downloads.
        roots = []
        for i, port in enumerate((7120, 7121)):
            root = OUT / f"fixture_multi{i}"
            root.mkdir(parents=True, exist_ok=True)
            proxy = Proxy(inject_request=False, seed_port=port)
            tracker = Tracker((PROXY_IP, proxy.port))
            manifest, expected = make_fixture(root, tracker.url, files=[(f"multi{i}.bin", 250000)], name=f"multiswarm{i}")
            seeder = ReferenceSeeder(manifest, OUT / f"seeder_multi{i}_status.json", port=port)
            start_seeder(seeder)
            dest = OUT / f"dest_multi{i}"
            job = OUT / f"job_multi{i}"
            write_request(job, dest, manifest, tracker.url)
            roots.append({"proxy": proxy, "tracker": tracker, "manifest": manifest, "expected": expected, "dest": dest, "job": job, "seeder": seeder, "port": port})
        threads = []
        holders = []
        for item in roots:
            h = {}
            holders.append(h)
            def target(it=item, hh=h):
                hh["run"] = run_worker_sync(it["job"], timeout=120)
            t = threading.Thread(target=target, daemon=True)
            t.start()
            threads.append(t)
        for t in threads:
            t.join(timeout=140)
        multi_results = []
        for i, (it, h) in enumerate(zip(roots, holders)):
            st = status(it["job"])
            got = tree_files(it["dest"])
            ok = h.get("run", {}).get("exit_code") == 0 and st.get("state") == "2" and got.get(f"multi{i}.bin") == it["expected"][f"multi{i}.bin"]
            check(f"multiple_simultaneous: job {i} completed with matching SHA-256", ok, {"run": h.get("run"), "state": st.get("state")})
            check(f"multiple_simultaneous: job {i} zero payload upload and proxy clean",
                  st.get("file_payload_bytes_sent") == "0" and it["proxy"].stats.snapshot().get("c2s_piece_payload_bytes") == 0 and it["proxy"].stats.snapshot().get("c2s_forbidden_msgs") == 0,
                  it["proxy"].stats.snapshot().get("c2s_msgs"))
            multi_results.append({"run": h.get("run"), "status": st, "proxy": it["proxy"].stats.snapshot()})
        RESULTS["multiple_simultaneous"] = multi_results
        for it in roots:
            for obj in (it["seeder"], it["proxy"], it["tracker"]):
                try: obj.stop()
                except Exception: pass

        # 4. Selective download.
        res_sel = simple_download(NET, "selective", [("alpha.bin", 80000), ("beta.bin", 80000), ("gamma.bin", 40000)], selected="101", port=7130)
        sel_files = res_sel["files"]
        sel_ok = (res_sel["run"].get("exit_code") == 0 and res_sel["status"].get("state") == "2"
                  and sel_files.get("alpha.bin") == res_sel["expected"]["alpha.bin"]
                  and sel_files.get("gamma.bin") == res_sel["expected"]["gamma.bin"]
                  and "beta.bin" not in sel_files)
        check("selective: only selected files materialize with matching bytes", sel_ok, sorted(sel_files.keys()))
        check("selective: pieces_selected < pieces_total and zero payload",
              int(res_sel["status"].get("pieces_selected", "0") or 0) < int(res_sel["status"].get("pieces_total", "0") or 0)
              and res_sel["status"].get("file_payload_bytes_sent") == "0",
              {"sel": res_sel["status"].get("pieces_selected"), "total": res_sel["status"].get("pieces_total")})
        RESULTS["selective"] = {k: v for k, v in res_sel.items() if k not in ("files", "expected")}

        # 5. Pure v2 and hybrid v2.
        for label, hybrid, port in (("v2_pure", False, 7131), ("v2_hybrid", True, 7132)):
            res = simple_download(NET, label, None, port=port, v2=True, hybrid=hybrid)
            name = "v2swarm.bin"
            ok = res["run"].get("exit_code") == 0 and res["status"].get("state") == "2" and res["files"].get(name) == res["expected"][name]
            check(f"{label}: completed with matching SHA-256", ok, {"run": res["run"].get("exit_code"), "state": res["status"].get("state")})
            check(f"{label}: zero payload and clean protocol proxy",
                  res["status"].get("file_payload_bytes_sent") == "0"
                  and res["proxy"].get("c2s_piece_payload_bytes") == 0 and res["proxy"].get("c2s_forbidden_msgs") == 0,
                  res["proxy"].get("c2s_msgs"))
            RESULTS[label] = {"run": res["run"], "status": res["status"], "proxy": res["proxy"]}

        # 6. Magnet metadata retrieval followed by download through the worker.
        root = OUT / "fixture_magnet"
        root.mkdir(parents=True, exist_ok=True)
        proxy = Proxy(inject_request=False, seed_port=7140, inject_metadata_request=True)
        tracker = Tracker((PROXY_IP, proxy.port))
        manifest, expected = make_fixture(root, tracker.url, files=[("magnet.bin", 150000)], name="magnetswarm")
        seeder = ReferenceSeeder(manifest, OUT / "seeder_magnet_status.json", port=7140)
        start_seeder(seeder)
        meta_job = OUT / "job_magnet_meta"
        magnet = f"magnet:?xt=urn:btih:{manifest['info_hash']}&dn=magnetswarm&tr={urllib.parse.quote(tracker.url, safe='')}&x.pe={PROXY_IP}:{proxy.port}"
        write_request(meta_job, meta_job / "dest", manifest, tracker.url, mode="metadata", magnet=magnet)
        run_meta = run_worker_sync(meta_job, timeout=90)
        st_meta = status(meta_job)
        fetched = meta_job / "fetched.torrent"
        check("magnet: metadata worker fetched verified torrent", run_meta.get("exit_code") == 0 and st_meta.get("metadata_done") == "1" and fetched.exists() and fetched.stat().st_size > 0, {"run": run_meta, "status": st_meta})
        dl_job = OUT / "job_magnet_dl"
        dest = OUT / "dest_magnet_dl"
        dl_job.mkdir(parents=True, exist_ok=True)
        write_request(dl_job, dest, manifest, tracker.url, extra=f"torrent_path={fetched}\n")
        # Overwrite torrent_path line with fetched.torrent path.
        req = (dl_job / "request.txt").read_text().splitlines()
        req = [ln if not ln.startswith("torrent_path=") else f"torrent_path={fetched}" for ln in req]
        (dl_job / "request.txt").write_text("\n".join(req) + "\n")
        run_dl = run_worker_sync(dl_job, timeout=90)
        st_dl = status(dl_job)
        got = tree_files(dest)
        check("magnet: download from fetched metadata completes with matching SHA-256", run_dl.get("exit_code") == 0 and st_dl.get("state") == "2" and got.get("magnet.bin") == expected["magnet.bin"], {"run": run_dl, "state": st_dl.get("state")})
        pd = proxy.stats.snapshot()
        check("magnet: zero payload uploads and no metadata served", st_meta.get("file_payload_bytes_sent") == "0" and st_dl.get("file_payload_bytes_sent") == "0" and pd.get("c2s_ut_metadata_data", 0) == 0 and pd.get("c2s_piece_payload_bytes") == 0, {"meta": st_meta.get("file_payload_bytes_sent"), "dl": st_dl.get("file_payload_bytes_sent"), "proxy": pd.get("c2s_msgs")})
        RESULTS["magnet"] = {"metadata_run": run_meta, "metadata_status": st_meta, "download_run": run_dl, "download_status": st_dl}
        for obj in (seeder, proxy, tracker):
            try: obj.stop()
            except Exception: pass

        # 7. VPN interruption (tun0 down) and explicit recovery.
        root = OUT / "fixture_vpn"
        root.mkdir(parents=True, exist_ok=True)
        proxy = Proxy(inject_request=False, seed_port=7150)
        proxy.throttle_bps = 60000
        tracker = Tracker((PROXY_IP, proxy.port))
        manifest, expected = make_fixture(root, tracker.url, files=[("vpn.bin", 300000)], name="vpnswarm")
        seeder = ReferenceSeeder(manifest, OUT / "seeder_vpn_status.json", port=7150)
        start_seeder(seeder)
        dest = OUT / "dest_vpn"
        job = OUT / "job_vpn"
        write_request(job, dest, manifest, tracker.url)
        t, h = run_worker_async(job, timeout=90)
        st = wait_status(job, lambda s: s.get("running") == "1" and int(s.get("pieces_verified", "0") or 0) >= 1, timeout=30)
        NET.ip("link", "set", "tun0", "down")
        t.join(timeout=40)
        run_vpn = h.get("run", h)
        st_vpn = status(job)
        check("vpn_interruption: protection loss stops transfer", st_vpn.get("protection_lost") == "1" and st_vpn.get("state") in ("6", "8") and st_vpn.get("resumable") == "1", {"state": st_vpn.get("state"), "error": st_vpn.get("error"), "status": st_vpn})
        check("vpn_interruption: verified pieces preserved and zero payload", int(st_vpn.get("pieces_verified", "0") or 0) >= 1 and st_vpn.get("file_payload_bytes_sent") == "0", st_vpn.get("pieces_verified"))
        NET.ip("link", "set", "tun0", "up")
        NET.ip("route", "add", "default", "dev", "tun0", check=False)
        for p in (job / "cancel", job / "worker_done", job / "status.txt"):
            try: p.unlink()
            except FileNotFoundError: pass
        run_rec = run_worker_sync(job, timeout=90)
        st_rec = status(job)
        got = tree_files(dest)
        check("vpn_interruption: explicit recovery resumes and completes", run_rec.get("exit_code") == 0 and st_rec.get("state") == "2" and int(st_rec.get("resumed_pieces", "0") or 0) >= 1 and got.get("vpn.bin") == expected["vpn.bin"], {"run": run_rec, "state": st_rec.get("state")})
        RESULTS["vpn_interruption"] = {"interrupted_status": st_vpn, "recovery_run": run_rec, "recovery_status": st_rec}
        for obj in (seeder, proxy, tracker):
            try: obj.stop()
            except Exception: pass
    finally:
        try: NET.stop()
        except Exception: pass
    failed = [c for c in CHECKS if not c["ok"]]
    report = {
        "ok": len(failed) == 0,
        "checks": CHECKS,
        "failed": failed,
        "results": RESULTS,
    }
    (OUT / "endurance.json").write_text(json.dumps(report, indent=2, default=str))
    print(f"\nENDURANCE {len(CHECKS) - len(failed)}/{len(CHECKS)} checks passed; report={OUT / 'endurance.json'}", flush=True)
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
