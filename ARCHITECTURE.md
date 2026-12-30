# Architecture

BloodSwarm is one native process written in Blood 0.0.25. It has no Electron, web view, browser engine, libtorrent, external torrent daemon or second-language application layer. libtorrent is used only by the test harness as an independent reference seeder.

## Source layout

| File | Role | State |
|---|---|---|
| `main.blood` | Single-window Blood Neon UI (`ui.app.run`), state, screens, settings/library actions, route/VPN selection, CLI/URI argument handling, synchronous `Start download` bridge to the engine, test environment hooks | Working; local test and headless renders pass |
| `engine.blood` | Download-only BitTorrent engine: policy gate, tracker announce lifecycle, outbound peer connections, adaptive pipeline, rarest-first scheduling, peer recovery/endgame cancel, staged `pwrite`/`fsync`/rename commits, piece verification, incoming `REQUEST` refusal, completion and JSON report | Working; independent libtorrent verification 74/74 |
| `tracker.blood` | Tracker URL parsing/query building (always `uploaded=0`, `port=0`), HTTP test-mode client, HTTPS client via OpenSSL with certificate/hostname verification, bound UDP DNS in production | Checks; HTTP exercised in isolated harness; HTTPS live path UNVERIFIED |
| `peer.blood` | Handshake and message codec with zeroed reserved bits, bounded reads, bitfield helpers, **download-only sender allow-list** (`send_download_msg`) and `UploadForbidden` | Working; unit/static/proxy verified |
| `native.blood` | Narrow FFI: sockets, bind/connect/poll, TLS (OpenSSL), SHA-1/SHA-256, `getrandom`, file creation/write/fsync/ftruncate, `SO_BINDTODEVICE`, `TCP_SYNCNT`, interface listing | Working; 6 tests pass |
| `metainfo.blood` | Bounded metainfo/magnet parser, exact info-dictionary hashing, v1/v2/hybrid handling, v2 piece layers, Merkle and piece verification, torrent builder, path-safety helpers | Working; 6 tests pass |
| `bencode.blood` | Bounded bencode parser and canonical encoder | Working; 9 tests pass |
| `storage.blood` | XDG paths, settings load/save (`0600`), private torrent store, library index, clear-history helpers. Settings hold destination, interface, session-only and notification flags only; no upload/seed fields | Working |
| `localtest.blood` | Isolated first-party test: generated file/torrent, test peer on `socketpair(AF_UNIX)`, download verified, peer upload `REQUEST` refused, temporary destination cleaned up | Working; 2 tests pass |
| `download_only_tests.blood` | Permanent regression tests: sender allow-list refusal, static scan of `engine.blood`/`main.blood`/`storage.blood` for upload paths and controls, presence of the permanent indicator, policy gates, tracker `uploaded=0` | 5/5 pass |
| `engine_ref_tests.blood` | Environment-driven harness used by the independent verifier (complete, selective, restart, blocked policy modes); no-op when unset | Checks; 1/1 |
| `tests/independent/` | libtorrent seeder + HTTP tracker + protocol-aware proxy + tcpdump pcap parser + runner | 74/74 checks pass |

`package.blood` declares capabilities (`.Env`, `.Fs`, `.Stdio`, `.Process`, `.Net`, `.Clock`, `.Random`, `.Scheduler`), the pinned Blood toolchain, UI dependencies and the exact FFI symbol allow-list. `package.lock` pins dependency hashes.

## Download-only enforcement (defense in depth)

1. **No upload capability in the wire sender.** The only peer-wire send function allowed in production is `peer.send_download_msg`. It permits only `INTERESTED`, `NOT_INTERESTED`, `REQUEST` and `CANCEL`, validates their framing, and returns `UploadForbidden` for `PIECE`, `HAVE`, `BITFIELD`, `EXTENDED`, `CHOKE` and `UNCHOKE`. The engine cannot build or send a piece message.
2. **No listening.** The engine never calls `listen` or `accept`. Sockets are outbound only. Handshake reserved bits are zero, so BEP 10/BEP 52 extensions are not offered.
3. **Incoming requests refused.** If a peer sends `REQUEST`, the engine increments `refused_requests` and ignores it, regardless of whether the piece is already on disk. Incoming `EXTENDED` messages are ignored.
4. **No configuration surface.** Settings, CLI handling and saved sessions have no upload, seeding, ratio or upload-limit option. Legacy keys are ignored on load. The UI has no upload toggle, upload graph, upload column, ratio column or seeding section. `download_only_tests.blood` statically fails if `ToggleUpload`, `ToggleSeed`, `upload_enabled`, `seed_after_download`, `build_piece`, `send_msg(`, `listen_fd` or `accept_fd` reappear in the scanned production files.
5. **Honest tracker protocol.** Query tails always include `uploaded=0`; announces use `port=0`; the completion announce includes `event=completed` with `uploaded=0`.
6. **Completion is terminal.** After every selected piece verifies and staged files are finalized, the engine sends `NOT_INTERESTED`, closes peers, stops all activity, writes the Completed report and does not reopen anything. On restart, library entries are stopped; the engine refuses to overwrite existing destination files before any peer contact, and there is no listener that could serve them.
7. **Regression proof.** Unit tests cover sender refusal; static scans guard the source; the independent harness observes every client frame through a proxy and packet capture and requires zero client `PIECE`/`HAVE`/`BITFIELD` frames and zero outgoing payload bytes outside request/cancel control fields.

## Network policy and route model

There is one route state in `State`: Offline, Blocked, Bound or Local test. Selecting an interface validates it on the spot:

1. Reject loopback.
2. Reject the interface that carries the IPv4 default route (`/proc/net/route`).
3. Require an IPv4 address from `ip -4 -o addr show dev <iface>`; IPv6 is refused.
4. Create a real TCP socket, bind it to the interface address, read back `getsockname`, compare, then close it.

The engine applies the same policy before DNS or any socket: `device` must be present, non-loopback and must not carry the default route; production rejects private/loopback endpoints; the HTTP tracker is refused unless the explicit `test_mode` policy (only reachable from the independent harness environment variables, not from UI/settings/CLI) sets `allow_http` and `allow_private`. Sockets set `SO_BINDTODEVICE`, bind the selected local address, use `TCP_SYNCNT=3` and `TCP_NODELAY`. Production DNS sends a UDP query from a socket bound to the device to the resolver in `/etc/resolv.conf`; the test harness maps the fixture hostname through `getent` to keep the namespace self-contained. Redirects are not followed.

If any check fails, the job stops as Blocked and no tracker or peer is contacted. The app never falls back to the default route.

## Download engine flow

1. Parse stored `.torrent` metadata (bounded), map selected files to piece indices, validate paths, refuse existing destination files.
2. Create a private staging directory `<destination>/.bloodswarm-staging-<rand>` and exclusive staged files; pre-size with `ftruncate`.
3. Resolve/announce to trackers (started event, `uploaded=0`, `port=0`); collect compact/dict peers; reject unusable endpoints.
4. Connect outbound to candidate peers; handshake; send `INTERESTED`; read `BITFIELD`/`HAVE`.
5. Request rarest pieces with an adaptive pipeline (8 in flight, growing to 64), cancel/re-request on timeout, recover from failed peers, use endgame cancels, verify every piece by v1 SHA-1 and (for hybrid) v2 SHA-256 Merkle root, write verified pieces with `pwrite`.
6. On completion: `fsync`, rename staged files to final paths, remove staging, send `NOT_INTERESTED`, close peers, announce completed (`uploaded=0`), emit report with `payload_sent_bytes=0`, `piece_msgs_sent=0`, `listening_sockets=0`, then stop.
7. On failure: close peers, clean staging, report the reason.

## UI statistics

The dashboard card, table column, inspector and permanent rail indicator read fields copied from the measured `LocalTestResult` or `engine.Report`. Current speed is 0 when idle/completed; peak and average speed come from measured elapsed bytes; remaining size and integrity come from verified/total pieces; sources and refused requests are engine counts; `Torrent payload sent` is the sum of measured `payload_sent_bytes` (verified 0). Nothing in the indicator is a hardcoded progress claim.

## Runtime model and known gaps

- UI state lives in one `State` owned by `ui.app.run`; drawing is immediate-mode.
- `Start download` calls the engine synchronously on the UI thread. This is a known performance/UX gap: no background worker, live progress or animated throughput history. The engine itself is single-threaded, with inline disk writes and verification; there is no async disk writer or parallel verification pool. The local test peer runs on a `std.sys.Thread`.
- Closing the window ends the process; no service, daemon, tray or autostart exists.
- The process provides window host, Linux network/FFI, crypto, filesystem, environment, process and live threads plus `std.sys.Clock.Live`.

## Native dependencies

- **Linux libc**: sockets, `poll`, `getrandom`, filesystem metadata operations, interfaces.
- **OpenSSL**: SHA-1 and SHA-256 verification, `RAND_bytes`, TLS client for HTTPS trackers with default trust paths and hostname verification.
- **wgpu-native v29 + Vulkan + Wayland/XCB + FreeType/HarfBuzz/Fontconfig**: Blood's native UI renderer and text shaping. `libwgpu_native.so` is bundled in releases.
- **`ip` (iproute2)** and **`kdialog`**: process-level helpers for interface listing and file picker; arguments passed without a shell.

## Not built yet

Background transfer worker with live progress, asynchronous disk pipeline/parallel verification, real-tunnel production hardening and live test, pure v2-only download, magnet metadata exchange (BEP 9), DHT, PEX, UDP trackers, tracker tiers/backoff, BEP 27 peer-set enforcement, file-selection UI, queue/concurrency/scheduling, rate limits, deletion flows, torrent creation UI, drag-and-drop and tunnel-loss watchers.
