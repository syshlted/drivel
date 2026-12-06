---
paths:
  - "internal/provider/gdrive/**"
  - "internal/pathindex/**"
  - "docs/user/google-cloud-setup.md"
---

# The Google Drive provider

*Level 1 brief; `AGENTS.md` has the map. Long form: DESIGN.md §2.5 (the provider interface and the path index).*

## Where it lives

- `internal/provider/gdrive` — Google Drive impl of the interface.
  `gdrive/gdconf` is a leaf holding `Config` and the two enumerated types, split
  out in M9 so `cmd/drivel` can build a Drive settings table and generate its
  completions without linking the Drive SDK; `gdrive` re-exports them as aliases.

- `internal/pathindex` — leaf package: a persistent bbolt path↔native-ID map for
  ID-addressed providers (M7). Provider-private (composed by `gdrive`, invisible
  above the seam) and a *cache*, never an authority — see "Path resolution" below.

## Path resolution (M7)

Drive is ID-addressed; the seam above it is path-addressed. `gdrive/index.go`
answers "which fileID is this path?" from three sources, cheapest first: the
in-memory maps, the persistent index (`internal/pathindex`), then a `files.list`
name query against Drive. **Only the third is a source of truth.**

1. **A persisted entry is a hint; verify before you act on it.** The remote may
   have moved, renamed, replaced or deleted that object while drivel was down — the
   ID still resolves, just to the wrong file, and `Files.Update` on it destroys
   someone's data with no conflict copy. `verifyLocked` re-checks name + parent +
   not-trashed before an entry is believed, and a failed directory drops its whole
   subtree. Never "optimize" this away; it is the price of persistence.
2. **The index must stay non-load-bearing.** Deleting `drivel-index.db` may cost
   latency and quota, never correctness. The name lookup is what makes that true,
   so it is not optional garnish — before M7 an unknown path meant "absent", which
   made a restart upload a *duplicate* beside the real file, disabled M6's
   unchanged-content gate, and made M5 placeholders from an earlier session `EIO`.
3. **The index is bound to (account permissionId, concrete root ID); a mismatch
   wipes it.** Binding is lazy — at first index use, not at `Open` — because mount
   must not require the network. Unbound reads empty and drops writes; an
   unidentified index is treated as no index.

Everything here degrades to memory-only on any failure. The store is
provider-private and lives in its own DB file, *not* in `internal/state` (which
stays engine-level and provider-agnostic).

The in-memory half carries a third map, `kids` (parent path → child paths), so
dropping or moving a subtree costs that subtree instead of a scan of every path
we know — under `rm -rf` the scan was one full-map pass per unlinked file, with
`d.mu` held, and measured as clean O(n²). Its invariant is that everything in
`idByPath` is reachable by walking `kids` from the root; it is maintained *only*
by `linkLocked`/`unlinkLocked`, because a `kids` set that drifts from `idByPath`
makes a delete miss a descendant and leave the stale mapping that row 1 above
exists to prevent.

Also: **a rename must be reported inbound, and the shape depends on what moved.**
Drive's feed never mentions a path an object has left, so `vacatedPathLocked`
derives it from the in-memory reverse map — **not** the persistent index, since
acting on a hint here means moving or deleting a local file. A **file** is
reported as remove-old + add-new; a **directory** sets
`provider.RemoteChange.MovedFrom`, which is the fourth field and the one M9's
protocol gained for it. Without either, every rename duplicates on every other
client until a sweep. See DESIGN.md §2.5 and "Directory moves" below.

Also: a file's `parents` carry the **concrete** root ID, never the `root` alias
that `-drive-root` defaults to. Comparing against the alias is what made the parent
walk climb past the mount root and drop every inbound change to a top-level file
(fixed in M7 by resolving the alias once, up front).

Also: **a path can name more than one object, and the tie-break is not the whole
story.** Drive allows same-name siblings and two clients creating one path
concurrently produce them (MC-30, covered by `gdrive/siblings_test.go`).
`lookupChildLocked` picks the most recently modified and logs that the others are
now invisible, which is defensible in isolation; what the fleet sees is stranger.
A `Remove` deletes only the visible sibling, so an ordinary `rm` is followed by
the path reappearing with an older sibling's bytes — everywhere. `Enumerate`
reports the path once per sibling, and until 2026-10-17 `reconcileRemote`
applied them in listing order, so after a sweep the local file (and its
*baseline*) could describe a different sibling than the one the path resolves
to; `applyPage` now runs `standsForPath`, which applies only the most recently
modified — `lookupChildLocked`'s own tie-break — and logs the shared path once
per sweep with a summary count. That is detection plus agreeing with the
resolver, not a mitigation. No mitigation is implemented on purpose: each candidate
(create-if-absent, post-create dedup, surfacing siblings as distinct paths) loses
something a user wrote or makes resolution non-deterministic, and the choice is
the user's to be told about, not ours to make silently. See
`docs/dev/multiclient-test-plan.md` §4.2.

Deliberately absent: any startup enumeration of the remote tree. Warming the cache
that way is a long, quota-heavy walk, and what to do with what it finds is a policy
question, not a caching one.

## `-drive-delete`

**`-drive-delete` (`trash`|`permanent`, config `delete`, default `trash`) decides
what a removal does to the remote object, and the default is the safety property.**
A trashing removal is `files.update{trashed:true}` and is indistinguishable above
the seam — every `gdrive` query carries `trashed = false`, `changes()` already
reads a trashed file as `Removed`, `verifyLocked` already rejects a trashed index
hint, and Drive's `trashed` covers a trashed parent's whole subtree, so the
recursion `Store.Remove` documents still holds — **but that last one propagates
asynchronously**, which the live test found and no fake would have: right after a
folder was trashed its child still read `trashed = false`, so don't write code
that assumes the flag is set the moment `Remove` returns. **This note said
"nothing depends on the timing" until 2026-10-16, and something does: the change
feed.** A client's own `rm -rf` can be partially undone by its own feed —
`[sync] delete sub1/e20.txt`, three seconds later `[pull] download
sub1/e20.txt`, five seconds after that `[pull] delete sub1/e20.txt`. The page
still reported the child as present, and the delete push had already cleared
that path's echo, so §4's loop breaker had nothing to match and the change read
as an ordinary remote create. **The file heals on the next page; the re-created
directory does not** — the later `[pull] delete` removes only the file, leaving
an empty directory that is permanent at `sweep-interval = 0`, and *with* a sweep
is worse: a local-only directory with no echo is the local walk's "new locally"
row, so the next sweep pushes it back and re-creates remotely a directory the
user deleted. Reproduced in a single-client probe (1 of 8 seed-and-delete cycles
— only the cycle whose poll landed inside the window) after MC-51's N=1 row sat
at `converge = timeout` for an hour. **Fixed 2026-10-16 by §4.5's tombstone**
— see "Deletions and §4" below, and note that the fix is *not* the "inbound
change older than our own deletion" this note first proposed: that compares our
clock against Drive's. See the test plan's MC-23 row. **Verified against real Drive on 2026-09-09**
via `TestLiveRemoveTrashes` (`DRIVEL_LIVE_RIG`, gated and skipped by default,
self-cleaning); the fake models the settled state. It defaults to the recoverable
form because **not every deletion drivel performs was typed by a user**: reconcile
*infers* them from a baseline, every input that makes that wrong is an accident
rather than a corruption, and this was the one operation with no fallback — M5
refuses to push a placeholder, M6 falls back to a whole-file `Put`, M7 verifies a
hint, M7b abandons a pass it cannot justify. `permanent` exists and is not
vestigial: a trashed object still costs quota, so a mount that is how someone
reclaims space needs it. An unreadable value is refused at open, M8 rule 6 applied
to a value like `sweep-mode` — and here the misspelling gives the operator the
*opposite* of what they asked for in the direction that loses files. It **is** in
the M16 option table (`-o drive-delete=permanent`), together with the three
shaping flags that had drifted out of it; see the fstab section below.

## A provider must not hold a lock across a transfer

**Inbound sync stalls while a client drains a large outbound backlog**, measured
twice (MC-36 at 1000 files per client, MC-50 at 300, 2026-10-13/14). During the
23.5 minutes its own uploads took, each client fetched about **20** of its peers'
2000 files; within seconds of its last upload landing, inbound resumed and took
the remaining ~1980 in 15 minutes. An idle peer with 3000 files to fetch and
nothing to push converged **twelve minutes earlier**. Three things about it. It
is **not a deadlock** — it clears unaided, so a supervisor is not the answer.
**Nothing is logged**, so from outside the process a suspended inbound loop and
an idle one are indistinguishable, which is §2.6's "content equality, not log
silence" in a third place. And **one mechanism is now identified and fixed, by
reading `Put` rather than by the goroutine dump this note asked for**
(2026-10-16): `gdrive.Put` took `d.mu` and held it with a `defer` across the
whole upload, and `d.mu` is what every other operation needs for a moment —
`Get`/`GetRange` to resolve a path, `Changes` to resolve each entry in a page,
`Enumerate` to register a page's folders. So while a client was pushing, its own
inbound half could not take a step, **and neither could a push of any other
path**. It is a per-path lock now (`lockPath`), with `d.mu` held only for the
index work at either end; `internal/provider/gdrive/putlock_test.go` has both
halves and both were mutation-checked. Two things not to over-read. **The other
two candidates are not excluded** — the state DB's single writer and the plugin
process's call serialisation are untouched, and the arithmetic says the mutex
alone should have cost ~4s per inbound file rather than the ~70s measured, so
run the rig with `-pprof` anyway. **Re-measured live 2026-10-17 and the stall is
gone** (`scripts/multiclient/mc36-interleave.sh`, two clients × 300 files written
at one instant): inbound transfers per outbound transfer during the push phase
went from **0.02 to 0.86** — c1 pushed 300 files in 96s while fetching **264** of
its peer's 300, c2 300 in 95s while fetching **254** — and the time series is the
evidence rather than the endpoint, because both columns climb together from the
first sample where pre-fix the download column was flat at ~0 for 23 minutes.
Fleet convergence 121s. **The arithmetic never closed and no longer needs to**: at
0.36s per inbound file there is no gap left for the two other candidates to
explain *at this scale*, so they are unneeded rather than excluded — a run large
enough to make commits the rate limiter could still find them. Do **not** read
3.1 uploads/s against MC-36's 0.71 as a 4× throughput win: two writers, not
three, and 13-byte files.
