---
paths:
  - "internal/provider/sftp/**"
  - "docs/user/sftp.md"
---

# The SFTP provider (M18)

*Level 1 brief; `AGENTS.md` has the map. Long form: DESIGN.md §9, M18 and the M17–M21 group preamble.*

## Where it lives

- `internal/provider/sftp` — SFTP impl (M18): the first path-addressed backend, so
  it carries no path index and no `ChangeSource`, and it is the first `RangePutter`
  in the tree. Host key verification fails closed. See "SFTP" below.

## Status

M18 SFTP **shipped**: the second provider, path-addressed, no change feed, and the
tree's first real `RangePutter`. See "SFTP" below.

## SFTP (M18)

The second provider, and the first that is **path-addressed**. Everything that
makes it different from `gdrive` follows from that plus one absence, so most of
`gdrive`'s machinery has no counterpart here on purpose.

1. **No path index, and adding one would be a mistake.** `Put`/`Mkdir`/`Move`/
   `Remove`/`Get`/`Stat` are each one protocol call over the path the seam already
   speaks. `internal/pathindex` stays Drive-private; an index here would be a cache
   keyed by its own value.
2. **No `ChangeSource`, and the sweep *is* the inbound path.** SFTP has no
   notification of any kind, so `-sweep-interval` is the **poll interval** and its
   24h default is wrong for every SFTP mount — the user docs say so and so does the
   man page. Do **not** synthesize a feed by polling-and-diffing: M7b already is
   that, with the delete guards that make an inferred deletion safe.

   This is what forced the seam change M19–M21 inherit: `Downloader.src` may be
   nil, `Run` branches once into `runWithoutFeed`, and `app.Mount` wires a
   downloader for `ChangeSource` **or** `Enumerator`. **The empty cursor must never
   be persisted** — `state.Cursor` would report `ok=true`, `startFeed` would read
   that as "already tailing this remote", and every mount after the first would
   skip its startup sweep, i.e. skip inbound sync entirely. `runSweep` guards the
   `SetCursor` with `hasFeed()` for exactly that reason.

   **The second consequence is `-materialize`, and it changes meaning on a feedless
   backend**: `wouldMaterialize` gates the sweep's "new remotely" row *only*, so
   with a feed the flag governs the content that predates the first cursor and
   nothing else — anything created later arrives through `d.apply` regardless. With
   no feed it governs **everything inbound, forever**, so an eager SFTP mount
   without it is permanently upload-only. Found by running two of them (MC-47's
   rig, 2026-10-10): both pushed, neither received, and the sweep said
   `1 not fetched (add -materialize to download them)` every three seconds — the
   product reporting itself correctly against docs that had never mentioned the
   flag. `docs/user/sftp.md` owns that fact now. M19–M21 inherit it; it is not a
   reason to change the default, because a flag that means "download the whole
   remote tree" must stay a decision rather than a side effect of mounting.
3. **`RangePutter` is real, and this is the milestone's point.** SSH_FXP_WRITE takes
   an offset, so M6's gate 2 finally runs against a server rather than a fake. The
   contract is re-checked in `PutRange` and not merely trusted: `O_WRONLY` with no
   `O_TRUNC` and no `O_CREATE`, extents validated before the handle is opened, and
   a remote size that disagrees is an error. Failing is cheap — the engine falls
   back to a whole-file `Put`.
4. **`ContentHasher` is absent, and the reason is the library.** Gate 3 needs a
   server-computed digest; OpenSSH's server has no `check-file`, and `pkg/sftp`
   exposes no way to send an arbitrary extended request, so it is unreachable even
   where a server offers it. Costs nothing: `syncengine.contentMatches` returns
   early on an empty `RemoteFile.Hash` before reading a local byte. If it ever
   becomes reachable it is a **per-session** capability — a wrapper type chosen at
   dial time, never a method on `Store`.
5. **`Version` is `mtime:size` and carries the echo identity alone.** The rsync
   heuristic with the rsync caveat: SFTP's mtime is whole seconds, so a remote edit
   preserving the exact byte length *and* landing in the same second as our own
   write reads as our echo and is not pulled until something else touches the file.
   Documented, not mitigated — the alternatives are worse. **Since 2026-10-20 the
   mtime is the writer's local edit time, not the rename's** (`Upload` stamps the
   temporary before it is renamed, so the object never shows another time), so
   the collision is now two same-length edits in one second rather than two
   uploads; a block-wise `PutRange` still leaves the server's time.
6. **Host key verification fails closed and that IS the milestone.**
   `ssh.InsecureIgnoreHostKey` is absent from the tree and
   `TestInsecureIgnoreHostKeyIsAbsentFromTheTree` greps for it (it is a grep because
   the failure it guards against is someone adding the hatch in a package that does
   not exist yet). `Open` additionally proves *offline* that the host is listed, by
   the documented `knownhosts.KeyError.Want`-is-empty idiom, so the commonest
   misconfiguration is a startup error naming the file rather than a retry loop.
   **There is no password and no passphrase option and there must not be one** — a
   credential in cleartext beside the file it protects, for an account that usually
   grants a shell. Encrypted key ⇒ agent.
7. **`Put` is write-to-temp-then-rename, and the temp name is unique per call.**
   The whole-file `Put` is the fallback behind every M6 gate so it runs constantly,
   and an interrupted in-place write would leave the remote truncated with no
   digest gate to ever notice. `Enumerate` skips the `.drivel-upload.` prefix so a
   temporary stranded by a dropped connection is neither materialised locally nor
   later inferred as a deletion. `conn.rename` takes `posix-rename@openssh.com`
   when the session advertises it — the fallback is not just slower, it has a
   window where the destination is absent.

   **Uniqueness is the correctness half and it was missing until MC-40**
   (2026-10-13). The name was `tempPrefix + path.Base(abs)` — a function of the
   destination alone — so two `Put`s of one path opened one server-side file,
   wrote at their own offsets, and the loser went on writing through its handle
   into the file the winner had already renamed into place: a destination holding
   a mixture of two uploads, with an echo recorded saying it holds one of them.
   Reproduced at 4 MiB in `TestConcurrentPutsOfOnePathDoNotShareATemporary`,
   which reports the mixture's composition and fails every run against the old
   name. **Two writers is not a rare shape**: within one mount the reconciler
   pushes through `Engine.Push` while the worker pool may be pushing the same
   path, and across mounts the server-side name is a *shared namespace*, so two
   clients collide however carefully either one is ordered. `crypto/rand` and not
   a counter, for that second reason. The destination's name is kept but capped
   (`tempBaseMax`), because a stranded upload should say what it was and because
   prefix-plus-a-long-name used to exceed the 255-byte limit on its own.

   **What it costs is self-cleaning, and that is now the normal case rather than
   a rarity.** A stranded temporary used to be overwritten by the next `Put` of
   the same path and renamed away with it. It is not any more — and the plugin
   liveness fix (M9 rule 10) makes one *likelier*, because the backend now exits
   promptly instead of unwinding, so the `Put`'s own `Remove` of its temporary
   does not run. It stays invisible (`Enumerate` skips it) and costs quota.
   **Reclaimed since 2026-10-17**: `Enumerate` removes a temporary whose mtime is
   older than `staleTempAge` (24h). The clock that matters is *time since the last
   write*, not upload duration — SSH_FXP_WRITE moves the server's mtime, so a live
   upload of any length stays young and only a dead one ages — which is why the
   threshold need not exceed the longest plausible upload after all, only
   comfortably exceed clock skew between client and server. A failed `Remove` is
   ignored; the next sweep tries again.

   **`Create` (provider.Creator) links the temporary instead of renaming it**
   when the session offers `hardlink@openssh.com`, because `link(2)` refuses an
   occupied name, which makes create-if-absent atomic: two clients creating one
   path cannot both win. Without the extension it is a check and then a rename.
   `TestCreateLosesARaceWithoutReplacing` writes the destination mid-upload, and
   it fails with the link swapped for a rename.
8. **`Remove` is permanent and there is nothing behind it** — the group-wide
   decision above, arrived at here first. `-max-deletes` is the only guard, and
   `docs/user/sftp.md` says so in those words. Don't re-open it per backend.
9. **Enumeration is a breadth-first descent whose cursor is the frontier**, since
   there is no recursive list. Parent-first by construction, so gdrive's parking
   machinery has no counterpart. A directory that vanished mid-sweep is skipped;
   **every other listing failure abandons the sweep**, because a sweep that quietly
   omits a subtree still reports itself complete and the delete pass would then
   propose deleting everything under it.
10. **Containment is structural, not checked.** `path.Join(root, p)` resolves a
    leading `..` by climbing *out* of root; `conn.abs` cleans against a virtual `/`
    first so it collapses instead. A test asserts the property — it caught the bug.
11. **Reconnection is discard-and-redial, not a healing wrapper.** A dead session is
    dropped (`Store.drop`, which only clears the conn it was handed, so a slow
    worker cannot tear down its replacement) and the error is returned **retryable**
    so the engine's existing backoff re-drives the operation onto a fresh
    connection. `io.EOF` counts as a dead transport here — safe only because `Get`
    hands the caller the remote handle directly and `Put`/`PutRange` copy from local
    readers, so no ordinary end-of-file reaches `classify`. Getting this wrong made
    a dropped connection permanent and stalled the mount until restart.

12. **A hashless provider could not apply a remote deletion at all, and this was
    found by running it, not by a test.** `reconcile.matchesBaseline` compared a
    local MD5 against `state.Echo.Hash` — the *remote's* digest, always empty here
    — so every file read as "diverged", and a file deleted on the server was kept
    locally and pushed straight back on the same sweep, forever. `state.Echo` now
    carries **`LocalSize`/`LocalMTime`**, a fingerprint of the *backing* file taken
    when the baseline was written, and `matchesBaseline` falls back to it when
    `Hash == ""`. Three things are load-bearing: it fingerprints the **local** file
    (nanosecond mtime, so any write moves it — not the coarse wire mtime `Version`
    is stuck with); **a zero `LocalMTime` means "not recorded", never "matches"**
    (old state DB, directory, failed stat — the wrong answer there deletes
    somebody's edit); and the push side records it **after** the upload, because a
    write that landed mid-upload has already queued another event that will
    re-record it, while a pre-push fingerprint would describe bytes no longer on
    disk. Drive takes the digest branch exactly as before.

    **The pull's §6 check had the same hole and kept it until 2026-10-18**:
    `applyTo` ran the conflict test only when the remote reported a hash, so
    on every hashless backend an unpushed local edit was overwritten by the
    next remote change with no copy — the user docs promised one. Found by
    MC-31 over a real sshd, where it left c2 holding c1's bytes and the remote
    c2's. `hashlessLocal` now answers it: `fingerprintDiverged` against a
    fingerprinted baseline (the third caller, so all three agree), else the
    bytes — different length is a conflict, equal length fetches and compares,
    which costs nothing the apply was not going to spend. `hashless_test.go`.
13. **Directories report a constant `Version` (`"dir"`).** Empty made
    `Echo.Matches` false for every directory every pass, so the downloader
    re-created and re-logged each one — invisible at Drive's 24h sweep, the entire
    log at a 3s poll. Their mtime is no better: it moves when a child is added.

**The tests run a real SSH server with a real SFTP subsystem in-process over
loopback** (`server_test.go`), against a real temp directory. A hand-written fake
would encode this package's beliefs about the protocol, which is precisely what a
provider gets wrong. It is also what covers the dial, auth and host-key paths.

**Verified against OpenSSH on 2026-09-10** through a real mount (`sshd` +
`internal-sftp`): pre-existing tree materialised, local write pushed, remote edit
pulled, rename and delete both ways, the diverged-copy guard held, and a 4 MiB
edit to a 64 MiB file moved 4 MiB with the two left byte-identical. Two of the
items above (12 and 13) were found by that run and by nothing else — **a green
unit suite is not evidence this backend works**. Still unrun: a server *without*
`posix-rename@openssh.com`, and anything that is not OpenSSH. Setting up a rig: an
**external** `Subsystem sftp .../sftp-server` runs through the login shell, so any
byte that shell prints corrupts the stream and reads as `packet too long` —
OpenSSH's own client fails the same way, it is not a drivel bug. Use
`internal-sftp`.
