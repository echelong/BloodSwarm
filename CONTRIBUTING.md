# Contributing

BloodSwarm is written in Blood 0.0.25. Contributions are welcome if they keep the project original, local-first and honest about what works.

## Ground rules

- First-party runtime code stays in Blood. Do not add Electron, web views, Python/JS/Rust/C++ application layers, libtorrent, external daemons, wrapped command-line torrent clients or embedded browsers.
- Native bindings stay narrow and target OS libraries only (graphics, dialogs, network interfaces, randomness, system TLS and digests). Document every native dependency you add.
- Do not claim a feature works until a test or observed run shows it. Keep `PROTOCOL_MATRIX.md`, `README.md` and `THREAT_MODEL.md` current when behavior changes.
- Never add telemetry, remote APIs, auto-update, LAN discovery, UPnP, NAT-PMP, web seeds or public IP lookups.
- Do not lower safety checks to make a test pass. Do not add real magnets, private trackers, VPN profiles, personal paths or logs to the repository; tests use generated fixtures.
- New code must be GPL-3.0-or-later compatible.

## Development checks

Install Blood 0.0.25 (pinned in `package.blood`) and Clang/Lld. On Fedora with the development headers installed (or the project-local `.native` setup described in `README.md`):

```sh
blood check main.blood
blood test bencode_tests.blood
blood test native_tests.blood
blood test metainfo_tests.blood
blood test localtest_tests.blood
```

For a native build and local screenshot:

```sh
BLOODSWARM_RELEASE_RPATH=1 BLOOD_CC=tools/wgpu-cc blood build -o bloodswarm
./bloodswarm --headless-render /tmp/bloodswarm.png --frames 12
```

## Commits and pull requests

Make focused commits with a clear reason. Describe what you ran and what you could not verify. Screenshots in pull requests must use synthetic data and must not show unrelated desktop windows, personal paths, magnets, passkeys or peer addresses.

The sole authorized Git identity is echelong `<186010546+echelong@users.noreply.github.com>`. Do not add AI co-author trailers, generated-by signatures or promotional attribution. After cloning, run `sh scripts/install-git-hooks.sh`. See `AGENTS.md`.
