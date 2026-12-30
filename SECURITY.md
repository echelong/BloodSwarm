# Security policy

BloodSwarm is an alpha prerelease. It has not had an independent security audit. Do not treat it as anonymous: zero file uploads do not hide your address from peers or trackers, and the VPN interface selector is not proof of your public IP address.

## Reporting a problem

Report suspected vulnerabilities privately through GitHub's security advisory feature for this repository (Security -> Report a vulnerability). Include the affected version, a description, and steps to reproduce with synthetic data. Do not include real magnets, tracker passkeys, VPN configuration, credentials or personal paths.

## Security model in this build

- The app runs unprivileged and needs no root, daemon or permanent network service. Startup is offline. The renderer and UI run in one process. Nothing is installed for autostart.
- **Strictly download-only.** The peer wire sender is allow-listed to `INTERESTED`, `NOT_INTERESTED`, `REQUEST` and `CANCEL`; `PIECE`, `HAVE`, `BITFIELD`, `EXTENDED`, `CHOKE` and `UNCHOKE` are refused by `peer.send_download_msg`. Handshake reserved bits are zero. There is no incoming peer listener (`listen`/`accept` absent from the engine), no DHT, PEX, LSD, UPnP, NAT-PMP, web seed or metadata exchange. Incoming `REQUEST` is counted and ignored. Settings/CLI/state have no upload or seeding options.
- **Tracker honesty.** Announces send `uploaded=0` and `port=0`; completion sends `event=completed` with `uploaded=0`.
- **Network policy.** Production requires a selected non-loopback, non-default-route IPv4 interface. The engine refuses before DNS or sockets otherwise; sockets use `SO_BINDTODEVICE`, bind the selected local address and `TCP_SYNCNT=3`; production policy rejects private/loopback endpoints and requires HTTPS trackers. Test-only HTTP/private-address policy is confined to the isolated verification harness and cannot be enabled from UI or saved settings.
- **Completion.** Verified staged files are `fsync`ed and renamed; existing destination files are refused; peers get `NOT_INTERESTED` and are closed; network activity stops; completed jobs never seed and nothing serves on restart.
- **Parsers and paths.** Torrents, magnets, tracker replies and filenames are untrusted. Bencode parsing is bounded. Metainfo paths reject traversal, absolute paths, NUL, `.`/`..` and empty components; tests cover unsafe paths and bad piece lengths.
- **State files.** Owner-only permissions under XDG paths. Full magnets are not stored; tracker query strings are masked in the interface.
- **Third-party native code.** System libraries (OpenSSL, graphics/input/font) and bundled `wgpu-native` v29 only. OpenSSL certificate and hostname verification is configured for the HTTPS tracker client. libtorrent is a test dependency only and is not linked or shipped.

## Known security limitations

- Real VPN tunnel behavior (HTTPS tracker, bound DNS, live leak measurement, tunnel-loss watcher) is **not verified**; no watcher stops transfers on interface loss.
- Asynchronous disk writes and parallel verification are not implemented; disk writes happen inline.
- The local file picker shells out to `kdialog` without a shell; arguments are passed as data.
- Desktop trust depends on KDE and GVfs support. The installer sets the executable bit and attempts `metadata::trusted=true`; if KDE still asks, use the launcher's Allow Launching action.

## Supported versions

Only the latest published prerelease receives fixes. There is no LTS branch.
