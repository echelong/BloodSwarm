# Benchmark v0.3.0-alpha.1

Controlled single-host comparison: BloodSwarm worker engine vs libtorrent 2.1.3 reference client on the same seeded torrent, tracker, proxy and isolated network.

## Setup

- Command: `BS_BENCH_DIR=/tmp/bs-bench5 BLOODSWARM_REF_PYTHON=/tmp/refclient-venv/bin/python tests/independent/run_benchmark.sh`
- Raw evidence: [`benchmark-v0.3.0-alpha.1.json`](benchmark-v0.3.0-alpha.1.json)
- Host: AMD Ryzen 7 3700X, Linux 7.3.11, isolated `unshare -rn` namespace.
- Fixture: 16 MiB (16,777,216 B), one file, piece length 262,144 B, 64 pieces, SHA-256 verified after each run.
- Swarm: one unmodified libtorrent 2.1.3.0 seeder in seed mode; a protocol-aware parent TCP proxy at `10.99.0.4`; tracker returns the proxy peer to the client and empty peers to the seeder so the seeder does not connect to itself.
- Same proxy throttle applies to both clients per mode. Each client runs in its own client netns over genuine TUN `tun0`, alternative route `alt0` monitored, `SO_BINDTODEVICE` on `tun0`.
- Process resource figures come from `/usr/bin/time`-style measurements (`max_rss_kb`, user/sys time) and client reports. Zero-payload checks are per client run and per seeder counters.

## Measured results

| Mode | Client | Engine elapsed | Avg speed | Peak speed | Process wall | User CPU | Sys CPU | Max RSS | SHA-256 | Payload upload |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---|
| throttle 4,000,000 B/s | BloodSwarm 0.3.0 worker | 5,539 ms | 3,028,925 B/s | 10,037,628 B/s | 6.0 s | 0.24 s | 0.11 s | 14,432 KB | ok | 0 B |
| throttle 4,000,000 B/s | libtorrent 2.1.3 | 4,962 ms | 3,380,969 B/s | not reported | 5.1 s | 0.11 s | 0.12 s | 28,144 KB | ok | 0 B |
| uncapped | BloodSwarm 0.3.0 worker | 247 ms | 67,923,951 B/s | 67,923,951 B/s | 0.5 s | 0.13 s | 0.04 s | 14,512 KB | ok | 0 B |
| uncapped | libtorrent 2.1.3 | 738 ms | 22,710,161 B/s | not reported | 0.87 s | 0.08 s | 0.08 s | 28,064 KB | ok | 0 B |

Both seeder runs transferred 16,777,216 payload bytes per client (cumulative seeder payload upload went 16,777,216 -> 33,554,432 B). BloodSwarm worker reports `state=2`, `completed_reported=1`, `listening_sockets=0`, `file_payload_bytes_sent=0` in both modes.

## Interpretation and limits

- On the throttled link, libtorrent finished 0.577 s sooner in engine elapsed time (4.962 s vs 5.539 s); BloodSwarm used about half the peak RSS (14.4 MB vs 28.1 MB). This is not a throughput win for BloodSwarm at the throttle.
- In the uncapped run, BloodSwarm's worker finished the 16 MiB fixture in 247 ms vs libtorrent's 738 ms in this single run; this reflects pipeline/loopback scheduling on one host and should not be generalized to public swarms.
- Throttling was applied at the TCP proxy on the seeder->client stream, not via kernel traffic shaping; peaks above the throttle show burst buffering.
- Single run per cell, one seeder, loopback-style TUN, no real VPN and no WAN latency/loss. No claim is made about public-swarm performance.
