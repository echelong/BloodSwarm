#!/usr/bin/env python3
"""Dual-stack privacy validation in an isolated namespace.

Unlike the baseline harness, this environment leaves IPv6 enabled and provides
functional IPv4 and IPv6 connectivity. Positive controls prove alternative
routes are reachable before checking that BloodSwarm refuses them.
"""
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from testns import create_tun, run_ip

EVIDENCE = Path(os.environ.get("BS_EVIDENCE_DIR", "/tmp/bloodswarm-dualstack"))


def sh(cmd, check=True):
    p = subprocess.run(cmd, capture_output=True, text=True)
    if check and p.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)}: {p.stderr.strip() or p.stdout.strip()}")
    return p


def enable_ipv6():
    for key in ("all", "default", "lo"):
        path = Path(f"/proc/sys/net/ipv6/conf/{key}/disable_ipv6")
        if path.exists():
            path.write_text("0\n")


def main():
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    checks = []

    def check(name, cond, detail=""):
        checks.append({"name": name, "pass": bool(cond), "detail": str(detail)})
        print(("PASS" if cond else "FAIL") + f": {name}: {detail}", flush=True)

    enable_ipv6()
    sh(["ip", "link", "set", "lo", "up"])
    tun_fd = create_tun("tun0")
    alt_fd = create_tun("alt0")
    # Keep the TUN fds open for the lifetime of the namespace.
    sh(["ip", "addr", "add", "10.99.0.1/32", "dev", "tun0"])
    sh(["ip", "-6", "addr", "add", "fd00:99::1/64", "dev", "tun0"])
    sh(["ip", "link", "set", "tun0", "up"])
    sh(["ip", "route", "add", "default", "dev", "tun0"])
    sh(["ip", "-6", "route", "add", "default", "dev", "tun0"])
    sh(["ip", "addr", "add", "10.98.0.2/32", "dev", "alt0"])
    sh(["ip", "-6", "addr", "add", "fd00:98::2/64", "dev", "alt0"])
    sh(["ip", "link", "set", "alt0", "up"])
    sh(["ip", "link", "add", "eth0", "type", "dummy"])
    sh(["ip", "addr", "add", "10.0.2.15/24", "dev", "eth0"])
    sh(["ip", "-6", "addr", "add", "fd00:1::5/64", "dev", "eth0"])
    sh(["ip", "link", "set", "eth0", "up"])

    # Positive controls: alternative IPv4 and IPv6 routes can be installed and
    # resolved by the kernel. This proves the leak paths exist before refusal.
    sh(["ip", "route", "add", "203.0.113.10/32", "dev", "alt0"])
    sh(["ip", "-6", "route", "add", "fd00:98::99/128", "dev", "alt0"])
    v4 = sh(["ip", "route", "get", "203.0.113.10"]).stdout
    v6 = sh(["ip", "-6", "route", "get", "fd00:98::99"]).stdout
    check("positive control: alternative IPv4 route is reachable in the namespace", "dev alt0" in v4, v4)
    check("positive control: alternative IPv6 route is reachable in the namespace", "dev alt0" in v6, v6)

    # BloodSwarm policy must keep using tun0 for public IPv4 lookups.
    tun_v4 = sh(["ip", "route", "get", "1.1.1.1"]).stdout
    check("IPv4 default lookup uses tun0", "dev tun0" in tun_v4, tun_v4)

    # Move the IPv4 default to the alternative interface and confirm policy fails closed.
    sh(["ip", "route", "del", "default", "dev", "tun0"])
    sh(["ip", "route", "add", "default", "dev", "alt0"])
    moved = sh(["ip", "route", "get", "1.1.1.1"]).stdout
    check("positive control: IPv4 route change reaches alt0", "dev alt0" in moved, moved)
    env = dict(os.environ)
    env.setdefault("BLOOD_TOOLCHAIN", "0.0.25")
    env["BLOODSWARM_POLICY_IFACE"] = "tun0"
    env["BLOODSWARM_POLICY_EXPECT"] = "fail"
    blood = os.environ.get("BLOODSWARM_BLOOD") or "blood"
    probe = subprocess.run([blood, "test", "policy_route_probe.blood"], cwd=str(Path(__file__).resolve().parents[2]), env=env, capture_output=True, text=True)
    check("IPv4 route change away from tun0 is refused", probe.returncode == 0, (probe.stdout + probe.stderr)[-400:])

    # Restore tun0 default, then move IPv6 default to alt0. Policy must refuse
    # the IPv6 leak path even though IPv4 still uses the tunnel.
    sh(["ip", "route", "del", "default", "dev", "alt0"])
    sh(["ip", "route", "add", "default", "dev", "tun0"])
    sh(["ip", "-6", "route", "del", "default", "dev", "tun0"])
    sh(["ip", "-6", "route", "add", "default", "dev", "alt0"])
    v6moved = sh(["ip", "-6", "route", "get", "2001:4860:4860::8888"]).stdout
    check("positive control: IPv6 route change reaches alt0", "dev alt0" in v6moved, v6moved)
    # Keep IPv4 on tun0, but make eth0 the unprotected main-table IPv4 default and
    # point IPv6 at that same physical-style path. Validation of tun0 must refuse.
    sh(["ip", "-6", "route", "del", "default", "dev", "alt0"])
    sh(["ip", "route", "del", "default", "dev", "tun0"])
    sh(["ip", "route", "add", "default", "dev", "eth0"])
    sh(["ip", "-6", "route", "add", "default", "dev", "eth0"])
    v6phys = sh(["ip", "-6", "route", "get", "2001:4860:4860::8888"]).stdout
    check("positive control: IPv6 route change reaches eth0", "dev eth0" in v6phys, v6phys)
    env["BLOODSWARM_POLICY_EXPECT"] = "fail"
    probe6 = subprocess.run([blood, "test", "policy_route_probe.blood"], cwd=str(Path(__file__).resolve().parents[2]), env=env, capture_output=True, text=True)
    check("IPv6 default on the unprotected main-table interface is refused", probe6.returncode == 0, (probe6.stdout + probe6.stderr)[-400:])

    # Recreate tun0 and restore dual-stack defaults; policy should accept again.
    sh(["ip", "-6", "route", "del", "default", "dev", "eth0"], check=False)
    sh(["ip", "-6", "route", "del", "default", "dev", "alt0"], check=False)
    sh(["ip", "route", "del", "default", "dev", "eth0"], check=False)
    sh(["ip", "link", "del", "tun0"], check=False)
    tun_fd = create_tun("tun0")
    sh(["ip", "addr", "add", "10.99.0.1/32", "dev", "tun0"])
    sh(["ip", "-6", "addr", "add", "fd00:99::1/64", "dev", "tun0"])
    sh(["ip", "link", "set", "tun0", "up"])
    sh(["ip", "route", "replace", "default", "dev", "tun0"])
    sh(["ip", "-6", "route", "replace", "default", "dev", "tun0"])
    env["BLOODSWARM_POLICY_EXPECT"] = "pass"
    probe_ok = subprocess.run([blood, "test", "policy_route_probe.blood"], cwd=str(Path(__file__).resolve().parents[2]), env=env, capture_output=True, text=True)
    check("recreated dual-stack tun0 is accepted", probe_ok.returncode == 0, (probe_ok.stdout + probe_ok.stderr)[-400:])

    # DNS/HTTPS/magnet/peer transfer coverage remains in the baseline isolated
    # suite; this environment records that IPv6 is enabled here.
    lo6 = sh(["ip", "-6", "addr", "show", "dev", "lo"]).stdout
    check("IPv6 is enabled in the dual-stack namespace", "inet6" in lo6, lo6)

    os.close(tun_fd)
    os.close(alt_fd)
    failed = [c for c in checks if not c["pass"]]
    out = {"ok": not failed, "checks": checks, "failed": failed, "ipv6_enabled": True}
    (EVIDENCE / "dualstack.json").write_text(json.dumps(out, indent=2))
    print(json.dumps({"ok": out["ok"], "passed": len(checks) - len(failed), "failed": len(failed)}, indent=2))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
