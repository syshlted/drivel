---
paths:
  - "internal/transport/**"
  - "scripts/multiclient/mc44*"
---

# Transport: HTTP/3 with HTTP/2 fallback

*Level 1 brief; `AGENTS.md` has the map. Long form: DESIGN.md §2.6.*

## Transport

All Drive traffic goes over **HTTP/3** (QUIC), required by project decision. Go 1.27
stdlib has no HTTP/3 client — use `github.com/quic-go/quic-go` (`http3.Transport`).
It's HTTP/3-*preferred*: fall back to HTTP/2 when the QUIC/UDP dial fails. The
transport sits **below** OAuth — pass the client via `option.WithHTTPClient` and fold
the token source into `oauth2.Transport{Base: ...}`; do **not** also pass
`WithTokenSource` (conflicts). See DESIGN.md §2.6.

**The downgrade is per host and it expires — `h3Retry`, 5 minutes — and the
expiry is the part that was missing.** Remembering a host QUIC could not reach is
necessary, because without it every request pays a failed dial; remembering it
*forever* meant one transient block downgraded the process permanently, which
MC-44 measured on 2026-10-13: UDP/443 dropped for forty seconds and restored, and
all 15 requests in the 29 seconds afterwards stayed on HTTP/2, with HTTP/3 never
retried again. Over an fstab mount that runs for weeks, that is a blip defeating a project
requirement. Three things are load-bearing. **Only a failure re-arms the window**,
so recovery needs no second mechanism — a "clear the mark on success" path was
written, mutation-tested and deleted, because nothing could assert it: once the
window lapses, a successful probe simply leaves it lapsed. **The window is a cost
ceiling, not a guess** at how long a network stays broken: a re-probe costs at most
one failed dial per window per host, bounded by `h3HandshakeIdle`, and no FUSE
operation is behind it because §2.1 keeps the network off that path. And **`now` is
injectable** so the window is testable without sleeping through it. **Recovery
latency is "the rest of the current window", not a function of when the network came
back** — verified at the shipped 5 minutes, where a block lifted 285s into a window
gave HTTP/3 back 15.4s later.

**How fast the fallback fires depends on whether a connection already existed, and
the two answers are six times apart.** A `drop` on the local output hook is reported
to the sender as `EPERM`, so it fails in milliseconds — that is the 203ms the cgroup
run measured, and it is a property of the block, not of the transport. The blackhole
shape ran on 2026-10-13 (two netns across a veth, the drop on the far side, so the
packets leave and nothing answers) and split in two:

- **mid-session, 30.1s** — the in-flight request is on an established connection,
  nothing tells quic-go the peer stopped hearing it, and it retransmits until the
  idle timer fires. That is `MaxIdleTimeout`, which this transport had left to
  quic-go's `protocol.DefaultIdleTimeout`.
- **at startup, 5.0s** — `HandshakeIdleTimeout`, and the same for every re-probe,
  which is a fresh dial by then: holding the blackhole for 320s cost 5.02s at
  startup, 5.01s for the one re-probe and nothing for the other 101 requests.

Either way the request *completes* over HTTP/2 and nothing above the transport sees
an error: in a 433-second run exactly one request of 131 took longer than 100ms.
These notes claimed the handshake number for both shapes until the run. All three
timeouts are now named constants (`h3HandshakeIdle`, `h3MaxIdle`, `h3KeepAlive`)
pinned by `TestNewPinsTheQUICTimeouts` — `h3MaxIdle` is the 30s that was already in
force, so **this pins a measured number rather than changing one**, and a quic-go
default bump can no longer move it silently. Lowering it is the only direction with
any effect (the live value is `min(ours, the peer's)`) and it costs keep-alive
packets on every healthy mount, because the ping interval is
`min(KeepAlivePeriod, idleTimeout/2)` — so `h3KeepAlive` is a ceiling on the rate,
15s in practice, not the rate itself.

**What HTTP/3 costs here is CPU and not throughput, and the ratio is ten to one**
(MC-44's throughput half, 2026-10-13: five alternating pairs of a 64 MiB upload
and download through `gdrive.Put`/`Get` against the live rig, protocol forced by
dropping UDP/443 for the run's cgroup and *attributed* by nftables counters rather
than assumed — `scripts/multiclient/mc44-throughput.sh`). Upload cost **2.00
ms/MiB on HTTP/2 against 20.50 on HTTP/3**, download 6.10 against 13.10, and these
do not overlap across the ten runs where the throughput columns overlap entirely:
upload medians were 4.16 against 4.07 MiB/s with 64 MiB taking 15–17s every single
time, so **Drive is the limiter and the protocol is invisible in the transfer
rate**. Three things not to misread. **The download spread is Drive's and not the
protocol's** — it varies twofold between consecutive runs of *one* protocol
(25.50–53.98 against 14.80–43.31), which is why the harness alternates and reports
a median of five; a single sample each reads as a clean 2:1 win for whichever one
got lucky, and the first run of this did exactly that. **The difference, not the
ratio, is the protocol's** on the download leg, because the probe's own MD5 is a
constant in both: 18.5 ms/MiB up and 7.0 down. And **this prices the requirement
rather than overturning it** — §2.6's rationale is connection reuse, 0-RTT and
head-of-line blocking across *many small requests*, which a two-stream bulk
transfer does not test; what the run removes is any bulk-throughput advantage to
point at, so the argument for HTTP/3 has to be made on the poll loop. 1.3s of CPU
per 64 MiB upload is ~8% of one core at the 4 MiB/s Drive allows, against 0.8%.

## Where it lives

- `internal/transport` — HTTP/3 (QUIC) client with HTTP/2 fallback, injected into the
  Drive provider (M2). See DESIGN.md §2.6.
