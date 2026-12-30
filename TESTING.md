# Testing

Tests use generated fixtures only. No public swarm, tracker, magnet or personal file is used.

## Automated Blood tests

Prerequisites: Blood 0.0.25 (pinned in `package.blood`), Clang/Lld, and OpenSSL development libraries. The non-UI tests link only the system OpenSSL libraries and do not need a display or wgpu headers.

```sh
blood test bencode_tests.blood
blood test native_tests.blood
blood test metainfo_tests.blood
blood test localtest_tests.blood
blood test download_only_tests.blood
blood test engine_ref_tests.blood
```

Observed results on the development machine (Fedora 45 x86_64):

| File | Result |
|---|---|
| `bencode_tests.blood` | `listed=0 picked=9 executed=9 passed=9 failed=0 skipped=0 refused=0` |
| `native_tests.blood` | `listed=0 picked=6 executed=6 passed=6 failed=0 skipped=0 refused=0` |
| `metainfo_tests.blood` | `listed=0 picked=6 executed=6 passed=6 failed=0 skipped=0 refused=0` |
| `localtest_tests.blood` | `listed=0 picked=2 executed=2 passed=2 failed=0 skipped=0 refused=0` (v1 and hybrid; download verified and peer upload request refused) |
| `download_only_tests.blood` | `listed=0 picked=5 executed=5 passed=5 failed=0 skipped=0 refused=0` |
| `engine_ref_tests.blood` | `1/1` (no-op pass when env vars are unset; run by the independent verifier) |

`download_only_tests.blood` is the permanent regression guard:

- `send_download_msg` refuses `PIECE`, `HAVE`, `BITFIELD`, `EXTENDED`, `CHOKE`, `UNCHOKE`; invalid `REQUEST`/`CANCEL` lengths are rejected.
- Static scan: `engine.blood` contains no `build_piece`, `send_msg(`, `listen_fd`, `accept_fd`, `seed_after_download` or `upload_file`, and must contain `send_download_msg`, `is_forbidden_download_msg` and `refused_requests`.
- Static scan: `main.blood` contains no `ToggleUpload`, `ToggleSeed`, `upload_enabled`, `seed_after_download` or `Set upload`, and must contain the permanent `DOWNLOAD ONLY` indicator. `storage.blood` contains no upload/seed fields.
- Policy gates refuse unbound, loopback and default-route operation without opening network sockets.
- Tracker query construction always includes `uploaded=0` and `port=0`.

If anyone adds a file-serving send path or upload/seeding control to these production files, these tests fail.

## Independent verification (reference seeder + traffic inspection)

`tests/independent/verify.py` is run inside `unshare -rn` with a single `dummy0` (10.99.0.0/24) and no default route. Setup on the development machine:

```sh
python3.12 -m venv /tmp/refclient-venv
/tmp/refclient-venv/bin/pip install libtorrent   # 2.1.3.0, test dependency only
BS_EVIDENCE_DIR=/tmp/bs-indep-3 tests/independent/run_verified_download.sh
```

The fixture has 3 files (`alpha.bin`, `nested/beta.bin`, `gamma.bin`; 3,985,000 bytes; 32 KiB pieces). An unmodified libtorrent seeder runs at 10.99.0.2:6881 in seed mode; a Python HTTP tracker at 10.99.0.3; a protocol-aware proxy at 10.99.0.4; `tcpdump -i any` captures all traffic (local traffic traverses loopback). The proxy records every peer-wire frame and injects a `REQUEST` for piece 0 after two client requests, so refusal is tested live.

Observed result: `{"ok": true, "checks_total": 74, "checks_failed": 0}`.

- **Complete:** 122/122 pieces, 3,985,000 bytes, all SHA-256 match; 350 ms; peak/average 11,385,714 B/s; 1 source; `payload_sent_bytes=0`, `piece_msgs_sent=0`, `control_msgs_sent=246`, `refused_requests=1`, `listening_sockets=0`, `stopped_cleanly=true`; 3 files written; 0 staging leftovers.
- **Proxy client-to-seeder:** `{INTERESTED: 1, REQUEST: 244, NOT_INTERESTED: 1}`; disallowed/forbidden frames 0; client PIECE payload 0; outgoing payload outside REQUEST/CANCEL 0; injected REQUEST 1.
- **Seeder:** `total_payload_upload` grew by 3,985,000 bytes (server sending to client); client file bytes sent to seeder 0.
- **Tracker:** `started` `uploaded=0 downloaded=0 left=3985000 port=0`; `completed` `uploaded=0 downloaded=3985000 left=0 port=0`.
- **Selective (files 0,2):** 58 selected pieces verified; `alpha.bin` and `gamma.bin` match; `beta.bin` absent; `selective=true`.
- **Restart:** second attempt with existing files fails `destination file already exists: alpha.bin` before any peer connection; 0 connections, 0 payload, files unchanged; no listener exists.
- **Kill-switch policy:** default-route interface refused; missing interface refused; loopback refused; bind failure returns blocked before tracker/peer contact; tracker and proxy saw no traffic in blocked modes.
- **tcpdump:** packets captured; inbound SYN to BloodSwarm 0; UDP/DNS from BloodSwarm 0 in the test namespace; client payload bytes match proxy.

In CI this is the `independent-download-only` job; it installs libtorrent in a temporary venv and runs the verifier with `unshare -rn`. The job has not yet been observed on GitHub Actions in this session unless noted in the release notes.

## Local test (manual, in the app)

1. Start BloodSwarm. Confirm the first screen is offline with **Privacy-first. Download-only. Built in Blood.**, Add torrent, Choose VPN and Run local test, and the rail shows `DOWNLOAD ONLY` / `File uploads: Disabled` / `Seeding: Disabled` / `Torrent payload sent: 0 B`.
2. Press **Run local test**. The banner reads "Local test session", the route changes to Local test, and a `bloodswarm-localtest.bin` entry appears as `Completed (local test)`.
3. The Download card shows measured peak/average speed, remaining 0 B, ETA Complete, sources used 1, integrity Verified 7/7, VPN status Local test, and payload sent 0 B.
4. Open **Pieces (Pulse)**: seven mint tiles. The Overview detail says upload requests were refused and the temporary destination was cleaned up.

Headless render of the same hooks:

```sh
BLOODSWARM_SCENARIO=local ~/.local/bin/bloodswarm --headless-render /tmp/local.png --frames 12
BLOODSWARM_SCENARIO=local-hybrid ~/.local/bin/bloodswarm --headless-render /tmp/hybrid.png --frames 12
```

## Build and install verification

On the development machine the release binary is built with the `$ORIGIN/../lib` runpath, installed into a disposable `HOME`, and checked with `desktop-file-validate`, headless rendering, installer/uninstaller reinstall and default-handler preservation. On the real user account the installer preserved `com.biglybt.BiglyBT.desktop` as default handler and created a trusted launcher on the KDE desktop.

## Not verified

- Production internet transfer over a real VPN tunnel (HTTPS tracker + bound DNS + throughput) — no tunnel exists on the development host.
- Real tunnel loss, DNS leak outside the namespace, suspend/wake and route-change watchers.
- Asynchronous disk/parallel verification and live UI progress (not implemented; UI engine call is synchronous).
- High-DPI scaling, 1024x700 live interaction, full keyboard-only workflow, drag-and-drop and native picker end-to-end.
- GitHub Actions results on the public repository after this release; CI does not build the native window or run KDE hardware checks.
