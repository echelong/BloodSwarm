# Changelog

All notable changes to BloodSwarm are documented here. The project uses a `vMAJOR.MINOR.PATCH` scheme; prereleases carry an `-alpha.N` suffix.

## v0.1.0-alpha.1 - 2026-12-30

First public prerelease. Alpha: no internet transfer path is enabled.

### Added

- Blood Neon native interface in Blood 0.0.25: left navigation rail, toolbar, live throughput graph, transfer table, collapsible inspector (Overview, Files, Pieces/Pulse, Peers, Trackers, Privacy), route indicator and route panel, onboarding, settings, privacy, magnet paste and magnet review screens, VPN/interface selection and settings persistence.
- First-launch offline onboarding with Add torrent, Choose VPN and Run local test.
- Local test mode: real two-direction 100,000-byte transfer over an isolated `AF_UNIX` socket pair using the peer wire codec and piece verification, for v1 and hybrid v1+v2, with SHA-256 confirmation and temporary-file cleanup.
- Bounded bencode parser and canonical encoder, exact info-dictionary hashing, single/multi-file metainfo parsing, v1/v2/hybrid support, v2 piece layers, Merkle verification, magnet parsing, torrent building and path-safety helpers.
- Peer wire handshake/message codec, bitfield helpers, bounded reads and timeouts.
- Native layer for Linux sockets, TLS via OpenSSL, SHA-1/SHA-256, secure randomness and private filesystem helpers.
- Private XDG settings and library persistence, duplicate detection, session-only mode, history clearing that keeps files, masked tracker display.
- Original faceted ruby-drop icon (SVG master and 16/32/48/128/256 px PNGs), `.desktop` entry, user-local install/update/uninstall scripts, optional default-handler script and desktop launcher installation.
- Unit tests: 23 passing (bencode 9, native 6, metainfo 6, local test 2), documentation, GitHub Actions test workflow and prerelease packaging.

### Not included

- Internet peer connections, HTTPS/HTTP/UDP trackers, magnet metadata exchange, DHT, PEX, public discovery, file selection/priority, rate limits, scheduling, seed limits, torrent creation, drag-and-drop and deletion with confirmation. See `PROTOCOL_MATRIX.md` and `README.md`.
- Independent third-party client interoperability evidence and independent audit.
