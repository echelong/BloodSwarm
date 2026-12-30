# Security policy

BloodSwarm is an alpha prerelease. It has not had an independent security audit. Do not deploy it for anonymous or public BitTorrent traffic, and do not treat the VPN interface selector as proof of your public IP address.

## Reporting a problem

Report suspected vulnerabilities privately through GitHub's security advisory feature for this repository (Security -> Report a vulnerability). Include the affected version, a description, and steps to reproduce with synthetic data. Do not include real magnets, tracker passkeys, VPN configuration, credentials or personal paths.

## Security model in this build

- The app runs unprivileged and needs no root, daemon or permanent network service.
- Startup is offline. The renderer and UI run in one process. Nothing is installed for autostart.
- No internet peer, tracker, DHT, PEX, metadata or discovery code path is enabled. The app opens outbound sockets only for a local interface bind validation on an interface you explicitly select, and for the isolated local test (`socketpair(AF_UNIX)`), which has no network address.
- Local test mode accepts no user torrent input. It generates a fresh random file and torrent, uses a private temporary directory, verifies every piece, compares the committed SHA-256, and removes its temporary files.
- Imported torrents, magnets, tracker replies and filenames are treated as untrusted. Bencode parsing is bounded. Paths are checked for traversal, absolute paths, NUL bytes, `.`/`..` and empty components; build/parse tests cover unsafe paths and bad piece lengths.
- State files are written under XDG directories with owner-only permissions. Full magnets are not stored; tracker query strings are masked in the interface.
- Third-party native code is limited to system libraries (OpenSSL, graphics/input/font libraries) and the bundled `wgpu-native` v29 shared library. System TLS uses OpenSSL certificate and hostname verification when an internet TLS path is added. No internet TLS path exists in this prerelease.

## Known security limitations

- Internet transport policy (binding trackers, peers, DNS and UDP to the selected tunnel, rejecting private/link-local/impossible endpoints, tunnel-loss stop, DNS leak prevention) is designed and documented in `THREAT_MODEL.md` but is **not implemented**. The app stays offline for internet jobs.
- Symlink-safe directory-relative file operations for downloading arbitrary torrent content are not implemented, because internet downloads are not implemented.
- The local file picker shells out to `kdialog` without a shell; arguments are passed as data.
- Desktop trust depends on KDE and GVfs support. The installer sets the executable bit and attempts `metadata::trusted=true`; if KDE still asks, use the desktop launcher's Allow Launching action.

## Supported versions

Only the latest published prerelease receives fixes. There is no LTS branch.
