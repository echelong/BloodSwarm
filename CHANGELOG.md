# Changelog

All notable changes to BloodSwarm are documented here. The project uses a `vMAJOR.MINOR.PATCH` scheme; prereleases carry an `-alpha.N` suffix.

## Unreleased (main, after v0.3.0-alpha.1)

Compatibility, hash discovery, VPN policy-routing and download-integrity work on `main`. The latest published tag remains `v0.3.0-alpha.1`. **Privacy-first. Download-only. Built in Blood.**

### Fixed

- BitTorrent v1 metainfo now accepts non-power-of-two piece lengths inside the existing size bounds. Pure v2 and hybrid torrents still require a BEP 52 power-of-two piece length.
- File-selection parsing accepts both the compact digit form and the comma-separated form written by the desktop UI.
- Tracker completion reporting no longer treats selected-file completion as whole-torrent completion. `left` is whole-torrent remaining bytes. `event=completed` is sent only when the entire torrent finishes in this session after successful finalization. Partial selections, failed writes and content already present at session start do not send `completed`. Stopped announces are sent when the tunnel is still valid. `uploaded=0` is unchanged.
- Tunnel validation now inspects Linux policy routing rules and the tables those rules consult, then checks effective IPv4 lookups for unbound, device-bound and source-bound sockets. A default route that exists only in an unused table is refused. Genuine split-tunnel fallback is still refused. Interface names, table numbers and firewall marks are not hardcoded.
- Completed library entries can be verified again with Force recheck. Recheck hashes local files and does not start a download or announce to trackers.
- Piece-map tiles are clickable buttons, support arrow-key navigation, and no longer invent verification state when the piece map is missing. Large maps aggregate tile ranges from the real piece map.
- The adaptive request pipeline cap now uses measured peer bytes per second. A stray `* 1000` in the denominator had clamped almost every peer to 4 outstanding blocks, which limited uncapped downloads to roughly one pipeline of 16 KiB requests.

### Added

- Bare info-hash and magnet paste: v1 hex/Base32, v2 SHA-256 hex, `1220`-prefixed multihashes, and hybrid magnets. Whitespace and hex case are normalized; conflicting identifiers are rejected. Fetched metadata is verified against every supplied hash and never served.
- HTTPS tracker support remains the production TLS path. BEP 15 UDP tracker announce is available on the bound tunnel, outbound-only, with `uploaded=0` and `port=0`.
- Optional read-only public DHT discovery (BEP 5 `get_peers` with BEP 43 `ro=1`) for an explicitly confirmed public bare hash. It is off by default, refused for private torrents, bound to the validated tunnel, and never announces, serves queries or listens.
- VPN status panel: interface, protocol, routing validation, kill-switch, DNS protection, file payload uploaded, and last successful validation, with verified/blocked/unverified labels.
- Isolated policy-routing tests that reproduce a WireGuard full-tunnel arrangement with a physical default route in the main table, using synthetic addresses, table numbers and marks.
- Dual-stack privacy tests with IPv6 enabled and positive controls for alternative IPv4/IPv6 routes.
- Hash-flow, selection, discovery and tracker-accounting regression suites.
- Pipeline-cap regression covering slow-link, 4 MB/s and uncapped rates. Tracker user-agent on `main` is `BloodSwarm/0.3.0-alpha.2`.
- Benchmark harness now gives the libtorrent reference client the same size-scaled deadline as BloodSwarm. The previous 30 s client cutoff aborted 256 MiB and 1 GiB runs at the 4 MB/s throttle.
- Repository Git identity policy, hooks and CI checks so commits stay under echelong without AI attribution.

### Not included / known gaps

- Live commercial WireGuard policy validation passed on the development machine after the tunnel came up. Public-swarm use over that tunnel remains **UNVERIFIED**.
- Real commercial VPN provider behavior, public swarms and real OS suspend/wake remain **UNVERIFIED**.
- File-manager drag-and-drop remains **BLOCKED** by the Linux host toolkit.
- PEX, LSD, UPnP/NAT-PMP and web seeds remain unimplemented.

## v0.3.0-alpha.1 - 2026-12-30

Performance, download-management and privacy milestone. **Privacy-first. Download-only. Built in Blood.**

### Added

- Detached background worker (`--bloodswarm-worker`, `worker.blood`) with owner-only request/status files, parent-death watchdog, download/metadata/recheck modes, live progress and queue concurrency 1–4.
- Asynchronous, nonblocking concurrent peer connect (`PendingConn`, audited nonblocking sockets), background verification/write pool, and adaptive request pipeline bounded by measured peer throughput.
- Pause/resume/restart with deterministic partial staging and automatic recheck; forced-kill recovery; corrupt staged-piece rejection; stalled-network detection; disk-write failure handling.
- Download management: selective file Include/Skip and priority cycling, queue, Pause/Resume/Stop, Force recheck, Remove (keeps files), Delete downloaded files with confirmation, restart persistence.
- Tunnel policy module (`policy.blood`): genuine tunnel classification, UP/IPv4/full-default-route-or-def1 validation, bind check, per-second runtime revalidation and fail-closed protection loss on TUN down/replacement/route loss.
- Magnet metadata retrieval (`metadata.blood`) using only BEP 10 handshake and `ut_metadata` requests; metadata hash verified, never served; unsupported extensions ignored; private torrents disable discovery.
- Pure v2 (BEP 52) and hybrid v1+v2 parsing/verification; v2 hashing fixed; tracker tier failover; HTTPS tracker path with generated test CA and bound DNS verified; discovery preferences stored separately, default OFF.
- Blood Neon UI 2.0: live progress/speed/current/peak/average, pieces map, files tab, sources/trackers/privacy inspector, VPN page, queue/status indicators, reduced-motion/session-only/concurrency settings, honest discovery labels (`ON (unavailable)`).
- Independent suites expanded to 193 checks (`verify.py` + `testns.py` + `run_verified_download.sh`), controlled benchmark (`benchmark.py`, `run_benchmark.sh`), and >5-minute endurance suite (`endurance.py`, `run_endurance.sh`).
- Policy tests (`policy_tests.blood`) and worker harness (`worker_tests.blood`); CI runs both.
- KDE UI + production worker integration test (`tests/independent/run_ui_worker_test.sh`): 14/14 checks over isolated `tun0`, HTTPS tracker, public TEST-NET-2 fixture addresses and production request policy; live start, pause, resume, completion, SHA-256 and zero payload upload; real KDE screenshots updated in `docs/`.
- Benchmark evidence `docs/benchmark-v0.3.0-alpha.1.json` and `docs/BENCHMARK.md`; endurance evidence `docs/endurance-v0.3.0-alpha.1.json` (36/36 checks, 344.8 s soak); UI integration evidence `docs/ui-worker-v0.3.0-alpha.1.json`; release documentation refreshed.
- Fixed `scripts/update.sh` archive extraction: `install.sh` lives three levels deep inside the release tarball (`root/scripts/install.sh`).

### Fixed

- `engine.check_timeouts` no longer indexes a mutated request vector after a peer timeout (`kill_peer` now deferred to a second pass), preventing a bounds trap under slow/stalled peers.
- Slow-link pipeline growth no longer causes healthy slow peers to exceed the per-request deadline and get disconnected; the soak at 24,000 B/s completes.
- BEP 52 v2 piece-layer hashing and hybrid verification corrected; magnet metadata parsing uses bounded `parse_prefix`.
- Benchmark harness fixes (per-interface seeder binding proxy, seed announce isolation, local upload limit, settle delay, distinct ports).

### Changed

- Package version `0.3.0`; release tag `v0.3.0-alpha.1`; peer-id prefix `-BS0300-`; tracker user-agent `BloodSwarm/0.3.0-alpha.1`.
- UI statistics now show live worker-measured values; synchronous UI-thread download path removed.
- Documentation rewritten for the v0.3 architecture, threat model, protocol matrix and test evidence.

### Not included / known gaps

- Real commercial VPN tunnel, real OS suspend/wake and public swarms are **UNVERIFIED**; evidence uses isolated genuine TUN/TLS/DNS with generated fixtures.
- File-manager drag-and-drop is **BLOCKED** by the Linux host toolkit (no drop event API).
- No DHT/PEX/LSD/UPnP/NAT-PMP/UDP trackers; discovery preferences store intent only. No speed limits. No independent security audit.

## v0.2.0-alpha.1 - 2026-12-30

Strictly download-only release. **Privacy-first. Download-only. Built in Blood.**

### Added

- Download-only production engine (`engine.blood`): policy gate, tracker lifecycle, outbound-only peer connections, adaptive request pipeline 8->64, rarest-first scheduling, peer recovery, timeouts/cancel/endgame cancel, staged exclusive files with `pwrite`/`fsync`/rename, SHA-1 and hybrid v2 Merkle verification, automatic completion and JSON report.
- Tracker client (`tracker.blood`): HTTPS with OpenSSL verification in production, HTTP restricted to the isolated test harness, bound UDP DNS on the selected device, query tail always `uploaded=0` and `port=0`, compact/dict peer parsing.
- Download-only wire sender `peer.send_download_msg` allow-list and `UploadForbidden`; zeroed handshake reserved bits; incoming `REQUEST` refused and counted.
- Native FFI for `creat`, `pwrite`, `fsync`, `ftruncate`, `SO_BINDTODEVICE`, `TCP_SYNCNT` and poll event wrappers.
- Download statistics driven by measured reports: current/peak/average speed, remaining size, ETA, active download sources, file integrity, VPN status, refused requests and payload-sent total.
- Permanent privacy indicator on every screen: `DOWNLOAD ONLY`, `File uploads: Disabled`, `Seeding: Disabled`, `Torrent payload sent: 0 B`.
- Onboarding tagline **Privacy-first. Download-only. Built in Blood.** and transparency note that zero uploads do not make downloads anonymous or untraceable.
- New permanent regression suite `download_only_tests.blood` (5 tests): sender refusal, static scans for upload paths/controls, policy gates and `uploaded=0`.
- Independent verification harness `tests/independent/` with a libtorrent 2.1.3 reference seeder, HTTP tracker, protocol-aware proxy, `REQUEST` injection and tcpdump pcap checks inside an isolated network namespace. Observed `74/74` checks passing (complete, selective, restart, blocked kill-switch cases, packet capture).
- CI job `independent-download-only` running the libtorrent verification and uploading evidence.
- New screenshots `docs/screenshot-local-test.png` and `docs/screenshot-pulse.png`.

### Changed

- Local test now downloads and verifies, probes the test peer with an upload `REQUEST` and requires refusal; it reports measured download speed, refusal count and `payload_sent_bytes=0`.
- Settings, storage and UI remove upload enable, post-download seeding, upload bandwidth settings, upload graph, upload speed column, sharing ratio and Seeding category. Old saved keys are ignored.
- `Start download` is wired to the production engine behind the bound-route policy gate; completion marks Completed and never seeds.
- Documentation rewritten around download-only architecture, threat model, protocol matrix, testing and acceptance evidence.
- Package version `0.2.0`; peer-id prefix `-BS0200-`.

### Not included / known gaps

- No background transfer worker: the UI runs the engine synchronously, so live progress and current speed during a transfer are not shown until completion.
- No asynchronous disk writer or parallel verification pool.
- Production internet transfer over a real VPN tunnel (HTTPS tracker, bound DNS, real throughput) is **UNVERIFIED**; independent evidence uses the isolated test harness's explicit test-only policy.
- Pure v2-only downloads return blocked; magnet metadata exchange, DHT, PEX, UDP trackers, web seeds, selective-file UI, queue/scheduling, rate limits, deletion and drag-and-drop are not implemented.
- No independent security audit.

## v0.1.0-alpha.1 - 2026-12-30

First public prerelease. Alpha: no internet transfer path is enabled.

### Added

- Blood Neon native interface in Blood 0.0.25: left navigation rail, toolbar, live throughput graph, transfer table, collapsible inspector (Overview, Files, Pieces/Pulse, Peers, Trackers, Privacy), route indicator and route panel, onboarding, settings, privacy, magnet paste and magnet review screens, VPN/interface selection and settings persistence.
- First-launch offline onboarding with Add torrent, Choose VPN and Run local test.
- Local test mode: real two-direction 100,000-byte transfer over an isolated `AF_UNIX` socket pair using the peer wire codec and piece verification, for v1 and hybrid v1+v2, with SHA-256 confirmation and temporary-file cleanup.
- Bounded bencode parser and canonical encoder, exact info-dictionary hashing, single/multi-file metainfo parsing, v1/v2/hybrid support, v2 piece layers, Merkle verification, magnet parsing, torrent building and path-safety helpers.
- Peer wire handshake/message codec, bitfield helpers, bounded reads and timeouts.
- Native layer for Linux sockets, TLS via OpenSSL, SHA-1/SHA-256, secure randomness and private filesystem helpers.
- Private XDG settings and library persistence, duplicate detection, session-only mode, history clearing that keeps files, masked tracker display.
- Original faceted ruby-drop icon (SVG master and 16/32/48/128/256 px PNGs), `.desktop` entry, user-local install/update/uninstall scripts, optional default-handler script and desktop launcher installation.
- Unit tests: 23 passing (bencode 9, native 6, metainfo 6, local test 2), documentation, GitHub Actions test workflow and prerelease packaging.

### Not included

- Internet peer connections, HTTPS/HTTP/UDP trackers, magnet metadata exchange, DHT, PEX, public discovery, file selection/priority, rate limits, scheduling, seed limits, torrent creation, drag-and-drop and deletion with confirmation. See `PROTOCOL_MATRIX.md` and `README.md`.
- Independent third-party client interoperability evidence and independent audit.
