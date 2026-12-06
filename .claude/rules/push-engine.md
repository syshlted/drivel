---
paths:
  - "internal/syncengine/engine*.go"
  - "internal/syncengine/backpressure_test.go"
  - "internal/syncengine/coalescer_property_test.go"
  - "internal/syncengine/pushlog_test.go"
  - "internal/fsevent/**"
  - "internal/app/stuckstop_test.go"
  - "internal/vfs/unmount_linux_test.go"
---

# The push engine

*Level 1 brief; `AGENTS.md` has the map. Long form: DESIGN.md §5 (the push path), §7 (concurrency).*

## Where it lives

- `internal/fsevent` — backend-neutral change `Event`/`Op` types (shared by any
  mount backend and the sync engine).

- `internal/syncengine` — outbound push (`Engine`) + inbound pull loop
  (`Downloader`): `changes.list` cursor feed → backing dir, with §4 echo
  suppression and adaptive cadence. M4 adds per-path debounce + a path-hashed
  worker pool with retry/backoff on the push side, §6 conflict copies on the pull
  side, and a bounded drain on shutdown. M6 adds three gates before every content
  push (placeholder → unchanged-content hash → range write), each falling through
  to the whole-file `Put`. M7b adds `reconcile.go`: the initial enumeration sweep
  and the three-way reconcile, owned by the `Downloader` because it owns the cursor.

## Transfer concurrency and `-push-delay`

**Transfer concurrency is two numbers, both per mount**: `-upload-workers`
(config `upload-workers`, default `syncengine.DefaultWorkers` = 4) sizes the
push pool, `-hydrate-workers` (config `hydrate-workers`, default
`hydrate.DefaultWorkers` = 8) caps concurrent lazy fetches. Three things are
load-bearing. **Per mount is a security property, not a layering preference** —
two mounts are two accounts, and a limiter they shared would let either starve the
other and let each time the other's activity off the contention, which is exactly
the cross-mount coupling `app.Validate` exists to prevent; there is no process-wide
budget and adding one would be the only process-global mutable state in the tree.
**An explicit `0` is refused at both boundaries**, because `max-deletes = 0` means
"no limit" in the same config file, so reading `upload-workers = 0` as "use the
default" is M8 rule 6's failure in a new place — and because `hydrate.New` must
clamp `<= 0` regardless, since a zero-capacity channel blocks the first fetch
forever. And **the hydration bound is a fix, not a knob**: before it, a `grep -r`
over a lazy tree issued one download per file simultaneously, so bounding it
changes lazy-mode behaviour by design.

The push pool's own concurrency is still `workerFor(ev.Path, …)` — same path, same
worker, ordered — so no setting makes same-path writes concurrent. Raising the
count buys latency-hiding and not bandwidth (one HTTP/3 connection, one congestion
window), costs a chunk buffer per in-flight upload, and past the provider's
throttle threshold costs quota for nothing — the M7c 97x measurement is the
evidence. **Until 2026-10-16 it bought nothing at all on Drive**, because
`gdrive.Put` held the provider's `d.mu` across its transfer, so four workers
queued on one mutex; the sentence above was describing an engine whose provider
undid it. A backend is free to serialise itself and the engine cannot tell — see
"Plugin architecture" rule 1 for the general version of that — so a new backend's
`Put` has to be read for this, not assumed. **The inbound pull loop is still serial and has no knob**, deliberately:
concurrency there is not a parameter but a change to the `forget` map, the
cursor-advance ordering and per-path ordering within a page. Anyone adding a
"download-workers" name must not point it at hydration — the two are different
pools. The right default is ultimately the *provider's* to suggest (they cap
up/down differently); nothing crosses the seam for that yet.

**`-push-delay D` (config `push-delay`, fstab `push-delay=D`, default 300ms) is
*when* a change is pushed, as the two counts above are *how many at once*.** It is
the engine's per-path coalescing window (`syncengine.Config.Debounce`), and three
things about it are load-bearing. **The default is short because what it merges is
already coarse** — `OpWrite` is emitted once per *close*, not once per `write(2)`,
and since 2026-10-18 a *new* file's `OpCreate` is emitted at its handle's first
`Flush` (the close that `close(2)` waits for) instead of by `Create`, so a 50 GB
copy arrives as **one event** — not `Release`, which Linux sends in the
background after close returns and FreeBSD may hold until the vnode goes
inactive, which the FreeBSD fleet run caught as a file never announced — and
the window is merging an edit's few closes rather than batching a transfer; anyone reasoning about this as
if writes streamed will get every trade-off backwards. **A trailing timer re-armed
by every later change cannot bound how long a path is held**, so there is a
max-wait deadline measured from the change that made the path pending
(`maxWaitFactor`, ten times the delay) — without it a path touched inside every
window is never dispatched while the mount is up, and a long delay makes that easy
to reach, which is why the bound is not separable from the flag. And **an explicit
`0` is refused at all three boundaries**, because `New` would substitute the
default behind the user — M8 rule 6, the same reasoning as the pool sizes.

Two things it does not do, and the docs say so rather than implying otherwise. **A
file held open and never closed emits no event at any setting**, so it is invisible
to the push path until it is closed and is otherwise reached only by the M7b sweep
— that is push-on-close, not a tuning gap. And **a longer window makes §6 conflict
copies more likely, not less**, since it leaves more time for the remote to diverge
before the push lands: deferral buys quota and back-pressure headroom, never
conflict resolution. Do not let a later session "simplify" the echo/baseline
machinery on the opposite premise.

## Back-pressure (M27 item 1)

1. **Back-pressure is reported on the state *transition*, and hysteresis is what
   makes that possible.** `backpressure` in `engine.go` is driven from
   `dispatch`, because that is **where the blocking happens** — a depth sampled
   in `vfs.node.emit` cannot tell a full worker queue from a slow provider. One
   line entering an episode (depth, the 1024 + workers×64 bound,
   `-upload-workers`, `-push-delay`), one leaving it. **In steady saturation
   every dispatch finds room the instant a worker frees a slot and then refills
   it**, so a report keyed on "did this send block?" is the ten-thousand-line log
   this replaces — a mutation removing the episode check produced **101 reports
   where 1 was wanted**. **The event that ends an episode is the one that never
   arrives** — the copy finishes, the queues drain, nothing dispatches again — so
   a sampler (`satSample`, 1s) is armed *only while saturated*. It samples; it
   never reports on a tick. And **1280 is the best case, not the bound a workload
   meets**: paths are hashed to workers, so a burst landing mostly on one blocks
   at `eventBuffer + 64` while the others idle — it printed "646 of 1280" the
   first time it ran, which is why the line reports the depth reached rather than
   claiming the queue is full.

   **The episode ends when the coalescer has nothing left to dispatch and no
   dispatch has waited since the last tick — not at a fraction of the bound, and
   that is MC-12's correction (2026-10-14).** The shipped rule ended an episode
   below a quarter of the bound, which a bulk copy is *always* under: a burst
   plateaus at ~254 queued against the 320 that rule wants, because the backlog
   is not in the queues at all — it sits in the coalescer's debounce map, which
   `depth` did not look at. So the clear condition held for a whole 35-minute
   drain and the report flapped: **113 episodes and 112 clears over 413
   uploads**, every "cleared" line naming 253 events still queued. The new first
   condition cannot oscillate (nothing to dispatch ⇒ nothing can block until new
   events arrive) and the second keeps a slow provider inside one episode; the
   entering line now reports both halves ("256 of 1280 event(s) queued, 846
   awaiting dispatch"), and the second number is the one worth reading. **A slow
   trickle against a saturated pool still reports repeatedly, and truthfully** —
   those are separate episodes.

   Two things not to repeat. **MC-36's "exactly one line per client" does not
   survive this** — the same shape flaps under the shipped rule (15 clears in
   the regression test), its logs are gone, and nothing in the harness was
   counting the lines, which `logcount.sh` now does. And **the one test that
   drove the episode check used an unbuffered event channel**, the single
   geometry where a fraction-of-the-bound rule behaves, because it made the lone
   worker queue the bound; it is buffered as production is now. A log assertion
   is only as good as the geometry it runs in.

## Shutdown

**A shutdown now overtakes a blocked dispatch (2026-10-17)**, which this section
listed as the second thing M27 did not close. The send into a worker queue is
still unconditional *while running* — dropping is what the bound exists to
prevent — but `Engine.BeginShutdown` arms an abort `drainTimeout` after the
shutdown *request* (`app.Run` calls it from `ctx.Done()`; `Run` calls it at loop
exit too), and a send still blocked then gives up. The request and not
`close(events)` is the only usable start: with the run loop parked, FUSE
requests park in `vfs.node.emit`, so the unmount cannot complete and
`close(events)` is never reached. What is shed goes to the repair bucket in **one**
commit (`state.OweRepairs` — a stuck provider can leave a thousand events) and
makes `DrainedCleanly` false, so the unclean-shutdown mark stays and the next
start sweeps. It needed a second fix below it that nothing had seen: **`vfs.Serve`
tried `Unmount` exactly once**, and the EBUSY from a request still in emit made
it final, so `server.Wait` waited forever even after the engine let go — it now
retries every second while the mount is still being served.
`TestAStopEndsWhileTheProviderIsNotAnswering` is the whole chain over a real
mount (1435 events shed, unmounted on attempt 3, 4.5s);
`TestShutdownOvertakesABlockedDispatch` and `TestABusyUnmountIsRetried` are the
halves, each mutation-checked. **An in-flight provider call that ignores its
cancelled context is bounded too**, without the per-attempt deadline §6
declines: after the drain deadline cancels the workers, Run waits
`abandonGrace` (5s) more and then returns with them still running, the stop
unclean (the mark stays, so the next start sweeps), and a plugin backend's call
ended when `Close` kills the backend.
`TestADrainDoesNotWaitForeverOnACallThatIgnoresCancellation` is the assertion.
