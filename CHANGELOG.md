# Changelog

All notable changes to BloodSwarm are documented here. The project uses a `vMAJOR.MINOR.PATCH` scheme; prereleases carry an `-alpha.N` suffix.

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
