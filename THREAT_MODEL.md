# Threat model

## Assets protected

- The user's IP address and network path (never bypass the chosen tunnel or contact the network offline).
- File contents (never uploaded or served to peers; local data never exposed through BloodSwarm).
- Torrent metadata and magnet privacy (control messages narrow; metadata never served; public DHT only after explicit opt-in).
- Local files and destinations (no overwrite, no path traversal, private state, bounded parsers).
- Availability and honesty of reported statistics (measured values only; zero upload shown truthfully).

## Adversaries considered

- Malicious peers/trackers sending oversized/malformed messages, requesting file pieces or metadata, or advertising unreachable/slow peers.
- Network observers seeing connections and tracker announces.
- Local unprivileged processes reading BloodSwarm state or partial files.
- Interface/route changes, tunnel loss or default-route leakage.
- Crash/kill instances leaving partial data or stale workers.

## Controls

- **Download-only by construction.** `peer.send_download_msg` allow-list; client messages limited to `INTERESTED`, `NOT_INTERESTED`, `REQUEST`, `CANCEL`; incoming `REQUEST` counted/refused; no listener, seeding, upload control or upload statistic exists. `download_only_tests.blood` and the protocol proxy enforce zero payload upload and zero forbidden client frames.
- **Narrow metadata path.** BEP 9/10 fetch sends only BEP 10 handshake and `ut_metadata` requests; replies are never served, unsupported extensions ignored, metadata hash verified. Private torrents disable public discovery.
- **Discovery default OFF.** Public DHT is outbound-only, opt-in, and refused for private torrents. PEX, LSD, UPnP/NAT-PMP and web seeds are not implemented. UDP trackers, when used, announce outbound on the bound tunnel with `uploaded=0` and `port=0`.
- **Tunnel-only networking.** Production requires a selected genuine tunnel with effective full-tunnel routing, including Linux policy routing; ordinary interfaces and loopback are rejected before DNS/sockets; sockets bind device+local IP; DNS is bound UDP A-only; production tracker transport is HTTPS with certificate/hostname verification or BEP 15 UDP. Nonblocking connects and TLS are bounded; the isolated suite confirms zero IPv6/alternative-route packets.
- **Runtime kill-switch.** Per-second `revalidate_tunnel` detects interface removal, replacement (new ifindex), link-down, route/address loss and bind failure; protection loss closes peers immediately with zero further payload/control bytes.
- **Worker isolation and parent watchdog.** UI starts a detached hidden worker per job with owner-only request/status files; worker exits on cancel or parent death, so closing the UI does not leave an orphan downloader. UI enforces queue concurrency.
- **Bounded parsing and private files.** Bencode/metainfo/metadata limits, path traversal rejection, deterministic owner-only partial staging, fsync+rename, overwrite refusal, private recheck of crash/corrupt staging.
- **Independent proof.** The libtorrent-seeded, proxy/DNS/tcpdump-instrumented isolated suite checks 196/196 assertions across transfers, metadata, v2/hybrid, HTTPS/TLS, DNS fail-closed, tunnel/route protection loss, crash/stall resume, worker modes and policy. Endurance adds >5-minute slow-link, SIGKILL, corruption, disk-exhaustion, simultaneous, magnet, v2 and VPN-interruption recovery with zero payload uploads.

## Residual risks and limits

- **Not anonymous.** Peers and trackers observe the source IP; a VPN only changes that IP. Zero upload does not prevent observation or traffic analysis.
- **Real commercial VPN not tested.** Isolated genuine `tun0` and test CA validate policy/TLS logic, not a specific VPN provider, kill-switch integration, DNS behavior or WAN throughput.
- **Real suspend/wake not tested.**
- **Local malware/root** can read or alter files; BloodSwarm does not defend against a compromised OS account.
- **Alpha software.** No independent security audit. DRM/legal and ISP terms remain the user's responsibility.
