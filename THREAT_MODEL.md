# Threat model

This document states what BloodSwarm protects against today and what remains a design requirement for future internet-capable builds.

## Assets

- The user's IP address and the fact that a torrent is active.
- Tracker passkeys and magnet URIs, which can grant access to private trackers.
- Local files: unrelated files in the destination, downloaded data, and settings/history.
- Host integrity: no root, no permanent service, no browser/JavaScript attack surface.

## Adversaries and inputs treated as untrusted

- Torrent files, magnets, bencoded metadata, tracker replies, peer messages and filenames.
- Saved local state on disk, which may be stale or tampered with.
- Other local processes running as the same user (partial: files are owner-only, but same-user processes can read them).
- Public swarm observers (only relevant once internet transfer exists).

## Current build controls

- **Offline by default.** No internet peer, tracker, DHT, PEX, DNS or metadata path exists. The only sockets created are a bind validation socket on a user-selected interface and an `AF_UNIX` socket pair for the local test.
- **No silent fallback.** The default-route interface is refused for the route binding; IPv6 is refused.
- **Local test isolation.** Local test accepts no external torrent input. It creates random data, a private temporary directory, binds nothing, listens nowhere, verifies every piece and the final SHA-256, and removes temporary files. It is labeled "Local test" in the banner, route and table.
- **Bounded parsers.** Bencode limits nesting, string/key/dict/list sizes and input length. Magnet length is bounded. Peer message length is bounded to 2 MiB plus framing, with poll-based timeouts.
- **Path checks.** Metainfo file paths are checked for absolute paths, traversal, empty components, `.` / `..`, NUL and overly long components. The build fails on unsafe paths in tests. Actual download staging with no-follow directory-relative commits is not implemented because downloads are not implemented.
- **File permissions.** Config and state directories are created `0700` and files `0600`. Library and torrent store are written atomically enough for this single-process prerelease; crash-recovery tests are limited.
- **Data minimization.** Full magnets are not written to state. Tracker query strings are masked in the UI. No logs contain peer data. No telemetry or crash upload exists.
- **No privileged code.** Installation is user-local. Nothing is setuid, no polkit rule is installed, SELinux/firewall are expected to remain enabled and untouched.
- **Visible close behavior.** The app has one window; closing it ends the process. There is no background service or tray daemon.

## Unverified or missing controls

These are mandatory before any internet transfer is enabled, and are **not verified or not implemented** today:

- Socket-level binding of every tracker, peer, UDP, DNS and retry path to the selected interface, including redirects and resolved addresses.
- DNS resolution through a resolver proven to use the tunnel, and rejection of private/link-local/multicast/infrastructure endpoints.
- Immediate stop and fresh validation on interface loss, route change, suspend/wake, and default-route changes (no post-leak detection).
- HTTPS certificate and hostname verification for trackers (OpenSSL calls are declared, but no tracker client exists yet), explicit opt-ins with confidentiality warnings for HTTP/UDP trackers, and no redirect following to arbitrary URLs.
- DHT/PEX opt-in with BEP 27 private enforcement and separate private peer sets; public discovery permission prompts; info-hash sharing disclosure before discovery.
- Symlink-safe, directory-relative staging/commit, explicit overwrite consent, disk-full behavior, cancellation, and deletion behind a separate confirmation.
- Controlled tunnel-loss and leak measurement with a second instrumented route. **UNVERIFIED** because no VPN tunnel and independent measurement setup were available.
- Independent reference-client interoperability and independent security audit.

## Out of scope

- Protecting against a compromised operating system, root/admin attacker, or same-user malware.
- Anonymity guarantees. A VPN changes the address peers and trackers see; it cannot guarantee anonymity.
- Tor transport, bridge configuration, VPN setup or kill-switch installation outside the app.
