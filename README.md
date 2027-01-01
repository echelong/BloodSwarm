# BloodSwarm

**Privacy-first. Download-only. Built in Blood.**

BloodSwarm is an original, local-first KDE BitTorrent desktop client written in Blood 0.0.25. It is designed around an explicit network policy: the app starts offline, internet download requires a user-selected, already-configured VPN tunnel interface, and the engine has no file-upload or seeding path. It is not affiliated with BiglyBT or any other BitTorrent client.

> **Status: alpha prerelease.** The latest published tag is `v0.3.0-alpha.1`. Current `main` is a strictly download-only client with an asynchronous background worker, live UI progress, pause/resume/restart/recheck, queue/concurrency, selective files and priorities, magnet and bare-hash metadata (BEP 9/10), HTTPS and UDP trackers, optional read-only DHT discovery, non-power-of-two v1 torrents, and pure v2/hybrid downloads. Independent verification uses libtorrent 2.1.3 in an isolated network namespace. Public-swarm use, real OS suspend/wake and public DHT/UDP trackers remain unverified; see [Current limitations](#current-limitations-and-unverified-items).

![BloodSwarm after a Local test, showing the permanent DOWNLOAD ONLY indicator and measured download statistics](docs/screenshot-local-test.png)

*Real KDE window capture of **Run local test** using freshly generated synthetic data (100,000 bytes, 7 pieces, v1). The permanent indicator shows measured values; no upload graph, upload column or sharing ratio exists.*

![BloodSwarm live background worker transfer over validated tun0](docs/screenshot-live-running.png)

*Real KDE window capture from the UI + production worker integration test: live worker transfer over a validated genuine `tun0` with HTTPS tracker, measured speed/peak/average, live progress graph and zero payload sent.*

![BloodSwarm completed transfer with verified files and zero upload](docs/screenshot-live-completed.png)

*Real KDE window capture after Pause/Resume and completion: 19/19 pieces verified, 600,000 bytes, SHA-256 matched, tracker completion reported with `uploaded=0`, payload sent 0 B.*

## Download-only guarantee

- **No upload code path.** The production engine only sends `INTERESTED`, `NOT_INTERESTED`, `REQUEST` and `CANCEL`. `peer.blood` exports an allow-listed sender (`send_download_msg`) that returns `UploadForbidden` for `PIECE`, `HAVE`, `BITFIELD`, `EXTENDED`, `CHOKE` and `UNCHOKE`. The old generic sender is not used by the engine.
- **Never seeds, during or after.** The engine never listens for or accepts incoming peer connections. Incoming `REQUEST` is counted and ignored, even for pieces already downloaded. Handshake reserved bits are zero.
- **No switches.** Settings, CLI arguments, session state and saved files contain no upload, seeding, sharing-ratio or upload-bandwidth option. Old settings keys are ignored on load.
- **Honest tracker reports.** Tracker announces always send `uploaded=0` and `port=0`; the completion announce sends `event=completed` with `uploaded=0`.
- **Narrow metadata path.** Magnet BEP 9/10 retrieval sends only the BEP 10 handshake and `ut_metadata` requests for verified metadata. BloodSwarm never serves metadata, never answers `ut_metadata` data requests, and ignores unsupported extension messages.
- **No listener.** There is no incoming peer listener, PEX, LSD, UPnP, NAT-PMP or web seed. Optional public DHT discovery is outbound-only, off by default, and available only for an explicitly confirmed public bare hash. It sends BEP 5 `get_peers` with BEP 43 read-only behavior, never announces, never answers queries, and never serves metadata. Private torrents (BEP 27) keep public discovery forbidden.
- **Tunnel policy.** Production requires a selected non-loopback IPv4 tunnel (`tun`/`tap`/`wireguard`/`ppp`) with effective full-tunnel routing, including Linux policy routing. Ordinary Ethernet/Wi-Fi/bridge/veth/dummy/loopback interfaces are refused before DNS or sockets. Sockets bind to the selected interface (`SO_BINDTODEVICE`) and local address; DNS uses a bound UDP socket to the configured resolver. Production accepts HTTPS trackers and BEP 15 UDP trackers. HTTP/private-address test policy exists only in the isolated verification harness and cannot be enabled from the UI or saved settings.
- **Runtime protection.** During a transfer the engine revalidates tunnel identity, link state, IPv4 address, effective full-tunnel routing and bind every second. Interface removal/replacement, route loss or link-down stops networking immediately, reports protection loss, closes peer sockets and keeps verified pieces for explicit resume.
- **Zero uploads is not anonymity.** Peers and trackers can still see the address you connect from. A VPN changes that address; it cannot guarantee anonymity or make a download untraceable.

## Independent verification

`tests/independent/run_verified_download.sh` runs `tests/independent/verify.py` inside a fresh `unshare -rn` namespace with a genuine client TUN (`tun0`), an alternative route monitor (`alt0`), a server-side `dummy0`, and no host network. An unmodified **libtorrent 2.1.3** client is the reference seeder; a Python HTTP/HTTPS tracker (test CA for TLS), a protocol-aware TCP proxy, bound DNS server and `tcpdump` pcap parser observe every flow. libtorrent is a test dependency only.

Observed on the development machine (`/tmp/bs-verify-final`): **196 checks, 196 passed, 0 failed.** The suite covers complete and selective downloads, metadata/magnet, pure v2 and hybrid v2, tracker tier failover, HTTPS with bound DNS, DNS/AAAA fail-closed cases, restart overwrite refusal, crash resume with recheck, stalled-network resume, tunnel down/replacement/def1 loss/route change, alternative-route and IPv6 leak monitors, worker download/recheck, and the policy matrix (dummy/ethernet/bridge/veth/loopback/wg0).

Key results:

- Complete v1 download: all 122 pieces verified, 3,985,000 bytes, SHA-256 matches; proxy saw only `INTERESTED`, `REQUEST`, `NOT_INTERESTED`; zero forbidden client frames, zero client piece payload, zero inbound SYNs, zero listeners.
- Tracker announces always carry `uploaded=0` and `port=0`; worker/tracker reports show zero payload uploaded.
- Pure v2 and hybrid v1+v2 downloads from libtorrent complete with matching SHA-256.
- Magnet metadata fetch uses only BEP 10 handshake and `ut_metadata` requests; injected `ut_metadata` data request and unsupported extension are refused/ignored; zero payload, no listeners.
- Protection loss on tunnel down, interface replacement, partial def1 route and route change stops all transfer bytes; no packets reach the alternative route or IPv6.
- See [TESTING.md](TESTING.md) for commands, individual checks and evidence paths.

## Benchmark

Controlled comparison on an isolated TUN network with one libtorrent reference seeder serving the same 16 MiB fixture (262,144 B pieces, 64 pieces) to BloodSwarm's worker engine and to libtorrent 2.1.3, with SHA-256 verification and zero payload upload checks. Host: AMD Ryzen 7 3700X, Linux 7.3.11. Raw evidence: [`docs/benchmark-v0.3.0-alpha.1.json`](docs/benchmark-v0.3.0-alpha.1.json); method: [docs/BENCHMARK.md](docs/BENCHMARK.md).

| Link | Client | Engine time | Average | Peak | Max RSS | Verified |
|---|---|---:|---:|---:|---:|---|
| Proxy throttled 4 MB/s | BloodSwarm 0.3.0 worker | 5.539 s | 3,028,925 B/s | 10,037,628 B/s | 14,432 KB | 16 MiB SHA-256 ok, 0 B payload sent |
| Proxy throttled 4 MB/s | libtorrent 2.1.3 | 4.962 s | 3,380,969 B/s | — | 28,144 KB | 16 MiB SHA-256 ok, 0 B payload upload |
| Uncapped | BloodSwarm 0.3.0 worker | 0.247 s | 67,923,951 B/s | 67,923,951 B/s | 14,512 KB | 16 MiB SHA-256 ok, 0 B payload sent |
| Uncapped | libtorrent 2.1.3 | 0.738 s | 22,710,161 B/s | — | 28,064 KB | 16 MiB SHA-256 ok, 0 B payload upload |

These are single-run measurements on a loopback-style isolated TUN with one seeder, not a public-swarm or real-VPN benchmark.

## Endurance

`BS_ENDURANCE_DIR=/tmp/bs-endurance tests/independent/run_endurance.sh` runs the release worker binary in the isolated TUN network. Observed result: **36/36 checks passed** (evidence [`docs/endurance-v0.3.0-alpha.1.json`](docs/endurance-v0.3.0-alpha.1.json), run `/tmp/bs-endurance2`).

- Soak: 8,000,000 bytes at a 24,000 B/s proxy rate; wall time **344.8 s** (>5 min), engine elapsed 318 s, 245/245 pieces, SHA-256 matched, average 23,919 B/s, peak 87,103 B/s. Peak worker RSS **11,848 KB**, peak FDs **9**, CPU ticks **240** (2.4 s at 100 Hz), zero client payload upload; protocol proxy saw only INTERESTED/REQUEST/NOT_INTERESTED/CANCEL (forbidden 0, piece payload 0).
- Soak cycles: pause/cancel + restart at 3.5 s (resumed pieces preserved); 5-second forwarding outage + SIGKILL at 22.7 s (staging survives, forced-exit observed); corrupt staged byte rejected by recheck at 26.8 s; final completion with no staging leftovers and no orphan worker.
- Disk write exhaustion (`RLIMIT_FSIZE`): worker fails closed (`state=3`, `could not size partial file`, no finalized file, zero payload), then completes after the limit is restored.
- Simultaneous: two concurrent workers both complete with SHA-256 matches and zero payload. Selective: only selected files materialize (pieces_selected < pieces_total). Pure v2 and hybrid v2 complete with SHA-256 matches.
- Magnet: BEP 9/10 metadata fetched and verified, download from fetched torrent matches SHA-256; metadata never served, zero payload.
- VPN interruption: `tun0` link down produces `state=6` protection loss (`selected interface is not up`) with verified pieces preserved and zero payload; explicit recovery resumes and completes.

## KDE UI + production worker integration

`BS_UI_EVIDENCE_DIR=/tmp/bs-ui-test tests/independent/run_ui_worker_test.sh` drives the real KDE window launched inside the isolated TUN namespace (host `kdotool`/`ydotool`/`spectacle`, harness in `unshare -rmn` with genuine TUN and test-only `/etc/resolv.conf` mount). Production worker request files contain **no** `test_mode`/`allow_http`/`allow_private` flags; tracker/peer use public TEST-NET-2 addresses (`198.51.100.0/24`) so the production non-private endpoint policy applies, with an HTTPS tracker signed by a generated test CA.

Observed result: **14/14 checks passed** (evidence [`docs/ui-worker-v0.3.0-alpha.1.json`](docs/ui-worker-v0.3.0-alpha.1.json), screenshots above). Steps verified interactively on KDE: Choose VPN validates `tun0`; Start launches the hidden production worker with live speed/progress; Pause stops it cleanly and preserves deterministic partial staging; Resume rechecks and restarts; completion verifies SHA-256, reports `uploaded=0`/`port=0` to the HTTPS tracker, keeps payload sent 0 B, and the protocol proxy sees only allowed download-only client messages.

## What works in this build

- **Asynchronous download engine (`engine.blood`)**: nonblocking concurrent peer connect (`PendingConn`), outbound-only TCP, adaptive request pipeline bounded by measured peer throughput, rarest-first priority scheduling, timeout/cancel/endgame handling, stalled detection, multiple candidate peers and slow-peer replacement, runtime tunnel revalidation, staged private files with `pwrite`/`ftruncate`/`fsync`/rename, v1 SHA-1 and v2/hybrid SHA-256 Merkle verification, background verification/write pool, JSON progress status and completion report.
- **Detached background worker (`worker.blood`)**: hidden `--bloodswarm-worker <job_dir>` mode for `download`, `metadata` and `recheck`; writes private request/status files atomically; enforces the same tunnel/HTTPS policy as production; watches the UI parent and cancels on parent death so no orphan keeps downloading; never listens and never serves metadata or file pieces.
- **Download management (`main.blood`)**: persistent library, queue (`max_concurrent` 1–4), per-job Start/Resume, Pause, Stop, Force recheck, Restart, Remove (keeps files), Delete downloaded files with confirmation, selective file Include/Skip and priority cycling, local test, live progress/speed/ETA/current and peak/average speed, piece map, files list, sources, trackers and privacy inspector.
- **Magnet, bare hash and v2**: magnet or info-hash paste with masked tracker review; metadata worker fetches and verifies metadata over BEP 9/10 narrow control messages, then downloads from the fetched torrent; v1 torrents may use non-power-of-two piece lengths; pure v2 and hybrid v1+v2 torrents parse and verify; tracker tier failover; optional user-supplied HTTPS or UDP trackers.
- **VPN/privacy policy (`policy.blood`)**: tunnel classification (`tun`, `tap`, `wireguard`, `ppp`; rejects Ethernet/Wi-Fi/bridge/veth/dummy/loopback/ipip), UP/IPv4/effective full-tunnel validation including policy routing, bind check, per-second revalidation with fail-closed protection loss.
- **Blood Neon UI 2.1**: permanent download-only indicator; no upload graphs or ratios; all speeds/bytes/elapsed/source counts come from measured worker/engine reports; VPN status panel; interactive piece map; reduced-motion, session-only, concurrency and discovery preference persistence; privacy page explains limits honestly.
- **Local test**: first-party isolated AF_UNIX socket-pair download, verification, injected upload request refusal and temporary-file cleanup for v1 and hybrid.
- **Build and install**: user-local install/update/uninstall scripts, desktop entry, icons, release tarball with SHA-256.

## Current limitations and unverified items

- **Public-swarm VPN use not verified.** Isolated genuine `tun0` tests cover policy, TLS, UDP and revalidation logic. Live commercial WireGuard policy validation passed with non-invasive route lookups; public-swarm throughput and leak capture over that tunnel remain **UNVERIFIED**.
- **Real OS suspend/wake not tested.** Tunnel/network interruption is covered by proxy forwarding pause, TUN down/up, replacement and netns tests; host suspend/wake is **UNVERIFIED**.
- **Drag-and-drop is BLOCKED by the Linux host toolkit.** No file-drop event API is exposed to the Blood app; **Add .torrent** uses the native picker and CLI/Open-With arguments. Drag-and-drop from a file manager is not available.
- **Public DHT and UDP trackers are isolated-only evidence.** Optional read-only DHT and BEP 15 UDP are implemented and covered by synthetic isolated tests. Public DHT swarms and public UDP trackers remain **UNVERIFIED**. PEX, LSD, UPnP/NAT-PMP and web seeds are absent.
- **No rate limits.** There is no download speed limit control and no upload limit because file upload does not exist.
- **Piece-map tile click.** The Pieces (Pulse) map renders all piece tiles and the selected file row works, but clicking an individual tile did not change inspector selection in the KDE test; per-tile inspection is **UNVERIFIED**.
- **Single-machine evidence.** Benchmark and endurance numbers are isolated-network measurements on one host, not a public-swarm comparison.
- **No independent security audit.** Alpha quality; use synthetic or non-sensitive test torrents first.

## Build from source

The compiler version is pinned in `package.blood` (`toolchain: "0.0.25"`, package version `0.3.0`), and `package.lock` pins the Blood UI dependencies. Install Blood 0.0.25 and Clang/Lld 16 or newer. Building the native UI needs Fedora development headers for Wayland, XCB, xkbcommon, FreeType, HarfBuzz, Fontconfig and OpenSSL, plus `wgpu-native` v29 headers and library.

This repository was developed on Fedora 45 with system headers kept untouched: `tools/wgpu-cc` adds a project-local `wgpu-native` library and rpath, and `tools/blood-ns.sh` runs the compiler in a private user mount namespace with project-local headers under `.native/`. `.native/` is not committed. A plain build where headers are system-wide:

```sh
BLOODSWARM_RELEASE_RPATH=1 BLOOD_CC=tools/wgpu-cc blood build -o bloodswarm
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
```

Independent suites (need `unshare`, `tcpdump`, `iproute2` and libtorrent in a test-only virtualenv):

```sh
python3.12 -m venv /tmp/refclient-venv
/tmp/refclient-venv/bin/pip install libtorrent
BS_EVIDENCE_DIR=/tmp/bloodswarm-independent-evidence tests/independent/run_verified_download.sh
BS_BENCH_DIR=/tmp/bloodswarm-benchmark tests/independent/run_benchmark.sh
BS_ENDURANCE_DIR=/tmp/bloodswarm-endurance tests/independent/run_endurance.sh
```

Development-only UI env hooks (`BLOODSWARM_SCENARIO=local|local-hybrid`, `BLOODSWARM_TAB=0..5`, `BLOODSWARM_WINDOW=WxH`, `BLOODSWARM_INSPECTOR=closed`) do not start outside network traffic and do not enable upload or seeding.

## Install, upgrade and removal

Download `bloodswarm-0.3.0-alpha.1-linux-x86_64.tar.gz` and its `SHA256SUMS` from the GitHub release, verify with `sha256sum -c SHA256SUMS`, extract, and run `sh scripts/install.sh` inside the extracted directory (or `scripts/install.sh --prefix <dir>` for a clean prefix).

- Upgrade: `sh scripts/update.sh bloodswarm-0.3.0-alpha.1-linux-x86_64.tar.gz`. Settings, library state and downloads are kept.
- Remove: `sh scripts/uninstall.sh`. Downloads, settings and library state are kept. Add `--purge` to remove BloodSwarm settings and state; downloads are still not deleted.
- Session-only mode and clear-history never delete downloaded files. Deletion of downloaded files requires the explicit confirmation dialog.

## Tests

First-party Blood tests on the development machine: bencode 9, native 6, metainfo 10, local test 2, download-only regression 5, pipeline 1, engine harness 1, policy 3, policy-route probe 1, discovery 2, hash-flow identity 2, selection 1, worker harness 1. Independent suites cover libtorrent verification, tracker accounting, policy routing, dual-stack privacy and hash-flow discovery. The published `v0.3.0-alpha.1` evidence remains the 193-check verifier, 36-check endurance run and 14-check KDE UI integration documented in [TESTING.md](TESTING.md) and [CHANGELOG.md](CHANGELOG.md). GitHub Actions runs the Blood suites and the independent job. CI is not a substitute for hardware and desktop verification.

## License

BloodSwarm original code and assets are licensed under GPL-3.0-or-later. See [LICENSE](LICENSE). Third-party components and their compatible licenses are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
