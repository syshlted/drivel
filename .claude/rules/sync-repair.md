---
paths:
  - "internal/syncengine/refetch*.go"
  - "internal/syncengine/repair_test.go"
  - "internal/syncengine/lostpush_test.go"
  - "internal/syncengine/reconcile.go"
  - "internal/syncengine/engine.go"
  - "internal/state/repair_test.go"
  - "internal/state/refetch_test.go"
  - "internal/app/unclean_test.go"
  - "scripts/multiclient/mc40b*"
---

# Sync repair: abandoned and lost pushes, failed downloads (M27)

*Level 1 brief; `AGENTS.md` has the map. Long form: DESIGN.md §9, M27.*

## The sync path's two silences (M27)

Two places the engine did the right thing and told nobody, and — since part 4 —
one place it did the right thing and nothing else could tell. Each fix lives
where the fact already was; none is a verbosity knob (M25 rule 1 — `-debug` is
go-fuse's protocol trace and must never come to mean two things). Items 1–3 are
the shipped milestone; 4 closed its one known gap on 2026-10-16.

*Item 1, back-pressure, is in the `push-engine` brief.*

2. **An abandoned push records its PATH, and a bare flag would have repaired
   nothing.** This is the correction worth keeping: DESIGN.md's original entry
   said the repair already existed because "the local walk re-pushes a file that
   diverged from its baseline". It does not. `pushLocalOnly` is the *new locally*
   row and **skips every path that has an echo**, while an abandoned push is
   almost always a rewrite of a file that has one — whose baseline still
   describes exactly what the remote holds, so the remote pass matches the echo
   and correctly does nothing. Measured before the fix; pinned by
   `TestSweepRepushesAnAbandonedWriteToAnAlreadySyncedFile`, which fails with
   `pushes = []` the moment the pass is removed.

   So `internal/state` has a `repair` bucket (path → when first abandoned),
   written by `Engine.oweRepair` and consumed by `pushOwedRepairs`, which runs in
   `runSweep` **before** the walk — a repair that succeeds writes a fresh echo,
   so the walk then skips the path for the ordinary reason. Four rules:
   `OweRepair` **compares before writing** (the non-retryable branch gives up
   after *one* attempt, so a permission failure over a large tree abandons as
   fast as the engine can push); the record is cleared **before** the push, never
   after, because `Push` is synchronous and re-records its own debt if it gives
   up again; the record is **a path, not an operation and not content**, which is
   what keeps it from being the persistent outbound queue the design declines —
   `repairEvent` re-derives the event from the backing file (gone ⇒ drop,
   directory ⇒ `OpMkdir`, placeholder or special ⇒ drop, else whole-file
   `OpWrite` with nil extents); and **a rename is owed at its destination**.

3. **Nothing starts a sweep on the spot.** `armRepairSweep` sets a deadline
   `repairDelay` (5m) out and says so; a repair sweep that leaves the debt
   standing doubles it to a ceiling of 80 minutes, so an enumerable-but-failing
   backend is not swept every five minutes forever. **`-sweep-interval 0` honours
   a repair sweep** — `0` means "do not poll", not "never repair" — which is why
   `runWithoutFeed` no longer returns at interval 0 but idles, waking at
   `repairDelay` to re-read the bucket. A poll rather than a notification on
   purpose: the two halves share the state store and nothing else, the record
   must be read after a restart anyway, and a callback would write `nextSweep`
   from a worker goroutine when it is single-goroutine state by design.

4. **A push LOST is not a push abandoned, and the boundary between them is
   process start** (part 4, 2026-10-16). MC-40 measured the gap on 2026-10-13:
   a path is recorded when a push *gives up*, and giving up is code — `kill -9`
   runs none, so the repair bucket is empty, and a rewrite of an already-synced
   file then has an echo that `pushLocalOnly` skipped on and that the remote pass
   matches, so no row of the reconcile table proposed it. 44 sweeps over 7
   minutes changed nothing, which made **a crash strictly worse than an
   outage**. Recording the debt *before* the push would close it and stays
   declined: that is the persistent outbound queue §12 prices, and it doubles
   every push's commit count. What shipped is `repushDiverged`, a second row in
   the walk reading the fingerprint M18 already stores
   (`state.Echo.LocalSize`/`LocalMTime`, which `matchesBaseline` reads for the
   delete rows) — one `os.Stat` on a walk that already visits every file, and it
   covers the power cut, the OOM kill, the drain that timed out, the backing
   file written while the mount was down, and a §6 *local newer* resolution,
   which leaves the local edit for an uploader a restart has forgotten. One comparison serves both directions
   (`fingerprintDiverged`), because a push row and a delete row disagreeing about
   whether a file changed is a bug waiting to be written.

   Four things narrow it and none is optional. **The local mtime must predate
   `Downloader.openedAt`** — a write this process received is the engine's to
   finish (debounce map, worker queue, in flight, repair bucket) and nothing is
   silently lost inside one process lifetime, since `vfs.node.emit` blocks rather
   than drops; without the bound the row re-uploads a file a long copy is still
   writing once per sweep, which on a feedless backend is once per *poll*
   interval, and push-on-close would stop deciding when a held-open file is sent.
   Its cost is that an out-of-band write under a live mount waits for a restart or
   `-resync`; a quiet period was weighed instead and had no defensible constant.
   **A baseline with no fingerprint is neither a match nor a mismatch** — counted
   in the summary and skipped, because guessing "diverged" costs an upload and a
   commit for every path in the tree where the delete rows' guess is bounded by
   `-max-deletes`. **Only a path the sweep listed** (an unlisted one is the delete
   pass's, which has more to go on). **Never a path the sweep could not settle**
   — a failed download or conflict copy leaves the remote side unknown, and a
   whole-file `Put` over it publishes one side of a conflict with no copy of the
   other — nor one `pushOwedRepairs` already claimed, which is why `applyPage`
   and the repair pass both feed the same `noRepush` set.

   **M6 gate 3 now records the baseline it verified, and without that the row
   cannot converge.** A metadata-only change (a touch, a save of identical
   content) moves the mtime without moving a byte, so the row proposes a push,
   the gate sends nothing, and the mismatch used to survive for the next sweep:
   one full-file hash per mount forever, and a whole upload per mount below
   `hashSkipMinSize`. One commit per skipped push settles it — the same budget a
   push that uploads already has, so §12's ratchet is argued rather than crossed.
   `TestARepushedMetadataChangeSettlesAfterOneSweep` is the only place both
   halves are visible at once.

   **The row only runs inside a sweep, and until 2026-10-17 nothing started one
   after a crash on a provider with a feed.** `startFeed` swept for a resume, no
   cursor, `-resync`, an owed repair or an overdue interval — none of which a
   `kill -9` produces — so on Drive a lost push waited up to `-sweep-interval`
   and at `0` waited forever; MC-40b's legs never saw it because SFTP sweeps on
   every start. The fix is an **unclean-shutdown mark** (`state.SetRunning`/
   `ClearRunning`, the `running` key in the sweep bucket): `Mount.Run` sets it
   before anything can emit and clears it only when the inbound loop stopped in
   time **and** `Engine.DrainedCleanly` — a drain that hit its deadline aborted
   uploads, which are lost pushes too. `Open` reads it (zero commits) into
   `ReconcileOptions.Unclean`. Two commits per mount *lifetime*, which is why it
   is not §12's persistent outbound queue. After a *clean* stop an out-of-band
   write to the backing tree still waits for a scheduled sweep or `-resync`; that
   is deliberate, since sweeping every start is the cost the mark exists to avoid.
   `internal/app/unclean_test.go` is the pair, and the first fails with the
   trigger removed.

   **Re-run live on 2026-10-16, on both backends, and it is the A/B that is the
   evidence** — the defect is a *silence*, so one leg establishes nothing.
   `scripts/multiclient/mc40b-lostpush.sh` takes the build that crashes and the
   build that comes back up as separate arguments and was run three times over a
   tmpfs SFTP rig, killing a 256 MiB rewrite at a measured 25% of its upload:
   pre-fix, **39 sweeps and no repair**; fixed, **the first sweep, 3s**; crashed
   on the old build and restarted on the new one, **2s** — the shape a user
   meets, and the one that shows the row reading a state DB an older build wrote,
   which it can because `LocalSize`/`LocalMTime` have been stored since M18.
   Exactly **one** repush in each repaired leg, and the repair bucket empty in
   all three, which is the premise. `mc40b-drive.sh` carries the two halves only
   Drive can answer, both passing: the re-push **updates the object** rather than
   growing a second one at the path — one object, not two, which answers MC-40's
   duplicate half for the repair path — and a metadata-only divergence **settles
   after one pass** (one repush, one gate-3 skip, no upload, the remote
   untouched), with a genuinely changed file re-pushed in the same run as the
   control. Both rigs were interrupted mid-transfer, and the evidence is
   per backend: the temporary's size on SFTP, and 32.6 MiB of a 64 MiB rewrite
   already taken by the backend on Drive. Two things the rigs cost to learn: an orphaned backend must be
   identified by **parentage**, since every live client has a `plugin-serve` of
   its own and a command-line pattern also matches the shell doing the matching;
   and `/proc/<pid>/io` cannot see a Drive upload at all, because QUIC sends with
   `sendmsg` and `wchar` counts the write family — a complete 64 MiB upload moved
   it 0.10 MiB, while the backend's `rchar` tracked it exactly.

5. **A failed inbound apply is retried by path, from the pull loop, with no
   sweep** (part 5, 2026-10-17 — MC-46's finding). The cursor still advances
   past a page with a failure in it, **and must**: holding it for one change
   that can never apply (a full disk, a refused name) stops inbound sync for
   every path, for good. So the path goes into `internal/state`'s `refetch`
   bucket and `refetch.go` retries it `refetchDelay` (1m) later, doubling to
   64m, at once after a restart. Four rules. **A retry `Stat`s the path and
   applies what the remote holds *now*** through the feed's own `apply` —
   never a replay of the failed change, which is why the record holds no
   version. **A removal is never recorded**, nor does a retry that finds the
   path gone touch anything local: re-applying a deletion later deletes
   whatever is there by then, which may be unpushed work — part 2's
   abandoned-deletion rule from the inbound side. **It runs on the pull loop's
   goroutine, between polls**, so it cannot interleave with a feed apply.
   And **`SetEcho`, `ForgetMany` and `ForgetDeleted` discharge it inside the
   transaction they already commit**, so a retry that downloads costs one
   commit and §12's ratchet does not move; a push's `SetEcho` discharging it
   is right too, since the retry would have found that echo and done
   nothing. `RenameSubtree` carries it. Real ENOSPC ran on 2026-10-18 over
   SFTP (a full tmpfs backing store, byte-identical once it grew), but there
   the sweep retries first, so the feed path's live half is still unrun.

**An abandoned deletion is repaired since 2026-10-20, through the delete pass
and not by a re-push.** It used to be the one thing M27 did not close: no local
content to re-send, and nothing inferred it later, because the M7b table's third
row ("baseline present, local absent, remote present ⇒ delete remotely") was
never implemented — `apply` returns on the echo match before it looks at the
local side. That row now exists (`goneHere` records it from the listing,
`deleteHere` acts on it in `applyDeletes`), so a deletion made while drivel was
down propagates too. `repairPathOf` records a deletion's path only so a repair
sweep falls due; the repair pass drops it for being absent. See "Enumeration &
reconcile" rule 7.

## Status

M27 the sync path's two silences **shipped 2026-10-12, part 4 added
2026-10-16, part 5 2026-10-17**: back-pressure is reported, an abandoned push is
repaired rather than forgotten, a push *lost* to a crash is found by the next
sweep, and a failed download is retried by the pull loop. See
"The sync path's two silences" below for the invariants.
