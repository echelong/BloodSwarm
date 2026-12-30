# BloodSwarm

BloodSwarm is an original, local-first KDE BitTorrent desktop client written in Blood 0.0.25. It is designed around an explicit network policy: the app starts offline, and internet transfer requires a user-selected, already-configured VPN tunnel interface. It is not affiliated with BiglyBT or any other BitTorrent client.

> **Status: alpha prerelease (`v0.1.0-alpha.1`).** This build is a working local-first vertical slice, not a finished internet BitTorrent client. Verified downloads and uploads run in **Local test** mode only. Internet peers, trackers, magnet metadata retrieval, DHT, PEX and public discovery are **not enabled** in this build and no internet transfer is attempted. See [Limitations](#current-limitations) and [PROTOCOL_MATRIX.md](PROTOCOL_MATRIX.md).

![BloodSwarm after a Local test, showing the verified piece map](docs/screenshot-local-test.png)

*Actual screenshot of BloodSwarm after **Run local test** using freshly generated synthetic data (100,000 bytes, 7 pieces, v1). No personal paths or torrents appear.*

## Privacy statement

Peers and trackers can see the address you connect from. A VPN can change that address. It cannot guarantee anonymity.

BloodSwarm treats this as a policy rule, not a slogan:

- First launch is offline. The first screen offers **Add torrent**, **Choose VPN** and **Run local test**, and the library can be reviewed offline.
- A VPN interface binding is not proof of the public exit address. The route panel says so and reports only what was actually validated (kernel bind and local address read-back).
- The default-route interface is refused. BloodSwarm never silently falls back to the default route, never sends BitTorrent traffic over Tor, and never installs, buys or reconfigures a VPN.
- Local test mode is separate: it uses a private `AF_UNIX` socket pair, a generated file, a dedicated temporary directory, the real peer wire codec and piece verification, and it cleans up after itself. It never joins or announces to a public swarm and needs no VPN.
- Trackers are shown with query secrets masked. Peer addresses are masked. No telemetry, analytics, crash uploads, remote APIs, auto-updates, web seeds, LAN discovery, UPnP, NAT-PMP or public IP lookup are present.
- Local state is stored under XDG directories with owner-only permissions (`0600` files, `0700` directories). Session-only mode avoids persistent torrent history.

## What works in this build

- Native Blood Neon interface: dark theme, left navigation rail, toolbar, live throughput graph, transfer table, collapsible lower inspector (Overview, Files, Pieces/Pulse, Peers, Trackers, Privacy), interactive route indicator and blocked-route explanation.
- **Run local test**: a real two-direction transfer between BloodSwarm and a first-party Blood test peer over a private socket pair. The test generates random bytes, builds a torrent (v1 or hybrid v1+v2), transfers 100,000 bytes in seven 16 KiB pieces in both directions, verifies every piece with SHA-1/SHA-256 Merkle rules, re-reads the committed file and compares SHA-256, then removes the temporary destination. In the installed app, this has been observed to complete and to show `Completed (local test)` with seven verified pieces.
- **.torrent import** via the native file picker (`kdialog`), command-line/Open With arguments, and drag of a file path into the command line. Bounded bencode parser, exact info-dictionary hashing, single- and multi-file layouts, v1, v2 and hybrid parsing, v2 piece layers and Merkle verification. Duplicate torrents are detected by info hash.
- **Magnet links** by deliberate paste or `magnet:` URI argument. Parsing supports `btih` hex/base32, `btmh` (1220) and `dn`; a review dialog lists proposed trackers with secrets masked and states that no network activity starts. Confirming adds an offline library entry only.
- **Library state**: settings and an index of imported torrents are stored privately and restored on relaunch as stopped entries. Removed entries keep downloaded files. Clearing history keeps files and settings.
- **Route/VPN page**: lists non-loopback interfaces from `ip -o link show up`, refuses the default-route interface and interfaces with no IPv4 address, and validates a candidate by binding a real TCP socket and reading the bound address back. If no valid tunnel is selected, the route is Offline or Blocked with the reason and recovery step.
- Pause, resume, force recheck and remove controls update library state and run policy checks before resume. Internet transfer itself is disabled, so resume cannot start network traffic.
- Session-only mode, upload and post-download seeding switches (defaults off), settings persistence, and a clear-history action.

## Current limitations

These required capabilities are **not implemented or not verified** in this prerelease:

- No internet peer connections, no tracker announces (HTTPS/HTTP/UDP), no magnet metadata exchange, no DHT, no PEX, no public discovery.
- No file selection/skip/priority, tags editing, search/sort, queue ordering/concurrency, per-transfer or global rate limits, scheduling, seed time/ratio limits, or torrent creation from local data.
- Drag-and-drop and desktop Open With integration are wired at the command-line and MIME level, but drag-and-drop has not been implemented or tested. The native picker is present but was not exercised end-to-end in the build sandbox.
- Only Linux x86_64 on Fedora 45 with KDE Plasma Wayland was targeted. No independent third-party BitTorrent client or reference engine has been run against this build; all transfer evidence is from Blood unit tests, the first-party test peer and the in-app local test.
- No independent security audit. High-DPI, reduced-motion, full keyboard navigation/focus and 1024x700 layout were not exhaustively verified.
- Do not use this prerelease for public swarm traffic. It cannot make that traffic.

See [THREAT_MODEL.md](THREAT_MODEL.md), [ARCHITECTURE.md](ARCHITECTURE.md), [PROTOCOL_MATRIX.md](PROTOCOL_MATRIX.md) and [TESTING.md](TESTING.md) for the details behind these statements.

## Install on Fedora 45 (KDE Plasma Wayland)

The release archive contains the binary, launcher template, icons, runtime library, installer scripts and documentation. Run as your normal user; no root is needed:

```sh
tar -xzf bloodswarm-0.1.0-alpha.1-linux-x86_64.tar.gz
cd bloodswarm-0.1.0-alpha.1-linux-x86_64
sh scripts/install.sh
```

The installer puts files only under your user account:

- `~/.local/bin/bloodswarm`
- `~/.local/lib/libwgpu_native.so` (resolved by the binary's `$ORIGIN/../lib` runpath)
- `~/.local/share/applications/bloodswarm.desktop`
- `~/.local/share/icons/hicolor/{16x16,32x32,48x48,128x128,256x256}/apps/bloodswarm.png` and `scalable/apps/bloodswarm.svg`
- one launcher at the folder reported by `xdg-user-dir DESKTOP` (for example `~/Desktop/bloodswarm.desktop`), marked executable and, when GVfs metadata is available, `metadata::trusted=true`

The installer registers support for `application/x-bittorrent` and `x-scheme-handler/magnet` and **keeps your existing default handlers**. It refreshes the desktop database and writes the previous defaults back if the cache refresh changed fallback order. Run `scripts/make-default.sh` only if you explicitly want BloodSwarm to become the default handler. No autostart entry is created.

Runtime requirements (Fedora package names): `glibc`, `openssl-libs`, `freetype`, `harfbuzz`, `fontconfig`, `libxkbcommon`, `libxcb`, `wayland-libs-client`, `vulkan-loader`, a working Vulkan driver such as `mesa-vulkan-drivers` or the NVIDIA driver, `iproute` (for interface listing) and `kdialog` (for the file picker). `libwgpu_native.so` is bundled.

### Run the local test

Start BloodSwarm from the desktop launcher or `~/.local/bin/bloodswarm`. The first screen is offline. Press **Run local test**. BloodSwarm runs the isolated two-way transfer and adds a **Local test** entry with a Pulse piece map, then returns to idle with the route showing **Local test**. Press **Choose VPN** to inspect interfaces; a normal default-route interface is refused with an explanation.

## Build from source

The compiler version is pinned in `package.blood` (`toolchain: "0.0.25"`), and `package.lock` pins the Blood UI dependencies. Install Blood 0.0.25 and Clang/Lld 16 or newer. Building the native UI needs the Fedora development headers for Wayland, XCB, xkbcommon, FreeType, HarfBuzz, Fontconfig and OpenSSL, plus `wgpu-native` v29 headers and library.

This repository was developed on Fedora 45 with system headers kept untouched: `tools/wgpu-cc` adds a project-local `wgpu-native` library and rpath, and `tools/blood-ns.sh` runs the compiler in a private user mount namespace with project-local headers under `.native/`. `.native/` is not committed. A plain build on a machine where those headers are installed system-wide is:

```sh
BLOODSWARM_RELEASE_RPATH=1 BLOOD_CC=tools/wgpu-cc blood build -o bloodswarm
blood test bencode_tests.blood
blood test native_tests.blood
blood test metainfo_tests.blood
blood test localtest_tests.blood
```

For development-only screenshots and fixtures the app accepts test environment variables (`BLOODSWARM_SCENARIO=local|local-hybrid`, `BLOODSWARM_TAB=0..5`, `BLOODSWARM_SCREEN=route|vpn|settings|privacy|magnet`, `BLOODSWARM_WINDOW=WxH`, `BLOODSWARM_INSPECTOR=closed`). They do not start network traffic.

## Upgrade and removal

- Upgrade: `sh scripts/update.sh bloodswarm-<newer>-linux-x86_64.tar.gz`, or extract a newer release and run its `scripts/install.sh`. Settings, library state and downloads are kept.
- Remove: `sh scripts/uninstall.sh` (or from an extracted release). It removes the binary, library, desktop entry, launcher, icons and only BloodSwarm's own MIME association lines. Downloads, settings and library state are kept. Add `--purge` to remove BloodSwarm settings and state as well; downloads are still not deleted.
- Session-only mode and clear-history never delete downloaded files. Deletion of downloaded data is not implemented.

## Tests

`23/23` first-party Blood tests pass on the development machine: bencode 9, native 6, metainfo 6, local test 2. See [TESTING.md](TESTING.md). GitHub Actions runs these tests with the pinned compiler; CI is not a substitute for hardware and desktop verification.

## License

BloodSwarm original code and assets are licensed under GPL-3.0-or-later. See [LICENSE](LICENSE). Third-party components and their compatible licenses are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
