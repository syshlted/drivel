---
paths:
  - "internal/syncengine/tombstone_test.go"
  - "internal/syncengine/removal_test.go"
  - "internal/syncengine/downloader.go"
  - "internal/state/state.go"
  - "internal/state/tombstone_test.go"
  - "scripts/multiclient/mc23*"
---

# Deletions: the tombstone and feed removals

*Level 1 brief; `AGENTS.md` has the map. Long form: DESIGN.md §4.5.*

## Deletions and §4 (the tombstone)

**A delete push drops the one record that can recognise a stale report of what it
deleted, and that is how a client's own `rm -rf` came back** (found live
2026-10-16, fixed the same day; DESIGN.md §4.5). §4's loop breaker compares an
inbound change against the baseline for that path — so when the baseline is
*gone*, Drive's lagging `trashed` flag on a trashed folder's child reads as an
ordinary remote create. A deletion therefore leaves a **tombstone** (`internal/
state`, its own bucket: the `Echo` it removed plus when it removed it), and the
inbound path applies §4's own test to it for `tombstoneWindow` (5 minutes).
Five things carry it.

1. **Identity, not time.** The obvious rule — drop an inbound change older than
   our deletion — compares *our* clock against the *provider's*, so it is wrong
   by the skew between them in the direction that resurrects a file. The record
   we kept is a better witness: the test is `Echo.Matches`, exactly as the live
   echo's is. A re-creation carrying different content is applied whatever either
   clock says; one carrying the same content is suppressed and then found by the
   next sweep — a delay, against a resurrection.
2. **Its own bucket, not a flag on the echo.** Four passes read the echo bucket
   (M7b's delete baseline, M6's gate 2, the local walk's "new locally" row, M27's
   lost-push row) and a tombstone must be invisible to every one of them. A
   separate bucket is invisible by construction; a flag is invisible only until
   someone forgets to check it. `TestATombstoneIsNotABaseline` is the assertion.
3. **One commit, so the §12 ratchet is argued rather than crossed.**
   `ForgetDeleted` is `Forget` plus the record in one transaction, `SetEcho` drops
   any tombstone in *its* transaction (a sync and a deletion are contradictory
   claims about one path, and at most one is ever stored), and `ForgetMany` drops
   them too — which is how the commonest retirement, the feed agreeing the object
   is gone, costs nothing. `TestUnlinkCommitsPerFile` now runs both delete shapes.
4. **A baseline with no identity is not entombed** — it could match nothing, so
   storing it would spend a record to say nothing. That is the directory case on a
   provider reporting no version for one, and it costs nothing here because
   **nothing reported the directory in the first place**: the resurrected
   directory was created by the *download* as its parent, so suppressing the file
   is what keeps it away. The probe log is the evidence — `pull=2 mkdir=0`.
5. **The sweep asks the same question and prunes the records.** A listing can be
   taken inside the same window, so `reconcileRemote` consults it too (before
   `wouldMaterialize`, so the summary does not count a suppression as a file it
   reconciled), and the sweep is where expired records go. A mount that never
   completes one keeps a record per deleted path, of a size with the baseline that
   path already had; that residual is deliberate, because pruning anywhere else
   would be a second answer to "is this deletion still live?".

What it does **not** cover: `-max-deletes` is still the only guard on an inferred
deletion, a tombstone is not a trash, and the §6 cases above are unchanged.
`internal/syncengine/tombstone_test.go` carries the five mutation-checked
conditions; `scripts/multiclient/mc23-selfresurrect.sh` is the live repro.

**Confirmed against real Drive on 2026-10-17, and the run corrected two things.**
8 cycles, one client: **4 entered the window** (against 1 of 8 on the run that
found the defect — the race is commoner than that suggested), 12 suppressions, **0
downloads, 0 mkdirs, the directory gone in all eight.** The trace is the pre-fix
one with its middle line replaced — `[sync] delete sub2/e14.txt`, `[pull] ignore
sub2/e14.txt (deleted here 0s ago; …)`, then `[pull] delete sub2` six seconds
later. **The lag is now measured rather than bounded**: the twelve ages run 0s to
5s, so `tombstoneWindow` really is an order of magnitude above the observed
maximum. And **rule 4's directory case is belt-and-braces on Drive, not the only
mechanism** — a Drive folder carries a `version`, so its baseline has an identity,
so the deletion entombs it and the stale report of the *folder* is suppressed
directly (`[pull] ignore sub2`, in two of the four cycles). Suppressing the child
is what keeps the directory away on a provider reporting no version for one; here
both hold. Do not read rule 4 as "the directory is never entombed".

## A feed deletion deletes only what matches its baseline

**A feed deletion deletes only what matches its baseline** (fixed 2026-10-18;
`Downloader.applyRemoval`). It used to be one `os.RemoveAll`, which took an
unpushed edit with a remotely deleted file and every never-synced file with a
remotely deleted directory — the sweep's `deleteGone` had the guard all along and
the feed did not. Now a file is removed only when `matchesBaseline` says it is
unchanged (or it is a placeholder). Anything else is kept, its baseline dropped
inline, and it is re-pushed unless it is still open (`fsevent.Writing`) or in a
private conflicts folder. A directory goes child by child, deepest first, and
survives if anything was kept. Edit beats delete, as in the sweep.
`removal_test.go`, 5 mutation checks.
