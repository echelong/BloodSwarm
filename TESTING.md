# Testing

Tests use generated fixtures only. No public swarm, tracker, magnet or personal file is used.

## Automated Blood tests

Prerequisites: Blood 0.0.25 (pinned in `package.blood`), Clang/Lld, and OpenSSL development libraries. Non-UI tests link only system OpenSSL libraries and do not need a display or wgpu headers.

```sh
blood test bencode_tests.blood
blood test native_tests.blood
blood test metainfo_tests.blood
blood test localtest_tests.blood
blood test download_only_tests.blood
blood test engine_pipeline_tests.blood
blood test engine_ref_tests.blood
blood test policy_tests.blood
blood test policy_route_probe.blood
blood test discovery_tests.blood
blood test hash_flow_tests.blood
blood test selection_tests.blood
blood test worker_tests.blood
sh tests/identity/run_identity_policy_tests.sh
```

Observed results on the development machine (Fedora 45 x86_64):

| File | Result |
|---|---|
| `bencode_tests.blood` | 9/9 passed |
| `native_tests.blood` | 6/6 passed |
| `metainfo_tests.blood` | 10/10 passed (v1/v2/hybrid, non-power-of-two v1 pieces, BEP 52 hashing/verification, magnet and bare-hash parsing) |
| `localtest_tests.blood` | 2/2 passed (v1 and hybrid; download verified and peer upload request refused) |
| `download_only_tests.blood` | 5/5 passed |
| `engine_pipeline_tests.blood` | 1/1 passed |
| `engine_ref_tests.blood` | 1/1 (no-op pass when env vars are unset; also run by the independent verifier) |
| `policy_tests.blood` | 3/3 passed (link classification, loopback refusal, IPv4 validation) |
| `policy_route_probe.blood` | 1/1 (no-op pass when `BLOODSWARM_POLICY_IFACE` is unset) |
| `discovery_tests.blood` | 2/2 passed (private-torrent refusal, unvalidated-route refusal) |
| `hash_flow_tests.blood` | 2/2 passed |
| `selection_tests.blood` | 1/1 passed |
| `worker_tests.blood` | 1/1 (no-op pass when `BLOODSWARM_WORKER_DIR` is unset; exercised by the independent verifier) |
| `tests/identity/run_identity_policy_tests.sh` | identity policy regressions passed |

`download_only_tests.blood` is the permanent regression guard:

- `send_download_msg` refuses `PIECE`, `HAVE`, `BITFIELD`, `EXTENDED`, `CHOKE`, `UNCHOKE`; invalid `REQUEST`/`CANCEL` lengths are rejected.
- Static scan: `engine.blood` contains no `build_piece`, `send_msg(`, `listen_fd`, `accept_fd`, `seed_after_download` or `upload_file`, and contains `send_download_msg`, `is_forbidden_download_msg` and `refused_requests`.
- Static scan: `main.blood` contains no upload/seeding controls and contains the permanent `DOWNLOAD ONLY` indicator. `worker.blood` and `metadata.blood` are checked for no listener, no metadata serving.
- Policy gates refuse unbound, loopback and default-route operation without opening network sockets.
- Tracker query construction always includes `uploaded=0` and `port=0`.

Additional isolated suites:

```sh
BS_EVIDENCE_DIR=/tmp/bs-tracker BLOODSWARM_REF_PYTHON=/tmp/refclient-venv/bin/python tests/independent/run_tracker_accounting_repro.sh
BS_EVIDENCE_DIR=/tmp/bs-dualstack tests/independent/run_dualstack.sh
tests/independent/run_policy_routing.sh
BS_HASH_EVIDENCE_DIR=/tmp/bs-hash-flow BLOODSWARM_REF_PYTHON=/tmp/refclient-venv/bin/python tests/independent/run_hash_flow_test.sh
```

## Independent verification

`tests/independent/run_verified_download.sh` executes `tests/independent/verify.py` inside `unshare -rn`. Install libtorrent only in a test virtualenv:

```sh
python3.12 -m venv /tmp/refclient-venv
/tmp/refclient-venv/bin/pip install libtorrent   # 2.1.3.0, test dependency only
BS_EVIDENCE_DIR=/tmp/bs-ev8 BLOODSWARM_REF_PYTHON=/tmp/refclient-venv/bin/python tests/independent/run_verified_download.sh
```

Observed result: `{"ok": true, "checks_total": 196, "checks_failed": 0}` (evidence `/tmp/bs-verify-final`).

Coverage in `verify.py` / `testns.py`:

- Isolated user+network namespace topology: client TUN `tun0` (10.99.0.1/32, default route), alternative TUN `alt0` (10.98.0.2/32, no default route, leak monitor), `dummy0`, `bridge0`, `veth0/veth1`, `wg0`; parent `dummy0` (10.99.0.2 seeder, .3 tracker, .4 proxy, .5 DNS, .9 unused resolver); forwarding pause/resume; TUN replace/delete helpers.
- Reference seeder: unmodified libtorrent 2.1.3.0 seed mode; protocol-aware TCP proxy records every peer-wire frame and can inject `REQUEST` or metadata extension requests; `tcpdump` pcap parser audits flows, inbound SYNs, IPv6 and alternative route.
- Complete, selective, tracker tier failover, pure v2 (BEP 52), hybrid v1+v2, magnet BEP 9/10 metadata and worker download/recheck.
- Production TLS path: HTTPS tracker with generated test CA (`SSL_CERT_FILE`), hostname resolved through bound UDP DNS server (`BLOODSWARM_TEST_RESOLV_CONF`), only A queries (no AAAA/IPv6), failure on DNS failure and IPv6-only host.
- Restart overwrite refusal; SIGKILL crash mid-transfer + recheck/resume; stalled network longer than inactivity timeout; tunnel down, interface replacement, partial def1 route loss, default route moved to alternative interface; no fallback traffic, verified pieces kept, explicit resume completes.
- Policy matrix: default-route/dummy/ethernet/bridge/veth/loopback/wg0 accepted or refused as specified; missing interface and bind failure fail closed; no listener, no upload.
- Worker download and recheck modes via `worker_tests.blood`, with protocol proxy and tracker accounting.

CI runs this as the `independent-download-only` job. Both GitHub Actions jobs passed for v0.3.0-alpha.1 in [run 52845145206](https://github.com/echelong/BloodSwarm/actions/runs/52845145206): `blood-tests` (parser, native, metainfo, policy, worker and download-only suites) and `independent-download-only` (this suite).

## Controlled benchmark

```sh
BS_BENCH_DIR=/tmp/bs-bench5 BLOODSWARM_REF_PYTHON=/tmp/refclient-venv/bin/python tests/independent/run_benchmark.sh
```

Observed result in `/tmp/bs-bench5/benchmark.json` and [`docs/benchmark-v0.3.0-alpha.1.json`](docs/benchmark-v0.3.0-alpha.1.json): both throttled 4 MB/s and uncapped modes pass for BloodSwarm worker and libtorrent; both SHA-256 verify; zero payload uploads. Numbers and limits are in [docs/BENCHMARK.md](docs/BENCHMARK.md).

## Endurance

```sh
BS_ENDURANCE_DIR=/tmp/bs-endurance BLOODSWARM_REF_PYTHON=/tmp/refclient-venv/bin/python tests/independent/run_endurance.sh
```

Runs the **release worker binary** in the isolated TUN network. The soak fixture is 8,000,000 bytes at a 24,000 B/s proxy (about 5.5 minutes of active transfer; 245 pieces). During the soak it performs: pause/cancel + restart with resumed pieces, a 5-second forwarding outage, forced SIGKILL, a corrupted staged piece rejected by recheck, and final completion. It samples worker RSS, file descriptors, CPU ticks, disk write bytes, and status speeds; verifies final SHA-256, no staging leftovers, no orphan worker, and zero payload upload via status and proxy.

Additional scenarios in the same run: an uninterrupted 48,000,000-byte transfer at 24,000 B/s lasting more than 30 minutes, disk-write exhaustion via `RLIMIT_FSIZE` (worker fails closed without final file, then completes after the limit is restored), two simultaneous workers, selective download, pure v2 and hybrid v2, magnet metadata fetch then download with no metadata served, and `tun0` down protection loss + explicit resume. Results are saved in `endurance.json` in `BS_ENDURANCE_DIR`. Observed result on the development machine: **39/39 checks passed** (`/tmp/bs-endurance-final`).

## Local test and KDE interactive checks

1. Start BloodSwarm. The first screen is offline with **Privacy-first. Download-only. Built in Blood.**, Add torrent, Choose VPN and Run local test, and the rail shows `DOWNLOAD ONLY` / `File uploads: Disabled` / `Seeding: Disabled` / `Torrent payload sent: 0 B`.
2. Press **Run local test**. A `bloodswarm-localtest.bin` entry appears as `Completed (local test)`, inspector opens, and the banner reports local session.
3. Inspector tabs Overview/Files/Pieces (Pulse)/Sources/Trackers/Privacy switch; file rows select; Settings toggles persist to `~/.config/bloodswarm/settings.ini`; Privacy page shows DHT off by default and PEX/LSD/UPnP unavailable.
4. Real KDE Wayland window captures are in `docs/` and the session evidence directory.

Real KDE UI + production worker integration (14/14 checks, [`docs/ui-worker-v0.3.0-alpha.1.json`](ui-worker-v0.3.0-alpha.1.json)):

```sh
BS_UI_EVIDENCE_DIR=/tmp/bs-ui-test tests/independent/run_ui_worker_test.sh
```

This launches the release app window inside `unshare -rmn` with a genuine `tun0`, test-only `/etc/resolv.conf` bind mount, HTTPS tracker (test CA via `SSL_CERT_FILE`) and public TEST-NET-2 fixture addresses so the production UI worker request (no `test_mode`/`allow_http`/`allow_private`) passes non-private endpoint policy. Host `kdotool`/`ydotool`/`spectacle` drive the real KDE window. Verified: `Choose VPN` validates `tun0`; Start launches the production worker and shows live progress/speed; Pause stops the worker and keeps partial staging; Resume restarts it; completion verifies SHA-256, emits tracker started/completed with `uploaded=0` and `port=0`, keeps payload sent 0 B, and the protocol proxy sees only allowed download-only messages. Screenshots: `docs/screenshot-live-running.png`, `docs/screenshot-paused.png`, `docs/screenshot-live-completed.png`.

Endurance final run `/tmp/bs-endurance2` (`docs/endurance-v0.3.0-alpha.1.json`): 36/36 checks, soak wall 344.8 s (>5 min), 245/245 pieces, SHA-256 ok, peak RSS 11,848 KB, peak FDs 9, CPU 240 ticks (2.4 s), proxy forbidden/payload 0, disk exhaustion fail-closed state 3 + recovery, simultaneous 2/2, selective, v2/hybrid, magnet metadata+download, VPN down state 6 + explicit recovery.

Not interactively verified on KDE in this session: clicking an individual piece-map tile to change inspector selection (the map renders all tiles; tile click did not change selection in the test), file-manager drag-and-drop (blocked by missing host drop API), and real commercial VPN provider/OS suspend behavior.

Headless render hooks:

```sh
BLOODSWARM_SCENARIO=local ~/.local/bin/bloodswarm --headless-render /tmp/local.png --frames 12
BLOODSWARM_SCENARIO=local-hybrid ~/.local/bin/bloodswarm --headless-render /tmp/hybrid.png --frames 12
```
