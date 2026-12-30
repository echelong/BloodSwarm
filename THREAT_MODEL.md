# Threat model

This document states what BloodSwarm protects against today and what remains unverified or a design requirement.

## Assets

- The user's IP address and the fact that a torrent is active.
- Tracker passkeys and magnet URIs, which can grant access to private trackers.
- Local files: unrelated files in the destination, partial downloads, and settings/history.
- Host integrity: no root, no permanent service, no browser/JavaScript attack surface.
- Swarm peers: they must never receive file data, pieces, metadata or discovery advertisements from BloodSwarm.

## Adversaries and inputs treated as untrusted

- Torrent files, magnets, bencoded metadata, tracker replies, peer messages and filenames.
- Peers that request pieces, send malformed frames, lie about bitfields or send extension messages.
- Saved local state on disk, which may be stale or tampered with (old upload settings are ignored).
- Other local processes running as the same user (partial: files are owner-only, but same-user processes can read them).
- Public swarm observers.

## Current build controls

- **Download-only wire layer.** `send_download_msg` allows only `INTERESTED`, `NOT_INTERESTED`, `REQUEST`, `CANCEL`; all upload-side IDs return `UploadForbidden`. The engine never builds `PIECE`/`HAVE`/`BITFIELD`/extension messages. Reserved handshake bits are zero.
- **No listener.** No `listen`/`accept` in the engine, no incoming peer port, no DHT/PEX/UPnP/NAT-PMP/LAN discovery. Incoming `REQUEST` frames are counted and refused; `EXTENDED` is ignored.
- **No upload switches.** Settings, CLI and saved state have no upload/seed/ratio/upload-limit field; old keys are ignored. Static regression tests fail the build if upload controls or a file-serving send path return to the scanned production files.
- **No fabrication.** Tracker announces always report `uploaded=0` and `port=0`. The completion event reports downloaded/left totals actually verified.
- **Kill-switch policy gate.** Before DNS or sockets: require a selected device, reject loopback, reject the default-route interface, produce explicit Blocked/Offline states, never fall back. Sockets set `SO_BINDTODEVICE`, bind the selected local IPv4 address, use `TCP_SYNCNT=3`. Production policy rejects private/loopback endpoints and requires HTTPS trackers. Test-only HTTP/private-address policy is confined to the isolated harness environment and not reachable from the UI or settings.
- **DNS confinement (production).** A bound UDP query goes from the selected device to the resolver in `/etc/resolv.conf`. The isolated harness uses its own fixture resolver mapping; the production path is not live-tested on a real tunnel.
- **Automatic completion.** Verified pieces are written to an exclusive staging directory (`0600` files, random name), `fsync`ed, then renamed. Existing destination files are refused before peer contact. Completion sends `NOT_INTERESTED`, closes peers, stops, marks Completed and sends the `completed` announce with `uploaded=0`. Restart restores stopped entries; no listener serves files.
- **Bounded parsers and path checks.** Bencode limits nesting and sizes; magnet length bounded; peer message length bounded with poll timeouts. Metainfo paths reject absolute paths, traversal, empty components, `.`/`..`, NUL and overly long components. The engine refuses existing destination files and cleans staging on failure.
- **File permissions and minimization.** Config/state directories `0700`, files `0600`. Full magnets are not written; tracker query strings are masked; no telemetry, ads or crash uploads; no peer data in logs.
- **No privileged code.** User-local install, no setuid, no polkit, firewall/SELinux untouched.
- **Visible close behavior.** One window; closing ends the process.
- **Independent proof.** The libtorrent-seeded, proxy- and tcpdump-instrumented isolated test checks the complete, selective, restart and blocked-route scenarios (74/74 checks).

## Unverified or missing controls

- **Real VPN tunnel path.** No real tunnel existed on the development host. Production HTTPS tracker, bound-DNS resolution, interface binding and throughput were not live-tested against a real VPN; complete/selective evidence ran under the explicit isolated test policy. **UNVERIFIED**.
- **Tunnel-loss watchers.** No runtime watcher stops transfers immediately on interface loss, route change, suspend/wake or default-route change (checks are made at start; no post-leak detection).
- **Interface scope completeness.** Every tracker, DNS and peer socket was exercised in the isolated namespace, but the full production combination (TLS + bound DNS + redirects refusal + IPv4 filtering) still needs a real-tunnel audit.
- **Asynchronous disk / parallel verification.** Not implemented; single-thread inline writes and verification. A crash mid-transfer leaves staged data that is cleaned on the next failed start, but crash-recovery tests are limited.
- **HTTPS tracker verification** uses OpenSSL default trust paths and hostname checking; no live HTTPS tracker test exists.
- **No security audit** and no fuzzing of the full peer state machine beyond bounded-parser tests.
- **Anonymity** is out of scope: zero uploads do not hide your address from peers or trackers.

## Out of scope

- Protecting against a compromised OS, root/admin attacker or same-user malware.
- Anonymity guarantees, Tor transport, VPN setup or kill-switch installation outside the app.
