# Security policy

BloodSwarm is an alpha prerelease. It has not had an independent security audit. Do not treat it as anonymous: zero file uploads do not hide your address from peers or trackers, and the VPN interface selector is not proof of your public IP address.

## Reporting a problem

Report suspected vulnerabilities privately through GitHub's security advisory feature for this repository (Security -> Report a vulnerability). Include the affected version, a description, and steps to reproduce with synthetic data. Do not include real magnets, tracker passkeys, VPN configuration, credentials or personal paths.

## Security model in this build

- The app runs unprivileged and needs no root, daemon or permanent network service. Startup is offline. The UI and detached hidden worker are one executable; the UI never downloads on its own thread. Nothing is installed for autostart.
- **Strictly download-only.** The peer wire sender is allow-listed to `INTERESTED`, `NOT_INTERESTED`, `REQUEST` and `CANCEL`; `PIECE`, `HAVE`, `BITFIELD`, `EXTENDED`, `CHOKE` and `UNCHOKE` are refused by `peer.send_download_msg`. Handshake reserved bits are zero. There is no incoming peer listener (`listen`/`accept` absent from engine metadata worker), no PEX, LSD, UPnP, NAT-PMP or web seed. Incoming `REQUEST` is counted and ignored. Settings/CLI/state have no upload or seeding options.
- **Metadata.** Magnet and bare-hash retrieval sends only BEP 10 handshake and `ut_metadata` requests; metadata is verified against every supplied hash and never served; unsupported extensions are ignored; private torrents disable public discovery.
- **Optional DHT.** Public DHT is off by default. An explicit per-job action on a confirmed public bare hash may send outbound BEP 5 `get_peers` queries with BEP 43 `ro=1` through the validated tunnel. BloodSwarm does not announce, answer incoming DHT queries, or open a DHT listener.
- **Tracker honesty.** Announces send `uploaded=0` and `port=0`. `left` is whole-torrent remaining bytes. `event=completed` is sent only for a newly finished entire torrent. Production accepts HTTPS with OpenSSL certificate/hostname verification and BEP 15 UDP; HTTP/private-address test policy is confined to the isolated harness and cannot be enabled from UI or saved settings.
- **Network policy.** Production requires a selected genuine tunnel (`tun`/`tap`/`wireguard`/`ppp`) that is UP with IPv4, effective full-tunnel routing (main-table default/def1 or policy routing whose lookups egress the tunnel) and a successful `SO_BINDTODEVICE` bind. A default route that exists only in an unused table is refused. Ethernet/Wi-Fi/bridge/veth/dummy/loopback/ipip and default-route interfaces are refused before DNS or sockets. Sockets bind device and local address; DNS is bound UDP A-only. The tunnel is revalidated every second; protection loss closes peers and stops networking immediately with zero payload.
- **Worker lifecycle.** Worker directories and request/status files are owner-only. The worker watches its UI parent and cancels on parent death. Queue concurrency is bounded 1–4. Verified partial staging is preserved for recheck/resume; crash and corrupt pieces are re-hashed before trust.
- **Completion.** Verified staged files are `fsync`ed and renamed; existing destination files are refused; peers get `NOT_INTERESTED` and are closed; network activity stops; completed jobs never seed and nothing serves on restart.
- **Parsers and paths.** Torrents, magnets, tracker replies and filenames are untrusted. Bencode/metainfo/metadata parsing is bounded; paths reject traversal, absolute paths, NUL, `.`/`..` and empty components.
- **State files.** Owner-only permissions under XDG paths. Full magnets are not stored; tracker query strings are masked in the interface.
- **Third-party native code.** System libraries (OpenSSL, graphics/input/font) and bundled `wgpu-native` v29 only. OpenSSL certificate and hostname verification is configured for HTTPS trackers. libtorrent is a test dependency only and is not linked or shipped.

## Known security limitations

- Real commercial VPN provider behavior (specific tunnel setup, provider kill-switch, live public-IP leak measurement) is **not verified**; isolated genuine `tun0` tests cover policy/TLS/revalidation logic only.
- Real OS suspend/wake is not verified.
- The local file picker shells out to `kdialog` without a shell; arguments are passed as data.
- Desktop trust depends on KDE and GVfs support. The installer sets the executable bit and attempts `metadata::trusted=true`; if KDE still asks, use the launcher's Allow Launching action.

## Supported versions

Only the latest published prerelease receives fixes. There is no LTS branch.
