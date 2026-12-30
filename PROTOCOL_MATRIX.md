# Protocol matrix

Status values: **PASS** = implemented and verified by tests or observed run; **PARTIAL** = codec/parser exists but end-to-end behavior is missing or unverified; **FAIL** = not implemented; **UNVERIFIED** = no independent evidence.

| Area | BEP / reference | Status | Evidence |
|---|---|---|---|
| Bencode parser/encoder | BEP 3 | PASS | `bencode_tests.blood` 9/9: integers, strings, lists, dicts, bounds, canonical encoding, raw keys |
| Exact info-dictionary hashing | BEP 3, 52 | PASS | `metainfo_tests.blood`: v1 single build/parse/hash, corrupt-piece detection |
| Single-file v1 metadata | BEP 3 | PASS | `metainfo_tests.blood` |
| Multi-file v1 and cross-file pieces | BEP 3 | PASS | `metainfo_tests.blood` |
| v2-only metadata and file tree | BEP 52 | PASS (parse/verify) | `metainfo.blood` parse, piece root and Merkle verification; tested as part of hybrid; v2-only not covered by an end-to-end transfer test |
| Hybrid v1+v2 metadata, both checks | BEP 52 | PASS | `metainfo_tests.blood`; local test hybrid passes |
| v2 piece layers | BEP 52 | PASS (load/verify) | `metainfo.blood`, hybrid local test |
| Merkle verification with zero padding | BEP 52 | PASS | `metainfo_tests.blood`, `localtest_tests.blood` hybrid |
| Magnet parsing (`btih` hex/base32, `btmh`, `dn`, `tr`) | BEP 9 | PASS (parse/review only) | `metainfo_tests.blood`; review dialog in app; no metadata retrieval |
| Peer wire handshake and messages | BEP 3 | PARTIAL | `peer.blood` codec and bounds; exercised by local test only, no connection manager, choke/interest state machine, scheduler, endgame or cancellation |
| Bitfield / have codec | BEP 3 | PASS (codec) | `peer.blood`, used by local test |
| Socket pair transport for local test | BEP 3 subset | PASS | `localtest_tests.blood` v1 and hybrid; installed app run observed |
| Peer upload/download over TCP | BEP 3 | FAIL | Not implemented |
| HTTPS trackers | BEP 3, 12 | FAIL | Not implemented; OpenSSL FFI declared only |
| HTTP trackers (explicit opt-in) | BEP 3 | FAIL | Not implemented |
| UDP trackers (BEP 15 opt-in) | BEP 15 | FAIL | Not implemented |
| Tracker tiers, compact peers, announce lifecycle, backoff | BEP 12 | FAIL | Not implemented |
| Magnet metadata exchange (ut_metadata) | BEP 9 | FAIL | Not implemented |
| Extension protocol (ut_pex, metadata) | BEP 10 | FAIL | Handshake reserves the extension bit; no extension messages implemented |
| DHT (opt-in, off by default) | BEP 5 | FAIL | Not implemented |
| PEX (opt-in, public torrents only) | BEP 11 | FAIL | Not implemented |
| Private torrents / BEP 27 enforcement | BEP 27 | PARTIAL | Metainfo private flag parsed and displayed; no public discovery exists to disable; peer-set separation not implemented |
| File selection, skip and priority | scope | FAIL | Not implemented |
| Queue order, concurrency, scheduling, rate limits, seed limits | scope | FAIL | Not implemented |
| Torrent creation from local data | scope | PARTIAL | `metainfo.build_torrent` supports v1 single/multi and single hybrid; no UI or file walker |
| v1/v2/hybrid in-app download | BEP 3, 52 | FAIL | Internet downloads disabled; local test only |
| Independent reference client interop | BEP 3, 52 | UNVERIFIED | No reference client or second implementation was run |
| Controlled network isolation / leak measurement | brief section 6.3 | UNVERIFIED | No VPN tunnel or instrumented second route available |

## Notes

- The local test is a real transfer over an isolated private socket pair using the same handshake, message framing, request/piece payloads and piece verification intended for peers. It is not evidence of public swarm interoperability.
- Nothing in this prerelease contacts an outside tracker, DHT bootstrap node, metadata service or peer.
