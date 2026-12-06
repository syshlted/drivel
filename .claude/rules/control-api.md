---
paths:
  - "internal/control/**"
  - "cmd/drivel/ctl*.go"
  - "cmd/drivel/control*.go"
  - "internal/app/control*.go"
  - "internal/syncengine/monitor.go"
  - "internal/syncengine/status*.go"
  - "internal/syncengine/pause*.go"
  - "internal/syncengine/reach_test.go"
  - "docs/dev/control-api.md"
  - "docs/user/control.md"
---

# Control & status API (M14)

*Level 1 brief; `AGENTS.md` has the map. Long form: DESIGN.md §9, M14; the schema is `docs/dev/control-api.md`.*

## Control & status API (M14)

The first compatibility surface with code we do not control. Seven things carry
it; DESIGN.md §9/M14 has the reasoning and the shipped note.

1. **A view, never an authority.** `syncengine.Monitor` is written by the engine,
   the pull loop and the sweep, and read only by `internal/control`. No sync
   decision may read it; if one wants a value that lives there, the value belongs
   in the deciding component and the monitor gets a copy.
2. **A status read never touches the run loop and never calls a provider.** The
   monitor's lock is never held across a send, a provider call or I/O; readers
   take it once per batch; `StatusReader` reads the monitor, `state.Lookup` (one
   read transaction, **zero commits** — §12), an `lstat`, the parent directory for
   conflict copies, and the placeholder xattr. Never a hash.
   `TestStatusIsServedWhileTheRunLoopIsBlocked` is the assertion.
3. **`unknown` is first-class and `synced` is narrow**: a baseline whose M18
   fingerprint still matches. No record, no fingerprint, or a diverged file with
   nothing queued are all `unknown`, with a `detail` saying which. `local-only` is
   the one added value (conflict copies, special files, `.drivel-` temporaries).
   A directory's status is about the directory; there is no roll-up and adding
   one is a new index with its own drift bug — it was decided against.
4. **Pause stops dispatch, never consumption.** While paused the run loop still
   reads and coalesces; content stays in the debounce map (no timers armed),
   structural ops go to an ordered held list, and workers wait at a gate **the
   run loop shuts after it has stopped sending** — the only reason that wait
   cannot back up into `vfs.node.emit` and hang FUSE. A pause request is also
   answered from inside a blocked dispatch. The pull loop, the sweep (between
   pages) and `Engine.Push` wait at the same gate; **hydration does not** (a read
   is a user on the FUSE path), and an in-flight upload finishes. Ends on expiry
   (`for`, default 1h, at most 24h, refused out of range), on overflow
   (`DefaultPauseCap` 10000, loudly), or at shutdown (resume first, then drain).
   Never persisted. **Discarding the held set is not an option**, whatever the
   memory pressure argument.
5. **Shutdown cancels the context the signals cancel** (`context.WithCancelCause`
   under `signal.NotifyContext` in `runMount`), so the three-phase `Close` and
   the bounded drain run unchanged; it answers `202` before draining and logs the
   peer. `TestAnAPIShutdownDrainsLikeASignal` runs both paths over a real mount.
6. **The socket's directory is the authentication.** `$XDG_RUNTIME_DIR/drivel/`
   or `-control-socket`, **no `/tmp` fallback**, an existing directory that is
   not ours and `0700` is refused (never chmod'ed), socket `0600`, peer uid
   checked where the platform reports it (root allowed). A stale socket is
   *connected to first* and unlinked only on `ECONNREFUSED`. `Authorization` is
   accepted and ignored so a token scheme can grow later. **An fstab line gets a
   socket per line, named after the mount**, because each line is its own
   process: `/run/drivel/<uid>/<name>.sock` when the helper *started* as root
   (root makes the directory and chowns it to the `run-as=` account before the
   drop — boot has no `XDG_RUNTIME_DIR`, and `/run/user/<uid>` vanishes at
   logout), else `$XDG_RUNTIME_DIR/drivel/<name>.sock`. Only the parent knows
   which, so it passes the path to the child in `DRIVEL_MOUNT_HELPER_CONTROL`.
7. **The client imports nothing internal.** `cmd/drivel/ctl.go` decodes into its
   own types from the documented schema — it is the acceptance test that a
   stranger's tool can do everything the in-tree one does. If it needs something
   the API does not offer, change the API, not the client.

Reachability is **observed at call sites** (engine attempts, `Changes`,
`StartCursor`, `Enumerate`, the downloader's `Get`, and hydration's `Get` and
body read through `Hydrator.ReportOutcomes` — never its local write) and never
probed; a non-retryable error counts as contact, an hour of silence is
`unknown`. Do not wrap the store to observe it — a wrapper must re-declare every
capability, which is M9 rule 1's trap. **Not merged with the plugin protocol**,
whose trust runs the other way. Profiling over the socket serves the snapshot
profiles only; `profile`, `trace` and `cmdline` are refused there.

## Where it lives

- `internal/control` — M14's server: the control socket (`listen.go`, private
  directory and stale-socket rules), the peer-uid check per platform, the routes,
  the NDJSON stream and the Prometheus adapter. Imports `syncengine` for its
  types and **nothing else of ours**: `cmd/drivel` hands it the open mounts behind
  its own `control.Mount` interface. `wire.go` holds the JSON types, deliberately
  separate from the engine's.

## Status

**M14** control & status API **shipped 2026-10-17**: `drivel mount -control`
opens a unix socket (`internal/control`, HTTP/JSON, `/v1/…`), and `drivel
status|pause|resume|stop` is the first client. See "Control & status API" below
for the invariants. The schema is `docs/dev/control-api.md` — **that file is the
contract, not the Go types**. Off by default; no tree roll-up (per-path status
plus a bounded, name-paged listing of a directory's children). The fstab helper
has it as `-o control`, one socket per line — see rule 6.
