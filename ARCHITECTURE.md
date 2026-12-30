# Architecture

BloodSwarm is one native process written in Blood 0.0.25. It has no Electron, web view, browser engine, libtorrent, external torrent daemon or second-language application layer.

## Source layout

| File | Role | State |
|---|---|---|
| `main.blood` | Single-window Blood Neon UI (`ui.app.run`), state machine, screens, settings/library actions, route/VPN selection, CLI/URI argument handling, test environment hooks | Working; local test verified in the installed app |
| `localtest.blood` | Isolated local test: builds a random torrent, runs a Blood test peer thread over `socketpair(AF_UNIX)`, transfers both directions with the real peer codec and piece verification, commits to a private temporary directory, compares SHA-256, cleans up | Working; unit tests and installed-app run pass |
| `metainfo.blood` | Bounded metainfo/magnet parser, exact info-dictionary hashing, v1/v2/hybrid handling, v2 piece layers, Merkle and piece verification, torrent builder, path-safety helpers | Working; 6 tests pass |
| `bencode.blood` | Bounded bencode parser and canonical encoder, raw binary values and dictionary builders | Working; 9 tests pass |
| `peer.blood` | BitTorrent peer wire handshake and message codec, bitfield helpers, bounded timeout reads, request/piece codec | Working codec; used by local test; no swarm scheduler |
| `native.blood` | Narrow FFI declarations and helpers: sockets, bind/connect/listen/accept/poll, TLS (OpenSSL), SHA-1/SHA-256, `getrandom`, private filesystem operations, `SockAddr` layout | Working; 6 tests pass |
| `storage.blood` | XDG paths, settings load/save (`0600`), private torrent store, library index, bounded reads, clear-history helpers | Working; persistence observed |
| `localtest_tests.blood`, `metainfo_tests.blood`, `native_tests.blood`, `bencode_tests.blood` | First-party Blood tests | 23 passing |

`package.blood` declares capabilities (`.Env`, `.Fs`, `.Stdio`, `.Process`, `.Net`, `.Clock`, `.Random`, `.Scheduler`), the pinned Blood toolchain, UI dependencies and the exact FFI symbol allow-list. `package.lock` pins dependency commits and hashes.

## Runtime model

- UI state lives in one `State` value owned by `ui.app.run`. Camera-free immediate-mode drawing builds the Blood Neon layout; messages update state.
- Network and disk work that can block is kept off the paint path. The local test runs synchronously from the user action in this prerelease and completes in well under a second; the test peer runs on a `std.sys.Thread`.
- The process needs no service, daemon or autostart. Closing the window or quitting ends the process; no listener is left behind. Internet sockets are never opened.
- The app uses the default system services provided in `main`: window host, Linux network/FFI layer, crypto layer, filesystem, environment, process and live threads.

## Network policy architecture (current)

There is one route state in `State`: Offline, Blocked, Bound or Local test. Selecting an interface validates it on the spot:

1. Reject loopback.
2. Reject the interface that carries the IPv4 default route (`/proc/net/route`).
3. Require an IPv4 address from `ip -4 -o addr show dev <iface>`; IPv6 is blocked because it cannot be confined.
4. Create a real TCP socket, bind it to the interface address, read back `getsockname`, compare, then close it.

If any step fails, the route becomes Blocked with the reason and recovery text. The app never falls back to the default route. Internet transfer jobs remain stopped regardless of route because the internet engine is not part of this prerelease.

## Native dependencies

- **Linux libc**: sockets, `poll`, `getrandom`, filesystem metadata operations, interfaces.
- **OpenSSL**: SHA-1 and SHA-256 for metainfo and piece verification, `RAND_bytes`, and the declared TLS client API for a future verified-HTTPS tracker path. The app does not use experimental Blood crypto/TLS for transfers.
- **wgpu-native v29 + Vulkan + Wayland/XCB + FreeType/HarfBuzz/Fontconfig**: Blood's native UI renderer and text shaping. `libwgpu_native.so` is bundled in releases beside the binary's runpath.
- **`ip` (iproute2)** and **`kdialog`**: process-level helpers for interface listing and the native file picker. Arguments are passed without a shell.

## Not built yet

Trackers (HTTPS with explicit HTTP/UDP opt-ins), tracker tiers and backoff, peer connection manager and scheduler, magnet metadata exchange, DHT, PEX, BEP 27 private enforcement across peer sets, file selection and priorities, rate limits, scheduling, seed limits, torrent creation UI, download staging/commit and deletion flows, drag-and-drop, and tunnel-loss watchers. The protocol matrix tracks each item.
