# Protocol matrix

Status values: **PASS** = implemented and verified by automated tests or independent observation; **PARTIAL** = implemented but one path is untested or scope is limited; **BLOCKED** = intentionally not implemented; **UNVERIFIED** = no independent evidence; **FAIL** = not implemented.

| Area | BEP / reference | Status | Evidence |
|---|---|---|---|
| Bencode parser/encoder | BEP 3 | PASS | `bencode_tests.blood` 9/9 |
| Exact info-dictionary hashing | BEP 3, 52 | PASS | `metainfo_tests.blood` |
| Single-file and multi-file v1 metadata, cross-file pieces | BEP 3 | PASS | `metainfo_tests.blood` |
| v2 metadata/piece layers/Merkle verification | BEP 52 | PARTIAL | Parser/verifier tests; v2-only downloads return BLOCKED; hybrid v1+v2 verified in local and independent tests |
| Magnet parsing (`btih`, `btmh`, `dn`, `tr`) | BEP 9 | PASS (parse/review) | `metainfo_tests.blood`; no metadata exchange |
| Peer wire handshake/messages | BEP 3 | PASS | Codec + libtorrent interoperability in isolated harness |
| **Upload / seeding (PIECE, HAVE, BITFIELD sends, serving REQUEST)** | BEP 3 | **BLOCKED by design** | `peer.send_download_msg` allow-list + `UploadForbidden`; 5/5 `download_only_tests.blood`; proxy saw zero forbidden client frames and zero payload outside REQUEST/CANCEL; incoming REQUEST refused |
| Incoming peer listener | BEP 3 | **BLOCKED by design** | No `listen`/`accept` in engine; `listening_sockets=0`; pcap saw 0 inbound SYN to BloodSwarm; restart run made 0 peer connections |
| Outbound peer download over TCP | BEP 3 | PASS (isolated) | libtorrent 2.1.3 seeder: 122/122 pieces, 3,985,000 B, SHA-256 match; selective 58/58 pieces |
| Production peer download over real VPN tunnel | BEP 3 | UNVERIFIED | No real tunnel on development host; isolated harness policy only |
| Adaptive pipeline, rarest-first, peer recovery, endgame cancel | scope | PARTIAL | Implemented in `engine.blood`; exercised in local/independent transfers; single-threaded, synchronous UI, no live progress |
| Staged writes, `pwrite`/`fsync`/rename, refuse overwrite | scope | PASS | Independent complete/selective/restart scenarios; no staging leftovers |
| Asynchronous disk writer / parallel verification pool | performance brief | FAIL | Not implemented; verification inline |
| HTTPS trackers | BEP 3, 12 | PARTIAL | OpenSSL client with verification implemented; production path UNVERIFIED live; HTTP test path passes in harness |
| HTTP trackers | BEP 3 | PASS (test-only) | Allowed only with `test_policy.allow_http` in isolated harness; production policy refuses; tracker saw `uploaded=0` |
| UDP trackers | BEP 15 | BLOCKED | Not implemented (privacy policy) |
| Tracker lifecycle (started/completed, `uploaded=0`, `port=0`, compact peers) | BEP 3, 12 | PASS | Isolated tracker observed `started` and `completed` with `uploaded=0`; no tracker error |
| Magnet metadata exchange (ut_metadata) | BEP 9 | FAIL | Not implemented |
| Extension protocol (BEP 10 / ut_pex) | BEP 10 | BLOCKED | Handshake reserved bits zero; incoming EXTENDED ignored |
| DHT / PEX / LSD / UPnP / NAT-PMP / web seeds | BEP 5, 11, 14 | BLOCKED | Not implemented |
| Private torrents / BEP 27 | BEP 27 | PARTIAL | Flag parsed and displayed; discovery protocols absent |
| File selection / selective download | scope | PASS (engine) / PARTIAL (UI) | Harness selected files 0,2: 58 pieces, beta absent; UI starts all non-pad files |
| Queue, scheduling, rate limits, seeding limits | scope | FAIL | Not implemented; no upload exists to limit |
| Torrent creation from local data | scope | PARTIAL | Builder used by fixtures; no UI |
| Independent reference client interop | BEP 3 | PASS | libtorrent 2.1.3.0 seeder in isolated netns |
| Controlled traffic inspection / kill-switch policy | brief section 6 | PASS (isolated) | 74/74 checks: proxy, tcpdump/pcap, default-route/no-device/loopback/bind-failure blocked before network contact |
| Real VPN kill-switch / leak measurement | brief section 6 | UNVERIFIED | No real VPN tunnel or second route on host |

## Notes

- The local test and independent tests use generated fixtures only. No public swarm, tracker, magnet or personal file is used.
- libtorrent is a test-only reference seeder and is not part of BloodSwarm.
