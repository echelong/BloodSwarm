# Testing

Tests use generated fixtures only. No public swarm, tracker, magnet or real personal file is used.

## Automated Blood tests

Prerequisites: Blood 0.0.25 (pinned in `package.blood`), Clang/Lld, and OpenSSL development libraries. The non-UI tests link only the system OpenSSL libraries and do not need a display or wgpu headers.

```sh
blood test bencode_tests.blood
blood test native_tests.blood
blood test metainfo_tests.blood
blood test localtest_tests.blood
```

Observed results on the development machine (Fedora 45 x86_64):

| File | Result |
|---|---|
| `bencode_tests.blood` | `listed=0 picked=9 executed=9 passed=9 failed=0 skipped=0 refused=0` |
| `native_tests.blood` | `listed=0 picked=6 executed=6 passed=6 failed=0 skipped=0 refused=0` |
| `metainfo_tests.blood` | `listed=0 picked=6 executed=6 passed=6 failed=0 skipped=0 refused=0` |
| `localtest_tests.blood` | `listed=0 picked=2 executed=2 passed=2 failed=0 skipped=0 refused=0` |

Coverage: bencode parse/encode/bounds/canonical; SHA-1/SHA-256 known vectors, CSPRNG, interface listing, loopback TCP, socketpair, refused connect; v1 single/multi-file build/parse/hash, corrupt-piece rejection; hybrid v1+v2 verification; magnet parsing; unsafe path and piece-length rejection; local test v1 and hybrid with both directions and SHA-256 confirmation.

## Local test (manual, in the app)

1. Start BloodSwarm. Confirm the first screen is offline with Add torrent, Choose VPN and Run local test.
2. Press **Run local test**. The banner reads "Local test session", the route indicator changes to Local test, and a `bloodswarm-localtest.bin` entry appears as `Completed (local test)`.
3. Open **Pieces (Pulse)**: seven mint tiles show verified pieces. Select a tile and press **Locate file** to jump to the Files tab.
4. The detail line reports 100,000 bytes transferred both ways, verified by SHA-1/SHA-256 (hybrid when run through the hybrid hook), and the temporary destination was cleaned up.

The headless test hook runs the same local test without a display:

```sh
BLOODSWARM_SCENARIO=local ./bloodswarm --headless-render /tmp/local.png --frames 12
BLOODSWARM_SCENARIO=local-hybrid ./bloodswarm --headless-render /tmp/hybrid.png --frames 12
```

## Build and install verification

On the development machine the release binary was built with the `$ORIGIN/../lib` runpath, installed into a disposable `HOME`, and checked as follows:

- `desktop-file-validate` passes for the generated `bloodswarm.desktop`.
- The installed binary starts with no `LD_LIBRARY_PATH` (it resolves `libwgpu_native.so` from `$HOME/.local/lib`), renders headlessly, and runs the hybrid local test.
- `scripts/uninstall.sh` removes the binary, library, icons and desktop entry while keeping a file placed in the disposable `Downloads` folder.
- `scripts/install.sh` can reinstall after removal.
- On the real user account, install preserved the pre-existing default handlers (`com.biglybt.BiglyBT.desktop`) for `application/x-bittorrent` and `x-scheme-handler/magnet`, created one launcher on the KDE desktop with `metadata::trusted=true`, and the installed app was started from that launcher.

## CLI and persistence checks

- Importing a synthetic `.torrent` through a command-line argument created `library.txt` and a `0600` torrent copy in a private `0700` state directory. Relaunching restored the entry as stopped.
- A `magnet:` URI argument opened the review dialog with a percent-encoded tracker passkey masked as `?…` and no network activity.
- `BLOODSWARM_SCREEN=vpn` on a windowed run listed non-loopback interfaces and refuses the default-route interface.

## Not verified

- Independent reference BitTorrent client interoperability (not available in the build environment).
- VPN tunnel loss, DNS leaks, second-route packet capture, suspend/wake and route-change tests (no VPN tunnel or instrumented route available; internet transfers are disabled anyway).
- High-DPI desktop scaling, 1024x700 live interaction (layout was rendered headlessly at 1024x700), full keyboard-only workflow, drag-and-drop and the native picker end-to-end.
- GitHub Actions results on the public repository are reported in the release notes once the workflow has run; CI does not build the native window or run KDE hardware checks.
