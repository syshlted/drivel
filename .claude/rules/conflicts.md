---
paths:
  - "internal/syncengine/conflict*.go"
  - "internal/syncengine/diverged*.go"
  - "internal/syncengine/engine.go"
  - "internal/syncengine/downloader.go"
  - "internal/syncengine/hashless_test.go"
  - "internal/syncengine/uploader_test.go"
  - "internal/syncengine/uploadopts_test.go"
  - "internal/trash/**"
  - "scripts/multiclient/mc31*"
  - "docs/user/data-safety.md"
---

# Conflicts: what §6 protects and where the loser goes

*Level 1 brief; `AGENTS.md` has the map. Long form: DESIGN.md §6.*

## What a conflict copy protects

**§6's conflict copy protects unsynced local work, not content, and the
difference is where the fleet loses data** (MC-31 and MC-60, 2026-10-14). A
client that has already pushed has a local file matching its own echo, so there
is nothing local for §6 to protect and an incoming remote change applies
cleanly — which is correct, and which means two clients editing one file
concurrently ended with the later *pusher*'s bytes and **no conflict copy
anywhere**. The loss happened on the winner's whole-file `Put`, which replaced a
remote that moved since its own baseline. On Drive the loser survives in the
revision history, which drivel neither creates nor exposes; on SFTP and every
M17–M21 backend it was simply gone. Do not write a test or a doc that asserts
"no content is lost" without saying which interleaving it means — three
expectations in the multiclient plan said it and all three were wrong.

**Fixed 2026-10-17 on the push side, narrowed rather than closed**
(`syncengine/diverged.go`, DESIGN.md §6). Before a whole-file `Put` of a path
with a baseline, the engine checks that the remote still matches the echo, and
on a mismatch downloads it into a §6 copy before uploading — named for the
remote's mtime, so the pull's "local newer" copy of the same version is reused,
not duplicated. Three things are load-bearing. **The pusher still wins the
path**; nothing about who wins changed, only whether the loser survives. **A
copy that cannot be fetched fails the push** (the engine's retry decides), never
falls through to an overwrite. And **a local copy equal to its baseline is not
pushed at all** over a newer remote — a touch used to push stale bytes over
someone's edit — which needs the provider's digest, so hashless backends keep a
copy instead. **The `Stat`→`Put` gap behind it is narrowed on SFTP and detected
on Drive since 2026-10-20** (`provider.Uploader`, `UploadOptions.Replaces`):
SFTP re-`Stat`s right before its rename and refuses with `provider.ErrChanged`,
which `Engine.sendWhole` turns into a retry whose divergence check keeps the
newer remote first; Drive, with no conditional update in v3, checks afterwards
by **revision set**: list before the upload, list after, and every revision new
in between that is neither ours nor the checked hash comes back in
`Uploaded.Displaced` (a list since 2026-10-21), which `keepDisplaced` reads back
through `provider.VersionGetter` — a plain download — and keeps as a loser.
**Three facts the live rig settled on 2026-10-21 decide that shape, and each
broke the first version** (`TestLiveUpload`): `revisions.list` is ordered by
*modifiedTime*, which `Upload` sets from the writer's clock, so "the revision
before ours" was an arbitrary old one — a spurious conflict copy with nobody
else writing, and a miss for an edit dated earlier than ours; `version` moves 1
to 4 per update and again while idle, so it says nothing about other writers;
and a superseded revision downloads *without* keep-forever while a mark, once
set, **cannot be cleared** (`illegalKeepForeverModification`), so marking it
pinned every displaced revision against quota for good. Which rewrites pay the
two listings is the mount's `-drive-overwrite-check` (`large` default, from 4
MiB; `always`; `off`), the user's choice. What remains is the round trip
between the engine's `Stat` and the first listing on Drive (and below 4 MiB by
default, the whole small upload), SFTP's one round trip between the re-`Stat`
and the rename, and two *first* pushes on Drive (MC-30's siblings; SFTP's hard
link closes those). The same capability carries the local mtime,
in the content's own request, so remote mtimes are edit times now. It costs one `Stat` per
small-file rewrite, which `TestSmallFileChecksTheRemoteOnlyWhenItHasABaseline`
pins. **A path with no baseline is guarded at every size since 2026-10-18**,
which was the cost decision this paragraph used to leave open: the first push
goes through `provider.Creator`, whose refusal *is* the check, so on Drive (the
`Put` already resolves the path) and SFTP it costs nothing, and a store without
`Creator` pays one `Stat`. `conflicts = "overwrite"` skips it. MC-31a
(`TestFleetConcurrentEditsKeepTheOverwrittenEdit`) asserts the copy, ordered
with a pause because a race would decide nothing.

## Conflict policy (where the loser goes)

**Who wins a conflict is fixed; where the loser goes is the user's** (2026-10-18,
DESIGN.md §6). `syncengine.Conflicts` is one value per mount, handed to the
engine, the pull loop and the status reader, and every resolution — the pull's
two branches, the push's divergence check, a refused first `Create` — goes
through `keepLocal` or `keepRemote` on it. `conflicts` = `dir` (default) |
`local-trash` | `remote-trash` | `overwrite`. `conflicts-dir` = `both`
(default) | `local` | `remote`, for `dir` only, and refused beside anything
else (M8 rule 6). `syncengine.ResolveConflicts` is the one parser all three
boundaries call. Six things carry it.

1. **`.drivel-conflicts` is a reserved component, and `Conflicts.Syncs` is the
   only answer to "does this mount sync this path?".** The push, the pull, the
   sweep's remote pass, its delete pass and its walk all ask it. One that
   disagreed would upload a copy and then infer it deleted, or the reverse. A
   rename across the edge of a private folder is the one event with meaning: out
   is a restore (push the file, or `pushTree` for a directory), in is a removal
   (remove it remotely, and `forgetMovedSubtree` drops the children's records,
   or the next sweep reads each as deleted here).
2. **A loser that cannot be kept is never replaced.** keepLocal/keepRemote
   return an error and the caller fails the apply or the push, so the retry
   machinery decides. Every keep is a **local step then a remote one**: the
   loser lands in the local folder (or the home trash) first, and only that
   step can fail the caller. The remote half — upload for `both`/`remote`,
   upload-then-`Trash` for `remote-trash` — is logged and leaves the copy in
   the local folder if it fails, because it is preserved; with `both` the walk
   uploads it later. **On the pull side the remote half runs off the pull
   loop** (`conflictEnv.later` → `Downloader.sendConflictCopy`, at most
   `conflictSenders` at once, after the pause gate, waited for by `Run`),
   because inline it held up every inbound change behind a large loser and
   ignored a pause. The engine runs it inline: its workers are already off the
   event path and already gated. **The walk leaves a copy in flight alone**
   (`Downloader.copyInFlight`, since 2026-10-20): it used to find the copy with
   no baseline yet and push it too, and the second upload kept the first's
   object as a conflict copy of the conflict copy, one folder deeper — seen
   live over SFTP at a 3s sweep.
3. **Default `both` reverses "conflict copies are local-only".** That rule
   existed so the walk would not publish sibling copies by accident; those
   (made before 2026-10-18) are still recognised by `conflictRe` and still
   skipped. A folder copy is uploaded on purpose with its baseline recorded,
   so the feed's echo of it is recognised and its later edits sync as content.
4. **One conflict is met twice**: the pull ("local newer") and then the push of
   that edit find the same remote version. `Conflicts.kept` (path → version, in
   memory) and `state.SetKept` (the `kept` bucket, so a restart between the two
   does not duplicate) stop the second copy. `SetEcho` and `ForgetMany`
   discharge the record in their own transaction; one commit per conflict. The
   local folder is also checked by name. **And the two meetings are
   serialised** by `Conflicts.lockPath` (per path; the pull takes it before
   reading the baseline, the push before comparing the remote with it), because
   each decides the winner on its own terms and concurrently they picked
   opposite ones — found live over Drive 2026-10-19. The second re-checks: the
   push returns `errReplaced` if its handle is no longer the file at the path,
   the pull skips a remote version already in the kept record.
   `conflictrace_test.go`, one test per order, 3 mutation checks.
5. **`remote-trash` copies the loser and trashes the copy; it does not move the
   remote object.** Moving the original away would show every other client a
   deletion followed by a create at the path. With `provider.Copier` (Drive's
   `files.copy`) the copy is the backend's and costs no transfer, and the same
   goes for `conflicts-dir = "remote"`/`"both"` (for `both` the local copy is
   downloaded *from the new remote copy*, so the two are one version). The copy
   runs **inline even on the pull side**: it must precede the push that is
   about to replace its source, and a deferred one would copy the winner.
   Without a Copier, or when the copy is refused, it is a download and an
   upload, as before. `local-trash` writes the freedesktop.org home trash
   (`internal/trash`, `.trashinfo` naming the *mountpoint* path so Restore
   writes through the mount) and is refused when the trash would be inside the
   backing tree or mountpoint.
6. **An upload must still be reading the file at its path when it ends.**
   keepLocal renames the local loser into the folder while the engine may be
   mid-`Put` of that path through an open handle, which then sends the *loser*
   to the path while the winner sits locally, and a fingerprint of the handle
   would call them synced. `Engine.uploaded` compares the handle with
   `os.Lstat(path)` (`os.SameFile`); on a mismatch it records the remote with
   no local fingerprint and returns the retryable `errReplaced`, so the retry
   pushes what is there. Found live over SFTP (pause, edit both, resume).
   `Engine.stillAt` is the one test, and every route that records a handle's
   reading as a baseline asks it: the whole-file `Put`, M6's range write, gate
   3's unchanged skip and the divergence check. **The retry after
   `errReplaced` drops the event's extents** — they describe the replaced
   file's writes, and splicing them from the new one made a remote that
   existed nowhere (4 of 16 MiB, in `TestARangeWriteReplacedUnderItIsPushedWhole`).
