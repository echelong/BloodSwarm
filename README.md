# BloodSwarm

**Privacy-first. Download-only. Built in Blood.**

BloodSwarm is an original, local-first KDE BitTorrent desktop client written in Blood 0.0.25. It is designed around an explicit network policy: the app starts offline, internet download requires a user-selected, already-configured VPN tunnel interface, and the engine has no file-upload or seeding path. It is not affiliated with BiglyBT or any other BitTorrent client.

> **Status: alpha prerelease (`v0.2.0-alpha.1`).** This build is a strictly download-only client. The download engine was independently verified against libtorrent 2.1.3 in an isolated network namespace with a protocol-aware proxy and packet capture (`74/74` checks). Internet transfer in the desktop UI was not live-tested over a real VPN tunnel on the development host; see [Independent verification](#independent-verification) and [Current limitations](#current-limitations).

![BloodSwarm after a Local test, showing the permanent DOWNLOAD ONLY indicator, measured download statistics and verified piece map](docs/screenshot-local-test.png)

*Actual headless render of the installed build after **Run local test** using freshly generated synthetic data (100,000 bytes, 7 pieces, v1). The permanent indicator shows measured values and the transfer is marked Completed; no upload graph, upload column or sharing ratio exists.*

![BloodSwarm Pieces (Pulse) view](docs/screenshot-pulse.png)

## Download-only guarantee

- **No upload code path.** The production engine only sends `INTERESTED`, `NOT_INTERESTED`, `REQUEST` and `CANCEL`. `peer.blood` exports an allow-listed sender (`send_download_msg`) that returns `UploadForbidden` for `PIECE`, `HAVE`, `BITFIELD`, `EXTENDED`, `CHOKE` and `UNCHOKE`. The old generic sender is not used by the engine.
- **Never seeds, during or after.** The engine never listens or accepts incoming connections. When a peer sends `REQUEST`, the engine counts it as refused and ignores it, even for pieces already downloaded. Handshake reserved bits are zero, so no extension protocol is offered.
- **No switches.** Settings, CLI arguments, session state and saved files contain no upload, seeding, sharing-ratio or upload-bandwidth option. Old settings keys are ignored on load. The download engine has no upload limit because it has no uploader.
- **Honest tracker reports.** Tracker announces always send `uploaded=0` and `port=0`; the completion announce sends `event=completed` with `uploaded=0`.
- **Automatic completion.** After all selected pieces verify, staged files are flushed (`fsync`) and renamed into place, peers get `NOT_INTERESTED` and are closed, network activity stops, the job becomes **Completed**, and the tracker completion announce is sent. Nothing serves on restart.
- **No listener.** There is no incoming peer listener, no DHT, PEX, LAN discovery, UPnP, NAT-PMP, web seed or magnet metadata fetch.
- **Privacy preserved.** HTTPS trackers are required in production. Sockets bind to the chosen tunnel interface (`SO_BINDTODEVICE`) and local address before use; the default-route interface and loopback are refused before DNS or sockets. DNS uses a bound UDP socket to the configured resolver. The HTTP tracker and private-address test policy exists only in the isolated verification harness and cannot be enabled from the UI or saved settings.
- **Zero uploads is not anonymity.** Peers and trackers can still see the address you connect from. A VPN changes that address; it cannot guarantee anonymity or make a download untraceable.

## Independent verification

`tests/independent/run_verified_download.sh` runs `tests/independent/verify.py` inside a fresh `unshare -rn` network namespace with one `dummy0` interface and no default route. An unmodified **libtorrent 2.1.3** client acts as the reference seeder on `10.99.0.2:6881`; a Python HTTP tracker runs on `10.99.0.3`; a protocol-aware TCP proxy on `10.99.0.4` records every peer-wire message in both directions and injects a `REQUEST` for piece 0; `tcpdump` captures all traffic on `any` (local traffic traverses loopback) and a pcap parser audits flows. libtorrent is a test dependency only and is not linked into BloodSwarm.

Observed on the development machine (`/tmp/bs-indep-3`): **74 checks, 74 passed, 0 failed.** Fixture: 3 files in 2 directories (`alpha.bin` 1,245,000 B, `nested/beta.bin` 2,100,000 B, `gamma.bin` 640,000 B; total 3,985,000 B, 122 pieces of 32 KiB, v1).

| Scenario | Result |
|---|---|
| Complete download | 122/122 pieces verified, 3,985,000 bytes written, all three SHA-256 values match. 1 peer source, 350 ms, peak/average 11,385,714 B/s. `payload_sent_bytes=0`, `piece_msgs_sent=0`, `refused_requests=1`, `listening_sockets=0`. |
| Proxy observation (client to seeder) | Only `INTERESTED` (1), `REQUEST` (244) and `NOT_INTERESTED` (1). Forbidden message IDs: 0. `PIECE` payload bytes from BloodSwarm: 0. Payload bytes outside request/cancel control fields: 0. Injected `REQUEST` for piece 0 was refused. |
| Seeder observation | libtorrent `total_payload_upload` increased by 3,985,000 bytes (server sending to client). The seeder received 0 file bytes. |
| Tracker announces | `started`: `uploaded=0 downloaded=0 left=3985000 port=0`; `completed`: `uploaded=0 downloaded=3985000 left=0 port=0`. |
| Selective download (files 0 and 2) | 58/58 selected pieces verified; `alpha.bin` and `gamma.bin` match SHA-256; `beta.bin` absent; report `selective=true`. |
| Restart behavior | Second run against the same destination refused to overwrite before contacting a peer (`destination file already exists: alpha.bin`). 0 peer connections, 0 pieces sent, files unchanged. No listener exists to serve them. |
| Kill-switch gates | Default-route interface refused (`selected interface carries the default route; kill-switch refuses it`); no interface refused (`no bound interface selected; download blocked`); loopback refused (`loopback is not a VPN tunnel`); bind failure blocked before tracker contact. Tracker and peer received no traffic in blocked modes. |
| Packet capture | Packets captured on `any`; inbound SYN to BloodSwarm: 0; UDP/DNS packets from BloodSwarm in isolated test: 0; client-to-server payload bytes match the proxy count. |

The same tests are wired into GitHub Actions (`blood-tests` plus `independent-download-only`). See [TESTING.md](TESTING.md).

## What works in this build

- **Download-only engine** (`engine.blood`): policy gate, tracker client (`tracker.blood`, HTTPS in production, HTTP allowed only in the test harness), outbound-only peer connections, adaptive request pipeline 8->64, rarest-first piece selection, multiple candidate peers and recovery from slow or disconnected peers, cancellation and endgame cancels, staged exclusive files written with `pwrite`, `ftruncate` and `fsync` then renamed into place, SHA-1 (and v2 SHA-256 Merkle for hybrid) verification, refusal of incoming `REQUEST`, clean completion and JSON report.
- **Local test**: BloodSwarm downloads a freshly generated 100,000-byte file from a first-party test peer over a private `AF_UNIX` socket pair, verifies it, injects a peer upload request and confirms it is refused. Temporary destination is cleaned up. v1 and hybrid v1+v2 pass.
- **Blood Neon interface**: native setup, left rail with the permanent indicator (`DOWNLOAD ONLY`, `File uploads: Disabled`, `Seeding: Disabled`, `Torrent payload sent: 0 B`), download statistics card with measured current/peak/average speed, remaining size, ETA, sources, file integrity and VPN status, table with a download-speed column, inspector (Overview, Files, Pieces/Pulse, Peers -> Download sources, Trackers, Privacy), route/VPN selector, settings, privacy page, magnet review and onboarding `Privacy-first. Download-only. Built in Blood.`
- **Statistics are measured**: speeds, bytes, elapsed time, source and refused-request counts come from the engine/local-test report; the payload-sent total sums engine-reported `payload_sent_bytes` (0). Idle current speed is 0 B/s.
- **.torrent import** via native picker (`kdialog`), command-line/Open With arguments, bounded bencode/metainfo parsing, v1/v2/hybrid metadata, duplicate detection, magnet parsing with masked tracker review, private XDG state, session-only mode, history clearing that keeps files.
- **Build and install**: user-local installer/update/uninstall scripts, desktop entry, icons, launcher on the KDE desktop, release tarball with SHA-256.

## Current limitations

These required capabilities are **not implemented or not fully verified** in this prerelease:

- **Synchronous UI transfer.** `Start download` runs the engine synchronously on the UI thread. A transfer blocks repainting until it finishes; there is no live progress bar or background worker, and current speed is 0 B/s while the app is idle. Peak and average speed are measured from the completed transfer. This is not the full performance target.
- **No asynchronous disk writer or parallel verification pool.** Disk writes and hash verification run inline in the engine loop (staged `pwrite` + `fsync`). Adaptive pipelining, rarest-first and peer recovery are implemented, but the engine is single-threaded.
- **Production VPN transfer not live-tested.** No real VPN tunnel or second route exists on the development host. The complete/selective/kill-switch evidence uses the isolated test harness's explicit test-only policy (private addresses, HTTP tracker). The HTTPS tracker client, production bound-DNS path and real tunnel throughput are **UNVERIFIED** end-to-end. The policy gate (default route, loopback, missing interface, bind failure) is verified in the isolated namespace.
- **Pure v2-only torrents** return a blocked error; v1 and hybrid v1+v2 download. No magnet metadata exchange (BEP 9), no DHT, PEX, UDP trackers, web seeds, UPnP, NAT-PMP or LAN discovery.
- **Selective files** are supported by the engine and proven in the harness, but the desktop UI currently starts all non-pad files; there is no file-selection UI. No queue ordering/concurrency, rate limits, scheduling, deletion, or torrent creation UI. No tag editing, search/sort.
- **Drag-and-drop** is not implemented; the native picker and CLI paths exist. High-DPI, reduced motion, full keyboard navigation and 1024x700 live interaction were not exhaustively verified.
- Do not treat this alpha as anonymous. No independent security audit has been done.

See [THREAT_MODEL.md](THREAT_MODEL.md), [ARCHITECTURE.md](ARCHITECTURE.md), [PROTOCOL_MATRIX.md](PROTOCOL_MATRIX.md) and [TESTING.md](TESTING.md).

## Install on Fedora 45 (KDE Plasma Wayland)

The release archive contains the binary, launcher template, icons, runtime library, installer scripts and documentation. Run as your normal user; no root is needed:

```sh
tar -xzf bloodswarm-0.2.0-alpha.1-linux-x86_64.tar.gz
cd bloodswarm-0.2.0-alpha.1-linux-x86_64
sh scripts/install.sh
```

The installer puts files only under your user account:

- `~/.local/bin/bloodswarm`
- `~/.local/lib/libwgpu_native.so` (resolved by the binary's `$ORIGIN/../lib` runpath)
- `~/.local/share/applications/bloodswarm.desktop`
- `~/.local/share/icons/hicolor/{16x16,32x32,48x48,128x128,256x256}/apps/bloodswarm.png` and `scalable/apps/bloodswarm.svg`
- one launcher at the folder reported by `xdg-user-dir DESKTOP` (for example `~/Desktop/bloodswarm.desktop`), marked executable and, when GVfs metadata is available, `metadata::trusted=true`

The installer registers support for `application/x-bittorrent` and `x-scheme-handler/magnet` and **keeps your existing default handlers**. It refreshes the desktop database and writes the previous defaults back if the cache refresh changed fallback order. Run `scripts/make-default.sh` only if you explicitly want BloodSwarm to become the default handler. No autostart entry is created.

Runtime requirements (Fedora package names): `glibc`, `openssl-libs`, `freetype`, `harfbuzz`, `fontconfig`, `libxkbcommon`, `libxcb`, `wayland-libs-client`, `vulkan-loader`, a working Vulkan driver such as `mesa-vulkan-drivers` or the NVIDIA driver, `iproute` and `kdialog`. `libwgpu_native.so` is bundled.

### Run the local test

Start BloodSwarm from the desktop launcher or `~/.local/bin/bloodswarm`. The first screen is offline and advertises **Privacy-first. Download-only. Built in Blood.** Press **Run local test**. BloodSwarm downloads and verifies the generated file, refuses the test peer's upload request, adds a **Local test** entry marked `Completed (local test)`, and shows measured peak/average speed and `Torrent payload sent: 0 B`. Press **Choose VPN** to inspect interfaces; a normal default-route interface is refused with an explanation.

## Build from source

The compiler version is pinned in `package.blood` (`toolchain: "0.0.25"`, package version `0.2.0`), and `package.lock` pins the Blood UI dependencies. Install Blood 0.0.25 and Clang/Lld 16 or newer. Building the native UI needs the Fedora development headers for Wayland, XCB, xkbcommon, FreeType, HarfBuzz, Fontconfig and OpenSSL, plus `wgpu-native` v29 headers and library.

This repository was developed on Fedora 45 with system headers kept untouched: `tools/wgpu-cc` adds a project-local `wgpu-native` library and rpath, and `tools/blood-ns.sh` runs the compiler in a private user mount namespace with project-local headers under `.native/`. `.native/` is not committed. A plain build on a machine where those headers are installed system-wide is:

```sh
BLOODSWARM_RELEASE_RPATH=1 BLOOD_CC=tools/wgpu-cc blood build -o bloodswarm
blood test bencode_tests.blood
blood test native_tests.blood
blood test metainfo_tests.blood
blood test localtest_tests.blood
blood test download_only_tests.blood
blood test engine_ref_tests.blood
```

Independent verification (needs `unshare`, `tcpdump`, `iproute2` and libtorrent in a test-only virtualenv):

```sh
python3.12 -m venv /tmp/refclient-venv
/tmp/refclient-venv/bin/pip install libtorrent
BS_EVIDENCE_DIR=/tmp/bloodswarm-independent-evidence tests/independent/run_verified_download.sh
```

For development-only screenshots and fixtures the app accepts test environment variables (`BLOODSWARM_SCENARIO=local|local-hybrid`, `BLOODSWARM_TAB=0..5`, `BLOODSWARM_WINDOW=WxH`, `BLOODSWARM_INSPECTOR=closed`). They do not start outside network traffic and do not enable upload or seeding.

## Upgrade and removal

- Upgrade: `sh scripts/update.sh bloodswarm-<newer>-linux-x86_64.tar.gz`, or extract a newer release and run its `scripts/install.sh`. Settings, library state and downloads are kept.
- Remove: `sh scripts/uninstall.sh` (or from an extracted release). It removes the binary, library, desktop entry, launcher, icons and only BloodSwarm's own MIME association lines. Downloads, settings and library state are kept. Add `--purge` to remove BloodSwarm settings and state as well; downloads are still not deleted.
- Session-only mode and clear-history never delete downloaded files. Deletion of downloaded data is not implemented.

## Tests

`29/29` first-party Blood tests pass on the development machine: bencode 9, native 6, metainfo 6, local test 2, download-only regression 5, engine harness 1. The independent verification suite adds `74/74` checks against libtorrent, the proxy and `tcpdump`. See [TESTING.md](TESTING.md) and [CHANGELOG.md](CHANGELOG.md). GitHub Actions runs the Blood suites and the independent job; CI is not a substitute for hardware and desktop verification.

## License

BloodSwarm original code and assets are licensed under GPL-3.0-or-later. See [LICENSE](LICENSE). Third-party components and their compatible licenses are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
