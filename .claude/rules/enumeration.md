---
paths:
  - "internal/syncengine/reconcile*.go"
  - "internal/syncengine/gonehere_test.go"
  - "internal/syncengine/feedless_test.go"
  - "internal/provider/gdrive/enumerate*.go"
  - "internal/provider/sftp/enumerate.go"
---

# Enumeration & reconcile (M7b, M7c)

*Level 1 brief; `AGENTS.md` has the map. Long form: DESIGN.md §9, M7b and M7c.*

## Enumeration & reconcile (M7b, M7c)

The change feed only reports what changed *after* a cursor was taken, so a Drive
that existed before the first mount was invisible. `Enumerate` (optional
`provider.Enumerator`, one flat `files.list`) makes the tree present;
`syncengine/reconcile.go` decides what to do with it. It runs off the FUSE path,
automatically on a first run / a resumed sweep / a dead cursor / `-sweep-interval`
elapsed, and on `-resync`.

1. **Snapshot, then tail.** Take the change-feed start token *before* the sweep and
   give it to the pull loop only *after* the sweep finishes. The overlap replays
   idempotent changes that §4 drops; the other order loses everything that changed
   during the sweep. The `Downloader` owns both because it owns the cursor.
2. **A delete is inferred only from a baseline, never from absence alone.** The
   baseline is the §4 echo store ("we have synced this content at this path"); the
   per-generation `seen` marks in `internal/state` answer "did this sweep observe
   it?". No baseline ⇒ the path is new, whichever side it is on ⇒ **the first-ever
   run deletes nothing.** Four guards make the delete rows safe, and none is
   optional: deletes run only after a *complete* sweep; the baseline must predate
   the sweep (or a file created locally *during* it looks remotely deleted); a local
   copy that diverged from its baseline is kept and pushed back, never deleted; and
   `-max-deletes` abandons the whole pass rather than trimming it, because a huge
   count means the premise is broken (wrong `-drive-root`, empty `-data`), not that
   there are 4000 real deletions. `Store.Remove` on Drive now trashes rather than
   deletes (see the CLI note on `-drive-delete`), which makes a pass this cap
   failed to catch recoverable for 30 days — the trash is the guard *behind* this
   one, never a reason to soften it, and `delete = "permanent"` turns it off. A
   refused pass still counts as a *completed* sweep, so
   recovery is `-resync` **and** a higher cap — raising the cap alone changes
   nothing until the next `-sweep-interval`, and the refusal message says so.
3. **The marks are persistent, and the reason is resume.** An in-memory seen-set
   would report every page a *previous* process consumed as remotely deleted.
   The sweep *completion* stamp is persistent for a different reason: the periodic
   schedule measures from it, and someone who mounts for an hour a day would never
   reach an interval counted from process start.
4. **A sweep that reports an empty tree is the dangerous shape** — every synced path
   then looks deleted — so `gdrive.Enumerate` *errors* when it cannot resolve the
   concrete root ID rather than returning nothing. Same alias trap as M7.
5. **The sweep is the only correct place to prune a baseline**, because pruning one
   and inferring a delete are the same decision from the same evidence. Do not add a
   cheaper prune pass: "absent locally" cannot distinguish *already gone on both
   sides* from *deleted locally while we were down, remote still has it*, and
   dropping the second loses a pending delete — the next sweep then finds a remote
   file with no baseline and puts it back. TTL and LRU eviction fail the same way and
   silently. `-sweep-interval` exists because the other four triggers all fire at
   startup, so nothing ever pruned a long-lived mount.
6. **A continuation cursor must advance, and a sweep that ends early must infer
   nothing.** `runSweep` reads its own cursor handed back as a provider that
   cannot advance and ends the sweep — so `provider.Enumerator` now *states* that
   a non-empty `next` differs from the cursor it was given, and `gdrive`'s scoped
   descent returns `scoped:N` rather than the bare constant it returned from M7c
   until MC-12 ran it live (2026-10-14). It had been truncating every scoped
   sweep to two calls — the mount root plus one `enumFanout` batch, 477 of 1157
   objects on the rig — because the two halves had never run together: the
   provider's own tests feed the cursor back without the loop-breaker, and the
   only live cold sweep on record predates scoped mode by two days. The *other*
   half is the one that cost data: that branch fell through to `pushLocalOnly`,
   `applyDeletes` and `FinishSweep` over a listing that was a **prefix** of the
   tree, making every unlisted path a delete candidate under `-max-deletes` alone.
   A stalled sweep now keeps its pages, runs neither completeness-dependent pass,
   writes no completion stamp, leaves the in-progress record for the next mount,
   and logs `reconcile INCOMPLETE`. Anything added to this loop later inherits
   that rule: **a partial listing may materialise and may not conclude.**
7. **Both directions have a delete row, and they share one `-max-deletes`
   count.** `deleteGone` is "unlisted remotely, unmodified here ⇒ delete
   locally"; `deleteHere` (2026-10-20) is "listed remotely and still matching
   the baseline, absent here ⇒ delete remotely" — the row DESIGN.md's table had
   from M7b and nothing implemented. Its own three guards are not optional: the
   remote is **re-`Stat`ed right before the `Remove`** and must still match (an
   edit made since the listing beats the deletion and is downloaded back); the
   local path must still be **absent with the baseline unchanged**; and **a
   directory goes only once every object the sweep saw inside it
   (`state.EachSeenUnder`) was removed by this pass**, because `Store.Remove` is
   recursive. A path shared by same-name siblings is never a candidate. It goes
   through `Engine.Push`, so it is entombed and, if it fails, owed. An
   unmounted filesystem inside the backing tree reads as "absent" to it — the
   guard behind that is `-max-deletes`, and Drive's trash behind that.

Below the seam: a flat listing has no parent-before-child guarantee, so an object
whose parent is unseen is parked on that parent's ID and released when it arrives;
whatever is still parked at the end is outside the mount and dropped. Resolution
stays *local* during a sweep (a complete listing contains every parent), except on
a resume, where the persistent index stands in for the pages this process never
saw — and with no usable index the sweep restarts rather than silently omitting a
subtree. The sweep doubles as index warm-up via `pathindex.SetMany`, one commit per
page.

The local walk (row 2, "new locally") is on and unflagged because its only action
is a push. It **must** keep skipping §6 conflict copies (local-only by policy —
uploading them publishes the losing side of every conflict) and placeholders
(remote-born; pushing one is the M5 catastrophe). Reconcile pushes go through
`Engine.Push`, never straight to the store, so they get the same M5/M6 gates, echo
recording and retries as a write from the mount.

**Since M27 part 4 the same walk carries a second row, and the two are not
interchangeable**: "new locally" is a path with no baseline, `repushDiverged` is a
path with one whose *local* copy no longer matches it — a push lost to a crash
rather than abandoned by the engine. It is in this walk because the walk is
already stat-ing every file; what it needs beyond that is the `openedAt` boundary,
the refusal to act on an unfingerprinted baseline, and the `noRepush` set. See
"The sync path's two silences" item 4 for all four, and do not relax any of them
to make the row catch more.

**M7c: the sweep's cost is the mount's, not the account's.** The flat `files.list`
above scales with the *Drive* — it lists everything and sorts it out afterwards, in
strictly sequential pages, repeated by every mount of that account on every first
run, dead cursor and `-sweep-interval`. At 10^6 objects that is minutes each. Drive
has no recursive "everything under this folder" query (`'ID' in parents` is direct
children only), so the fix is a client-side breadth-first descent from the mount
root, `enumFanout` (8) listings at a time, in `enumerate_scoped.go`. The fan-out is
measured, not assumed — 6.3× at fanout 8 against fanout 1 on one fixture — but only
because the fake grew an injected round trip taken *before* its global mutex;
every request in it otherwise serialises, which made the concurrency claim
untestable rather than merely unmeasured. **Under throttling the descent keeps what succeeded and re-queues
only what failed, and moves its own concurrency** (halve on a throttled listing,
grow back on a clean one, floor 1, ceiling `Drive.fanout` — so the field is a
*ceiling*, not a rate). Both are load-bearing: putting a throttled batch back whole
measured **97× the ideal request count** at a 20% refusal rate, because at fanout 8
most batches are spoiled and re-issuing all eight feeds the throttle. Do not
"simplify" either back into a single error return. Whether real Drive throttles at
eight at all is still open, but it is now a tuning question, not a correctness one.

Three things to keep straight. **The descent is parent-first by construction**, so
the parking machinery above (`waiting`, `parked`, "still parked ⇒ outside the
mount") is the *flat path's alone* — do not "unify" them. **Resume stops mattering**
in scoped mode: the frontier is in memory and a cursor arriving without one restarts
the descent, which is cheap by construction, so the M7 index is not needed to stand
in. And **neither mode dominates**: a descent costs ~1 request per folder against
flat's ~1 per 1000 account objects, so a folder-dense subtree is cheaper flat.
`auto` descends when `-drive-root` names a concrete folder and lists the account
when it names the whole Drive; an unknown mode is refused at open (M8 rule 6 applied
to a value), and a folder-dense descent logs once and names `flat`.

**`drive.file` is not the answer to this, and the reason is structural.** It would
scope `files.list` to app-created files, but that scope reaches pre-existing files
only through the Google Picker — a JavaScript component — and `drivel login` is a
loopback/paste flow with no browser surface to host one. A user could not grant
access to a folder they already have, so their files would be invisible rather than
merely slow. `resolveRootLocked`'s `Files.Get("root")` is a second blocker. The
scope is plumbed (`login -scope drive.file`) and **has no test**; it suits a folder
drivel creates and owns, which is a different milestone.

**Still account-wide:** `changes.list` has no folder filter, so N mounts of one
account each poll the whole feed and discard most of it. That is quota, not latency,
and one poller per account would be exactly the cross-mount coupling M8's guards
exist to prevent — so it waits for evidence.

Google-native Docs/Sheets/Slides carry `RemoteFile.ExportOnly`: reported and marked
seen (so their absence is never read as a delete) but **never materialised and
never given an echo** — they have no byte stream, so there is no honest size for a
placeholder and no digest to compare. Cursor expiry (`provider.ErrCursorExpired`,
Drive's 410) recovers through this same path: fresh token, then a sweep.

## The flags

M7b flags on `mount`: `-resync` (force an enumeration sweep), `-materialize` (eager
mode only — download remote files that have no local copy; `-lazy` always
materialises, as placeholders), `-max-deletes N` (cap on reconcile-inferred
deletions, default 100, 0 = unlimited), `-sweep-interval D` (re-enumerate this
often, default 24h, 0 disables). M7c adds `-drive-sweep-mode` (`auto`|`flat`|
`scoped`, config `sweep-mode` in the provider table).
