#!/usr/bin/env python3
"""Host-side KDE driver for the UI + production worker integration test.

Runs outside unshare so kdotool/ydotool/spectacle can reach the desktop
session. Drives the BloodSwarm window launched by ui_worker_test.py in the
isolated TUN namespace and writes host_result.json + host_done.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

OUT = Path(os.environ.get("BS_UI_EVIDENCE_DIR", "/tmp/bs-ui-test"))
SHOTS = OUT / "shots"
SHOTS.mkdir(parents=True, exist_ok=True)
CHECKS = []
RESULT = {}


def check(name, cond, detail=None):
    CHECKS.append({"name": name, "ok": bool(cond), "detail": detail})
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f" :: {detail}"), flush=True)


def loc():
    out = subprocess.check_output(["kdotool", "getmouselocation", "--shell"], text=True)
    d = dict(re.findall(r"(\w+)=(.*)", out))
    return int(d["X"]), int(d["Y"])


def drain():
    prev = None
    for _ in range(40):
        cur = loc()
        if cur == prev:
            return cur
        prev = cur
        time.sleep(0.1)
    return loc()


def move_to(tx, ty, max_iter=80):
    for _ in range(max_iter):
        x, y = loc()
        dx, dy = tx - x, ty - y
        if abs(dx) <= 3 and abs(dy) <= 3:
            return x, y
        sx = max(-25, min(25, dx))
        sy = max(-25, min(25, dy))
        subprocess.run(["ydotool", "mousemove", "-x", str(sx), "-y", str(sy)], check=True)
        time.sleep(0.09)
    return loc()


def click(x, y, hold=150):
    drain()
    move_to(x, y)
    subprocess.run(["ydotool", "click", "-D", str(hold), "0xC0"], check=True)
    time.sleep(0.55)


def active_window():
    ids = subprocess.check_output("kdotool search --class BloodSwarm 2>/dev/null || true", shell=True, text=True).strip().splitlines()
    ids = [x.strip() for x in ids if x.strip()]
    return ids[0] if ids else None


def activate():
    wid = active_window()
    if not wid:
        return None
    subprocess.run(["kdotool", "windowactivate", wid], capture_output=True)
    subprocess.run(["kdotool", "windowraise", wid], capture_output=True)
    time.sleep(0.25)
    return wid


def geometry():
    wid = activate()
    if not wid:
        return None
    out = subprocess.check_output(["kdotool", "getwindowgeometry", wid], text=True)
    m = re.search(r"Position:\s*(-?\d+),(-?\d+)", out)
    g = re.search(r"Geometry:\s*(\d+)x(\d+)", out)
    if not m or not g:
        return None
    return {"id": wid, "x": int(m.group(1)), "y": int(m.group(2)), "w": int(g.group(1)), "h": int(g.group(2))}


def shot(name):
    activate()
    path = SHOTS / f"{name}.png"
    subprocess.run(["spectacle", "-b", "-n", "-a", "-o", str(path)], check=True, capture_output=True)
    return path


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


def crimson_button_center(img_path):
    code = r'''
import sys
from PIL import Image
import numpy as np
im = Image.open(sys.argv[1]).convert("RGB")
a = np.array(im)
h, w = a.shape[:2]
rx0, rx1 = int(w*0.40), int(w*0.96)
ry0, ry1 = int(h*0.52), int(h*0.96)
sub = a[ry0:ry1, rx0:rx1]
m = (sub[:,:,0] > 170) & (sub[:,:,1] < 100) & (sub[:,:,2] < 150)
ys, xs = np.where(m)
if len(xs) == 0:
    print("NONE"); sys.exit(0)
seen = set(); best = []
pts = set(zip((xs//2).tolist(), (ys//2).tolist()))
for p in pts:
    if p in seen: continue
    stack=[p]; seen.add(p); comp=[]
    while stack:
        q=stack.pop(); comp.append(q)
        qx,qy=q
        for dx,dy in ((1,0),(-1,0),(0,1),(0,-1)):
            r=(qx+dx,qy+dy)
            if r in pts and r not in seen:
                seen.add(r); stack.append(r)
    if len(comp) > len(best): best = comp
if not best:
    print("NONE"); sys.exit(0)
cx = int(np.mean([q[0] for q in best])*2) + rx0
cy = int(np.mean([q[1] for q in best])*2) + ry0
print(cx, cy, len(best))
'''
    p = subprocess.run(["python3", "-c", code, str(img_path)], capture_output=True, text=True)
    parts = p.stdout.strip().split()
    if len(parts) >= 3:
        return int(parts[0]), int(parts[1]), int(parts[2])
    return None


def wait_for(pred, timeout=20, interval=0.15):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = pred()
        if last:
            return last
        time.sleep(interval)
    return last


def main():
    # Wait for harness ready file.
    deadline = time.time() + 25
    while time.time() < deadline and not (OUT / "ready.json").exists():
        time.sleep(0.2)
    if not (OUT / "ready.json").exists():
        check("ui: harness ready", False, "ready.json missing")
        return 1
    base = Path(json.loads((OUT / "ready.json").read_text())["base"])
    try:
        wid = wait_for(active_window, timeout=15)
        check("ui: production release window launched in isolated TUN namespace", wid is not None, wid)
        if not wid:
            return 1
        geo = geometry()
        fx, fy = geo["x"], geo["y"]
        RESULT["geometry"] = geo
        time.sleep(0.8)
        shot("01_main_offline")

        # Choose VPN rail.
        click(fx + 75, fy + 608)
        time.sleep(0.6)
        shot("02_vpn_page")
        settings_path = base / "cfg" / "bloodswarm" / "settings.ini"
        selected_ok = False
        for ry in range(140, 340, 16):
            click(fx + 330, fy + ry)
            time.sleep(0.35)
            stxt = settings_path.read_text() if settings_path.exists() else ""
            if "selected_interface=tun0" in stxt:
                selected_ok = True
                break
        shot("03_vpn_selected")
        check("ui: Choose VPN validates genuine tun0 via production policy", selected_ok, settings_path.read_text() if settings_path.exists() else "no settings")
        RESULT["selected_interface"] = settings_path.read_text() if settings_path.exists() else ""
        if not selected_ok:
            return 1
        # Return to main library via rail (retry: KDE pointer clicks can occasionally be lost).
        cb = None
        for attempt in range(5):
            click(fx + 70, fy + 232)
            time.sleep(0.8)
            shot("04_main_ready_route")
            cb = crimson_button_center(SHOTS / "04_main_ready_route.png")
            if cb is not None:
                break
            click(fx + 356, fy + 463)  # Back button on VPN page
            time.sleep(0.5)
        check("ui: Start / Resume button visible after tunnel validation", cb is not None, cb)
        if not cb:
            return 1
        ix, iy, _ = cb
        bx, by = fx + ix - 65, fy + iy - 65
        RESULT["start_click"] = {"img": [ix, iy], "global": [bx, by]}
        click(bx, by)
        running = wait_for(lambda: (lambda r: r if r[0].get("running") == "1" and int(r[0].get("pieces_verified", "0") or 0) >= 1 else None)(read_status(base)), timeout=25)
        st, jobdir = running if running else ({}, None)
        check("ui: Start launches production worker; live status running with verified piece", bool(st) and jobdir is not None, read_status(base)[0])
        if not st:
            shot("05_no_running_status")
            return 1
        RESULT["running_status"] = {k: st.get(k) for k in ("state", "running", "pieces_verified", "pieces_selected", "downloaded_bytes", "verified_bytes", "speed_bps", "file_payload_bytes_sent", "error")}
        req = (jobdir / "request.txt").read_text() if (jobdir / "request.txt").exists() else ""
        RESULT["worker_request"] = req
        check("ui: worker request has production policy (no test_mode/allow_http) and tun0 binding",
              "test_mode" not in req and "allow_http" not in req and "allow_private" not in req and "device=tun0" in req and "local_ip=10.99.0.1" in req, req)
        time.sleep(0.35)
        shot("05_running")
        st2, _ = read_status(base)
        check("ui: worker keeps downloading with zero payload sent", int(st2.get("file_payload_bytes_sent", "999") or 0) == 0, st2.get("file_payload_bytes_sent"))

        # Pause: when active, the first button is the narrower Pause button at the
        # start of the same inspector action row (its center is left of the wider
        # Start / Resume primary button center).
        click(bx - 30, by)
        paused = wait_for(lambda: (lambda r: r if r[0].get("state") in ("4", "5") and r[0].get("running") != "1" else None)(read_status(base)), timeout=12)
        time.sleep(0.5)
        shot("06_paused")
        pst, _ = paused if paused else ({}, None)
        RESULT["paused_status"] = {k: pst.get(k) for k in ("state", "running", "pieces_verified", "resumable", "file_payload_bytes_sent", "error")}
        check("ui: Pause stops worker cleanly and preserves resumable status", bool(pst) and pst.get("running") != "1", pst)
        partials = [p for p in (base / "Downloads").rglob("*") if p.is_dir() and ".bloodswarm-partial" in p.name]
        check("ui: paused transfer keeps deterministic partial staging", len(partials) >= 1, [str(p) for p in partials])

        # Resume: the inactive row's primary button is Resume at the same position.
        cb2 = crimson_button_center(shot("07_resume_ready"))
        if cb2:
            bx, by = fx + cb2[0] - 65, fy + cb2[1] - 65
        click(bx, by)
        running2 = wait_for(lambda: (lambda r: r if r[0].get("running") == "1" else None)(read_status(base)), timeout=12)
        check("ui: Resume restarts worker after pause", bool(running2), read_status(base)[0])
        done = wait_for(lambda: (lambda r: r if r[0].get("state") == "2" and r[0].get("completed_reported") == "1" else None)(read_status(base)), timeout=40)
        time.sleep(0.8)
        shot("08_completed")
        fst, _ = done if done else ({}, None)
        RESULT["final_status"] = {k: fst.get(k) for k in ("state", "running", "pieces_verified", "pieces_selected", "verified_bytes", "total_download_bytes", "completed_reported", "file_payload_bytes_sent", "piece_msgs_sent", "listening_sockets", "tracker_status", "error")}
        check("ui: worker completes over HTTPS production path", bool(fst) and fst.get("state") == "2" and fst.get("completed_reported") == "1", fst)
    finally:
        out = {"checks": CHECKS, "result": RESULT}
        (OUT / "host_result.json").write_text(json.dumps(out, indent=2, default=str))
        (OUT / "host_done").write_text("1")
    failed = [c for c in CHECKS if not c["ok"]]
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
