#!/usr/bin/env python3
"""Isolated policy-routing validation for BloodSwarm tunnel checks.

Reproduces a WireGuard full-tunnel arrangement with a physical default route in
the main table and the VPN default in a separate table selected by policy rules.
No host routing is modified. Interface names, table numbers and firewall marks
are fixture values only.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def run(cmd, check=True):
    p = subprocess.run(cmd, capture_output=True, text=True)
    if check and p.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)} failed: {p.stderr.strip() or p.stdout.strip()}")
    return p


def ip(*args, check=True):
    return run(["ip", *args], check=check)


def blood_probe(iface, expect):
    env = dict(os.environ)
    env["BLOODSWARM_POLICY_IFACE"] = iface
    env["BLOODSWARM_POLICY_EXPECT"] = expect
    env.setdefault("BLOOD_TOOLCHAIN", "0.0.25")
    # Headless policy probe does not need the UI mount namespace. Using the
    # host Blood binary avoids nested unshare and repeated wrapper setup.
    blood = os.environ.get("BLOODSWARM_BLOOD") or "blood"
    cmd = [blood, "test", "policy_route_probe.blood"]
    p = subprocess.run(cmd, cwd=str(REPO), env=env, capture_output=True, text=True)
    return p.returncode == 0, (p.stdout + p.stderr)[-800:]


def setup_base():
    ip("link", "set", "lo", "up")
    ip("link", "add", "eth0", "type", "dummy")
    ip("addr", "add", "10.0.2.15/24", "dev", "eth0")
    ip("link", "set", "eth0", "up")
    ip("route", "add", "default", "via", "10.0.2.2", "dev", "eth0")
    ip("link", "add", "wg0", "type", "wireguard")
    ip("addr", "add", "10.66.0.2/32", "dev", "wg0")
    ip("link", "set", "wg0", "up")


def install_full_policy():
    ip("route", "replace", "default", "dev", "wg0", "table", "51820")
    ip("rule", "add", "lookup", "main", "suppress_prefixlength", "0", check=False)
    ip("rule", "add", "not", "fwmark", "0xca6c", "lookup", "51820", check=False)


def clear_policy():
    ip("rule", "del", "not", "fwmark", "0xca6c", "lookup", "51820", check=False)
    ip("rule", "del", "lookup", "main", "suppress_prefixlength", "0", check=False)
    ip("route", "flush", "table", "51820", check=False)


def main():
    checks = []

    def check(name, cond, detail=""):
        checks.append({"name": name, "pass": bool(cond), "detail": str(detail)})
        print(("PASS" if cond else "FAIL") + f": {name}: {detail}", flush=True)

    # Compile the probe once so later validations measure policy, not rebuild time.
    blood = os.environ.get("BLOODSWARM_BLOOD") or "blood"
    env = dict(os.environ)
    env.setdefault("BLOOD_TOOLCHAIN", "0.0.25")
    built = subprocess.run([blood, "test", "policy_route_probe.blood"], cwd=str(REPO), env=env, capture_output=True, text=True)
    if built.returncode != 0:
        print(built.stdout)
        print(built.stderr, file=sys.stderr)
        raise RuntimeError("policy_route_probe.blood failed to compile")

    setup_base()

    # Positive control: physical default is reachable as a route lookup.
    phys = ip("route", "get", "1.1.1.1").stdout
    check("positive control: physical default lookup uses eth0", "dev eth0" in phys, phys)

    # Unused VPN table must not be accepted.
    ip("route", "replace", "default", "dev", "wg0", "table", "51820")
    unused = ip("route", "get", "1.1.1.1").stdout
    check("unused VPN table does not steal the physical lookup", "dev eth0" in unused, unused)
    ok, detail = blood_probe("wg0", "fail")
    check("reject tunnel whose default exists only in an unused table", ok, detail)

    # Surfshark-like full tunnel policy routing.
    install_full_policy()
    normal = ip("route", "get", "1.1.1.1").stdout
    bound = ip("route", "get", "1.1.1.1", "oif", "wg0").stdout
    sourced = ip("route", "get", "1.1.1.1", "from", "10.66.0.2").stdout
    check("positive control: normal lookup uses wg0 table 51820", "dev wg0" in normal and "51820" in normal, normal)
    check("positive control: tunnel-bound lookup uses wg0", "dev wg0" in bound, bound)
    check("positive control: source-bound lookup uses wg0", "dev wg0" in sourced, sourced)
    ok, detail = blood_probe("wg0", "pass")
    check("accept policy-routed full-tunnel WireGuard", ok, detail)
    ok, detail = blood_probe("eth0", "fail")
    check("physical ethernet remains refused", ok, detail)

    # Table removal.
    ip("route", "flush", "table", "51820")
    ok, detail = blood_probe("wg0", "fail")
    check("reject after VPN routing table removal", ok, detail)
    ip("route", "replace", "default", "dev", "wg0", "table", "51820")
    ok, detail = blood_probe("wg0", "pass")
    check("accept again after VPN table restore", ok, detail)

    # Policy rule change: stop consulting the VPN table.
    ip("rule", "del", "not", "fwmark", "0xca6c", "lookup", "51820")
    after = ip("route", "get", "1.1.1.1").stdout
    check("rule change returns lookup to physical eth0", "dev eth0" in after, after)
    ok, detail = blood_probe("wg0", "fail")
    check("reject after policy rule no longer selects the VPN table", ok, detail)
    ip("rule", "add", "not", "fwmark", "0xca6c", "lookup", "51820")
    ok, detail = blood_probe("wg0", "pass")
    check("accept after policy rule restore", ok, detail)

    # Split tunnel: VPN table has only a specific prefix, physical keeps default.
    clear_policy()
    ip("route", "replace", "10.20.0.0/16", "dev", "wg0", "table", "51820")
    ip("rule", "add", "not", "fwmark", "0xca6c", "lookup", "51820")
    split = ip("route", "get", "1.1.1.1").stdout
    check("split-tunnel public lookup stays on eth0", "dev eth0" in split, split)
    ok, detail = blood_probe("wg0", "fail")
    check("reject genuine split-tunnel fallback", ok, detail)

    # Recreate tunnel interface.
    clear_policy()
    ip("link", "del", "wg0")
    ip("link", "add", "wg0", "type", "wireguard")
    ip("addr", "add", "10.66.0.2/32", "dev", "wg0")
    ip("link", "set", "wg0", "up")
    install_full_policy()
    ok, detail = blood_probe("wg0", "pass")
    check("accept recreated WireGuard interface with restored policy routing", ok, detail)
    ip("link", "del", "wg0")
    ok, detail = blood_probe("wg0", "fail")
    check("reject removed tunnel interface", ok, detail)

    failed = [c for c in checks if not c["pass"]]
    print(json.dumps({"ok": not failed, "passed": len(checks) - len(failed), "failed": failed}, indent=2))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
