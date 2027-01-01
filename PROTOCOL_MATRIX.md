# Protocol / requirement matrix (main, after v0.3.0-alpha.1)

Status key: **PASS** verified with evidence; **PARTIAL** implemented with a stated gap; **UNVERIFIED** not tested in this environment; **BLOCKED / NOT IMPLEMENTED** absent by design or scope.

| Capability | Reference | Status | Evidence |
|---|---|---|---|
| File upload / seeding | BEP 3 | **BLOCKED by design** | `send_download_msg` allow-list + `UploadForbidden`; 5/5 `download_only_tests.blood`; proxy saw zero forbidden client frames and zero client piece payload; incoming `REQUEST` refused; status `file_payload_bytes_sent=0`, `piece_msgs_sent=0` |
| Incoming peer listener | BEP 3 | **BLOCKED by design** | No `listen`/`accept` in engine/metadata; `listening_sockets=0`; pcap zero inbound SYN to BloodSwarm |
| Outbound peer download over TCP (v1) | BEP 3 | PASS (isolated) | libtorrent 2.1.3 seeder: complete 122/122 pieces, selective 58/58, restart/crash/stall resume; SHA-256 matches |
| Pure v2 / hybrid v1+v2 | BEP 52 | PASS (isolated) | `metainfo.blood` BEP 52 hashing fixed; pure v2 and hybrid downloads verify SHA-256; endurance repeats both |
| Production peer download over real VPN | BEP 3 | UNVERIFIED | Isolated genuine `tun0` only; live commercial WireGuard policy validation passed, public-swarm transfer over that tunnel was not run |
| Asynchronous worker, live progress, pause/resume/restart/recheck | brief | PASS | Detached `--bloodswarm-worker`; parent watchdog; worker download/recheck in 196-check suite; >5-min soak cycles pause/SIGKILL/corrupt/recheck/resume; KDE UI + production worker integration 14/14 checks (live Start/Pause/Resume/completion over `tun0` + HTTPS) |
| Queue / concurrency / selective files / priority | brief | PASS | UI `max_concurrent` 1–4 queue; worker selected/priority digits; selective, multi-simultaneous and priority tests pass; UI file Include/Skip and priority controls |
| Slow / disconnected peers | brief | PASS (isolated) | Adaptive pipeline now bounded by measured peer throughput; slow 24,000 B/s soak completes; proxy forwarding pause, stalled timeout and recovery tests pass |
| Staged writes, `pwrite`/`fsync`/rename, refuse overwrite | brief | PASS | Complete/selective/restart/crash tests; deterministic private partial staging; no staging leftovers after success; disk-exhaustion fails closed then recovers |
| Parallel verification / background write pool | brief | PASS | Bounded background verify/write tasks in engine; performance benchmark and soak |
| HTTPS trackers | BEP 3, 12 | PASS (isolated TLS) | OpenSSL verification + hostname; production HTTPS test with generated CA and bound DNS succeeds; real public HTTPS tracker UNVERIFIED |
| HTTP trackers | BEP 3 | PASS (test-only) | Allowed only with test policy in isolated harness; production policy refuses; tracker saw `uploaded=0` |
| UDP trackers | BEP 15 | PASS (isolated) | Outbound-only announce on the bound tunnel; `uploaded=0` and `port=0`; hash-flow suite covers connect + announce. Public UDP trackers UNVERIFIED |
| Tracker lifecycle + tier failover | BEP 3, 12 | PASS | Whole-torrent `left`; `completed` only for a newly finished entire torrent; partial selections send `stopped`; `uploaded=0`, `port=0`; first failing tier falls through to second tier |
| Bound DNS (A-only, fail closed) | privacy | PASS (isolated) | HTTPS host resolved through bound UDP DNS; DNS failure and IPv6-only hostname fail closed with zero fallback/AAAA; 0 IPv6 packets |
| Magnet metadata (BEP 9/10) | BEP 9, 10 | PASS (isolated) | Narrow handshake + `ut_metadata` requests, hash verified, fetched then downloaded via worker; metadata never served; unsupported ext ignored |
| Extension protocol / ut_pex serving | BEP 10 | **BLOCKED** | Handshake reserved bits zero for file peers; metadata path only narrow BEP9/10 requests; ut_pex not implemented |
| DHT | BEP 5, 43 | PARTIAL | Optional outbound-only `get_peers` with `ro=1` for a confirmed public bare hash; off by default; private torrents refused; no announce, no query serving, no listener. Public DHT swarm UNVERIFIED |
| PEX / LSD / UPnP / NAT-PMP / web seeds | BEP 11, 14 | **BLOCKED / NOT IMPLEMENTED** | Absent; stored preferences cause no traffic |
| Private torrents | BEP 27 | PASS | Flag parsed/displayed; public discovery permanently disabled |
| Tunnel policy / kill-switch | brief | PASS (isolated) | Policy matrix plus policy-routing reproduction (physical main-table default, VPN default in a consulted table, unused-table refusal, split-tunnel refusal, table/rule removal, interface recreation); runtime TUN down, replacement, def1 partial loss, route change stop networking with zero fallback/alternative-route packets |
| Real VPN provider kill-switch / leak measurement | brief | PARTIAL | Live commercial WireGuard policy validation passed with non-invasive route lookups; public-swarm leak capture over that tunnel was not run |
| OS suspend / wake | brief | UNVERIFIED | Not available; network interruption covered by forwarding pause and TUN/route tests |
| File drag-and-drop | UI brief | **BLOCKED** | Linux host toolkit exposes no file-drop event; Add .torrent picker, CLI/Open-With work |
| Rate limits | brief | NOT IMPLEMENTED | No download limit control; no upload exists to limit |
| Independent reference interop | BEP 3 | PASS | libtorrent 2.1.3.0 seeder in isolated netns |
| Controlled traffic inspection | brief | PASS (isolated) | 196/196 checks: protocol proxy, bound DNS, tcpdump/pcap, IPv6/alternative-route monitors |
| Windows/macOS | scope | NOT IMPLEMENTED | Linux/KDE only |

## Notes

- All tests use generated fixtures only. No public swarm, tracker, magnet or personal file is used.
- libtorrent is a test-only reference seeder and is not part of BloodSwarm.
- Zero uploads do not make downloads anonymous or untraceable. A VPN changes the observed address but does not guarantee anonymity.
