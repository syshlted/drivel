---
paths:
  - "internal/state/state.go"
  - "internal/state/rename*.go"
  - "internal/syncengine/move_test.go"
  - "internal/syncengine/downloader.go"
  - "internal/syncengine/engine.go"
  - "internal/provider/gdrive/drive.go"
  - "internal/provider/gdrive/changes_test.go"
  - "scripts/multiclient/mc27*"
---

# Directory moves (MovedFrom)

*Level 1 brief; `AGENTS.md` has the map. Long form: DESIGN.md §2.5.*

## Directory moves (MovedFrom)

**A folder move was the one mutation the seam could not express, and leaving it to
the sweep was measured and found to be the worse failure, not the lesser one**
(MC-27 live 2026-10-14, fixed 2026-10-16; DESIGN.md §2.5). A file move had been
reported as remove-old + add-new since M7. A directory could not be: a removal
above the seam is a *recursive* local delete and Drive reports nothing for the
children of a moved folder, so the subtree would be deleted with nothing in the
feed to bring it back. So the feed said nothing — and at 1100 files every peer
downloaded the subtree a second time, kept the old one as orphans, and then had
its repair pass propose 1101 deletions against a `-max-deletes` of 100, refusing
the whole thing while logging `reconcile complete`, with nothing scheduled to
retry. 2200 files, permanently. Six things carry the fix.

1. **`provider.RemoteChange.MovedFrom` is additive in both skew directions, and
   that is why the protocol version does not move.** It is only ever set where the
   change already describes the object at its *new* path, so a host that ignores
   it does exactly what every host did before it existed. That is also why a
   **file** move keeps its pair instead of being converted: both forms converge
   for a file, and the pair is the one an older host needs in order to converge at
   all. Setting both on one change would tell a host to rename a path it had just
   been told to delete.
2. **It is advice and the host validates it.** `moveLocally` declines an unclean
   or escaping path, either path inside the other, an absent source, and an
   **occupied destination** — `os.Rename` replaces a file silently and what it
   would replace may be local work nobody pushed, which is §6's question to answer
   with a conflict copy and not a move's to answer by overwriting. Every decline
   falls through to the pre-existing behaviour, which is what makes the whole
   thing safe. The path validation is above the seam on purpose: a plugin is
   trusted code (M9 rule 8) but this is the first provider-supplied value that
   drives a destructive operation on a *subtree*.
3. **A provider may set it only for a move of the same object with unchanged
   content**, because the host carries the §4 baseline across it. A backend whose
   `Move` is copy-and-delete must leave it empty — identity is exactly what such a
   move does not preserve. SFTP sets it nowhere: it has no feed at all, so the
   sweep is its inbound path and a rename there is already just two listings.
4. **`state.RenameSubtree` is the load-bearing half, and it is one commit however
   large the subtree.** It carries `echo`, `hydration`, `repair` and `refetch`; `tombstone`
   and `seen` deliberately stay put (a tombstone describes the object that *left*
   a path, and seen marks belong to a generation whose listing predates this).
   A baseline is not a cache — it is §4's loop breaker, M6's gate, M7b's delete
   evidence and M27's divergence test — so a dropped one is what turned the old
   subtree into orphans. `commitsPerRename` is 2 and was 2 before, because the
   re-key subsumes the `Forget` it replaces.
5. **The sending side was broken the same way and has nothing to do with the
   protocol.** An outbound rename dropped the record for the renamed path only, so
   *the renaming client's own* next sweep found every descendant's baseline keyed
   under a path that no longer existed and proposed the identical 1101 deletions.
   `Engine.renameRecords` re-keys instead. Anyone reading MC-27 as a
   receiving-client bug will fix half of it.
6. **The delete-before-write ordering in `RenameSubtree` guards nothing
   reachable, and the comment says so.** With the nesting guard above it the old
   and new key ranges cannot collide; it is kept because it is the half that
   survives someone relaxing that guard, and because `pathindex.Rename` does the
   same. It was mutation-tested, survived, and the claim was corrected rather than
   the code deleted — a sibling rename (`a` -> `ab`) is a *scan* question, which
   the `wideload.txt` sibling in `TestRenameSubtreeMovesTheWholeSubtree` is the
   assertion for.

14 mutation checks, one per condition, in `internal/state/rename_test.go`,
`internal/syncengine/move_test.go`, `internal/provider/gdrive/changes_test.go`
and the fake plugin's feed (which is a real out-of-process executable, so the
field is proven across the socket and not only in the converter).

**Confirmed against real Drive on 2026-10-17** (`scripts/multiclient/
mc27-dirmove.sh`, three eager clients, 150 files — the smallest size that
reproduces the *stuck* state, since the repair must exceed the default
`-max-deletes` of 100 to be abandoned). From the feed alone: **one `[pull] move
wide -> wide-renamed (151 record(s) re-keyed)` per peer, 0 downloads**, old
directory empty, new one complete on all three, applied **2s and 5s** after the
push against the 8m37s of re-downloading MC-27 measured. Then a forced `-resync`
on all three: `151 listed, 151 reconciled locally, 0 pushed` in ~670ms, **zero
refusals** — and **c1 is the row that matters**, because that is the sending-side
half, where pre-fix its own sweep found 151 baselines under a path that no longer
existed and refused its whole delete pass. `[pull] move` is the line that tells a
fix from a coincidence; `logcount.sh` counts it. One residue left alone on
purpose: a peer still logs `[pull] mkdir` after the move, because the ordinary
apply runs afterwards and a no-op `MkdirAll` still reports itself.

**Two routes still reach MC-27's stuck state, and both are disclosed rather than
fixed.** SFTP sets `MovedFrom` nowhere (rule 3), so a folder renamed on one
client is a new folder plus a vanished one to every other, and above
`-max-deletes` the sweep refuses the delete half — `docs/user/sftp.md` says so.
And on Drive the old path comes from the in-memory map only, so a folder this
process has not touched since it started (no sweep since the start, nothing under
it synced) arrives as a bare folder at the new path with no `MovedFrom` —
confirmed with a probe against the fake on 2026-10-19, and the price of M7 rule 1
rather than an oversight. `docs/user/troubleshooting.md` carries both.
