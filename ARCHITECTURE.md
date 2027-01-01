# Architecture

BloodSwarm is a native Blood 0.0.25 desktop application with a strict download-only security boundary. The UI never performs BitTorrent I/O itself; an isolated background worker process runs each job and writes bounded status files for the UI to poll.

## Modules

| Module | Responsibility |
|---|---|
| `main.blood` | Blood Neon UI 2.1, library/settings/queue state, native picker and magnet screen, worker launch/watchdog/status polling, local test, recheck, delete/remove flows, VPN status panel, interactive piece map |
| `worker.blood` | Hidden `--bloodswarm-worker <job_dir>` entry: request parser, private status writes, parent-death watchdog, download/metadata/recheck modes, production policy gate |
| `engine.blood` | Download-only engine: nonblocking concurrent connect (`PendingConn`), outbound-only TCP, tracker lifecycle, adaptive pipeline bounded by measured peer speed, rarest-first/priority scheduling, request timeouts/cancel/endgame, slow/disconnected peer handling, per-second tunnel revalidation, staged private files with `pwrite`/`fsync`/rename, v1 SHA-1 and v2/hybrid SHA-256 Merkle verification, background verify/write pool, JSON progress/report |
| `policy.blood` | Link classification from `ip -details link show` (`tun`/`tap`/`wireguard`/`ppp` accepted; ethernet/wifi/bridge/veth/dummy/loopback/ipip rejected), UP/IPv4 validation, main-table or policy-routed full-tunnel checks via effective route lookup, bind check, tunnel identity revalidation |
| `metadata.blood` | BEP 9/10 magnet and bare-hash metadata retrieval using only BEP 10 handshake + `ut_metadata` requests; verifies every supplied metadata hash before exposing; refuses/ignores serving metadata and unsupported extensions; respects private torrents and tunnel policy; optional outbound DHT peer lookup |
| `discovery.blood` | Optional outbound-only BEP 5 `get_peers` with BEP 43 read-only behavior; bound to the validated tunnel; no announce, no query serving, no listener |
| `metainfo.blood` | Bounded metainfo parse/build for v1 (including non-power-of-two piece lengths), BEP 52 pure v2 (file tree, piece layers, SHA-256 Merkle verification) and hybrid v1+v2; magnet and bare-hash parser; path-safety checks |
| `bencode.blood` | Bounded bencode parser/encoder and `parse_prefix` for metadata header+raw data |
| `peer.blood` | Handshake/message codec, download-only allow-listed sender `send_download_msg`, `UploadForbidden`, wire statistics |
| `tracker.blood` | HTTPS (production, OpenSSL verification), BEP 15 UDP, and test-only HTTP tracker client; tier failover; bound UDP DNS resolution (A only, IPv4 only); compact/dict peer parsing; `uploaded=0` and `port=0` always |
| `native.blood` | Linux FFI: audited sockets, nonblocking connect helpers, `SO_BINDTODEVICE`, `TCP_SYNCNT`, OpenSSL TLS, SHA-1/SHA-256, private filesystem helpers, process signals |
| `storage.blood` | Owner-only XDG settings/library persistence; discovery preference storage (default off); comma-separated and compact file-selection parsing; session-only and history-clear behavior keeps files |
| `localtest.blood` | First-party AF_UNIX socket-pair local test, piece verification and upload-request refusal probe |
| `tests/independent/` | libtorrent 2.1.3 seeder + HTTP/HTTPS/UDP tracker + protocol-aware proxy + DNS server + TestNetwork (genuine TUN/alt route) + tcpdump pcap parser + hash-flow, policy-routing, dual-stack, benchmark and endurance runners. 196/196 verification checks pass |

## Runtime flow

1. UI restores private library/settings and starts offline with no network activity.
2. User selects a tunnel interface on the Choose VPN page; `policy.validate_tunnel` checks type, UP, IPv4, effective full-tunnel routing (main table or consulted policy-routing tables), and `SO_BINDTODEVICE` bind. Ordinary interfaces are refused before any socket/DNS use.
3. Start/Resume creates an owner-only worker directory with `request.txt` (`mode`, destination, selected/priority digits, tracker, max peers, inactivity timeout, device/local IP). The UI enforces `max_concurrent` 1–4 and marks extra jobs Queued.
4. UI spawns the current executable detached with `--bloodswarm-worker <job_dir>`. The worker parser rejects unsafe request values, and the production request contains no test-mode/HTTP overrides. A monitor thread watches `/proc/self/stat` parent state and writes `cancel` if the UI disappears.
5. Download mode: policy validation, tracker announce (`uploaded=0`, `port=0`), nonblocking concurrent peer connects to candidates, handshake, outbound-only requests, background piece verification/write tasks, per-second tunnel revalidation, atomic status updates (`status.txt`).
6. Pause/cancel writes `cancel`; the worker stops cleanly, preserves deterministic partial staging (`.bloodswarm-partial-<hash>`), and exits so Start/Resume rechecks existing pieces before continuing. SIGKILL leaves staging intact; resume re-hashes it.
7. Completion: fsync staged files, verify no destination overwrite, rename final files, remove staging. Tracker `left` is whole-torrent remaining bytes. `event=completed` with `uploaded=0` is sent only when the entire torrent finished in this session. Partial selections send `stopped` instead. Nothing serves data afterwards.
8. Metadata mode: narrow BEP 9/10 requests fetch metadata, verify every supplied info hash, save `fetched.torrent` privately, then the UI transitions the entry to a torrent download. Trackerless public bare hashes may use optional outbound DHT `get_peers` only after explicit confirmation. No metadata is ever served.
9. Recheck mode: hashes final or completed files locally without network contact and reports `integrity_ok`. Completed entries stay completed unless Force recheck is requested.
10. Protection loss (tunnel removed/replaced/link down/route changed): engine immediately stops networking, closes peer sockets, marks `protection_lost=1`, keeps verified pieces and exits with resumable state; recovery requires explicit Start/Resume after the tunnel is valid again.

## Test architecture

- `TestNetwork` runs a forked client network namespace with genuine TUN devices (`tun0`, `alt0`, `srv0`, `alt_srv0`), non-tunnel fixtures (`dummy0`, `bridge0`, `veth0/veth1`, `wg0`) and a userspace raw-packet pump. The parent namespace has `dummy0` with seeder/tracker/proxy/DNS addresses. No host network is touched.
- Proxy parses peer-wire frames both directions, counts forbidden/disallowed client messages, injects `REQUEST` and metadata extension probes, and paces the seeder stream in small chunks for slow-link testing.
- Endurance and benchmark use the release worker binary over the same network; `tests/independent/endurance.py` also measures worker process RSS/FD/CPU/write counters and forced-kill/orphan behavior.
