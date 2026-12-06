---
paths:
  - "internal/app/*.go"
  - "internal/config/**"
  - "internal/claim/**"
  - "internal/syncengine/nested*.go"
---

# Composition, config and multi-mount (M8)

*Level 1 brief; `AGENTS.md` has the map. Long form: DESIGN.md §2.8.*

## Where it lives

- `internal/app` — the composition root below `main` (M8): `Mount` (Open/Run/Close
  for one mount) and `App` (N of them, with the cross-mount guards in
  `validate.go`). Provider-agnostic; it names a provider *kind*, never a type.
- `internal/config` — the TOML config file (M8): accounts, mounts, XDG paths, and
  the append-only account writer `drivel login` uses. Knows no provider.

- `internal/claim` — leaf: the `.drivel-backing` marker each mount writes at its
  backing root and holds an flock on, so a second drivel *process* can see it
  (MC-47's cross-process overlap; `app.Validate` covers one process only). Read by
  `app.Open` (refuse inside a live claim) and the sweep's walk (prune a marked
  subtree, and on Linux a foreign `fuse.drivel` mountpoint).

## Status

M8 multi-account & multi-provider **shipped**: N mounts per process from a TOML
config, a provider registry, account-scoped login. See "Multi-account" below.

## Multi-account & multi-provider (M8)

One process, N mounts, each with its own credentials, state DB, index and engine.
Everything below the wiring was already per-instance, so the milestone is about
composition — and about the ways several mounts can corrupt each other.

1. **The three-phase lifecycle is not cosmetic.** `app.Open` acquires, `Run` serves
   then drains, `Close` releases. That split is what lets a process that fails to
   bring up mount 3 of 5 unmount and drain the two that came up. Inside `Run` the
   per-mount ordering is load-bearing: unmount → **wait for the inbound loop** →
   `close(events)` → wait for the engine's bounded drain, engine on a **detached
   context**. `App` aggregates around that; it must never collapse it into one
   cancellation. (gosec flags the detached context — the waiver is deliberate, not an
   oversight.)

   **The inbound wait is newer than the rest and is a fix** (Group V, 2026-10-09):
   `Run` used to return once the engine had drained, leaving `down.Run` to notice
   the cancelled context on its own, so `Close` shut the state DB under a live sweep
   — `[sweep] delete pass: database not open`, which abandoned the delete pass and
   skipped `FinishSweep`, parking a sweep that had actually finished. **Cancelling a
   goroutine is not the same as waiting for it**, and the version that costs data is
   in-place mode: the backing path is `/proc/self/fd/N`, and once `Close` has closed
   that descriptor the number can be reused, so a download still writing through it
   writes into whatever took it. Both waits are bounded and the inbound one is the
   shorter (`inboundDrainTimeout`, 10s against the engine's 30s) because an
   unfinished sweep is resumed and an unfinished download is retried, while the
   engine holds uploads nothing will re-offer.
2. **`app.Validate` runs before anything opens, on the flag path too.** Each guard
   exists because the failure is otherwise a deadlock, an opaque five-second bbolt
   timeout, or a file synced to the wrong account: shared state DB (each engine
   reads the other's echoes as its own baseline — which is also M7b's *delete*
   baseline), either direction of backing-tree/mountpoint overlap (§2.7's cardinal
   rule, generalised), shared mountpoints, duplicate names, and **a state DB inside
   a backing tree** — the one that needed no second mount to be wrong, since the DB
   syncs itself and its own writes generate more events.

   **Every one of those guards is intra-process, and MC-47 measured what that
   costs** (2026-10-10, two real processes over a local sshd). The shared state DB
   is the one shape with a second line of defence: bbolt's flock refuses the
   newcomer in 5s, the live file is untouched, and `state.unreadable` excludes
   `ErrTimeout` so it is never moved aside — the fix there was the *message*, which
   named the operation twice and the cause not at all. The overlap shapes have
   nothing: two drivels whose backing trees nest multiply content without bound,
   one level per sweep interval in each direction, with **no component
   misbehaving** — A's walk correctly pushes a local-only file, B correctly
   materialises a remote one, and the paths just keep getting longer. What does
   *not* happen is a delete storm, and the reason is structural: `applyDeletes`
   walks `EachUnseenEcho`, so a path hidden *locally* (an emptied mountpoint) is
   the "would materialise" row and never a delete row.

   **Guarded since 2026-10-17 by `internal/claim`**, the test plan's §4.18 options
   built as written. Each mount writes `.drivel-backing` at its backing root and
   holds an exclusive **flock** on it from `Open` to `Close` — flock and not fcntl,
   because an fcntl lock drops when *any* descriptor on the file closes, so the
   probe would release the holder's own claim. Three readers, and the split is
   the point: `Open` walks **up** from its backing root (exclusive), mountpoint
   and state-DB directory and refuses a *live* claim (the child started second),
   and `Acquire` refuses a second process on the same directory; the sweep's walk
   prunes any subdirectory holding a marker (the parent started second, which no
   up-walk can see) and, on Linux, any `fuse.drivel` mountpoint from mountinfo
   (shape (c), deliberately narrower than "do not cross filesystems", which is
   the user's call). **The lock is what "live" means**: a stale marker is a note,
   never a refusal, or an old directory becomes a permanent veto. Another
   process's *state DB* inside this tree when this mount starts second (an
   ordinary file of any name, so no up-walk sees it) is caught at the push
   instead: `pushContent` declines a file someone holds an exclusive **flock**
   on (`claim.HeldByAnother`), which bbolt does for every database open for
   writing. **Since 2026-10-20 a flock taken *through* the mount reaches the
   backing file as well**: `vfs` negotiates `CAP_FLOCK_LOCKS` alone (never
   `EnableLocks`, which also forwards POSIX locks, whose per-process,
   any-close-releases semantics go-fuse's OFD-lock loopback gets wrong) and
   `fileHandle.Setlk` applies it to the backing descriptor; a blocking request
   polls the non-blocking form so a FUSE interrupt can end it. **Forwarding
   would have been a regression on its own**: the decline is not retried, and
   it was safe only because a holder visible on the backing tree was never a
   mount user — `flock f -c 'echo x >> f'` holds the lock on a descriptor that
   never writes, so its append was declined and nothing announced it again. So
   `vfs/flock.go` records exclusive holders per path and, when the last one goes
   (unlock, downgrade, release), re-announces a path that had a content event
   while one stood, as a **whole-file** event (the declined event's extents went
   with it). And **every pass now refuses another drivel's nested tree, not
   just the walk** (`syncengine/nested.go`, `notSynced` = `Conflicts.Syncs` plus
   `claim.NestedUnder` and a 5s-cached mountinfo read): until then a write
   *through* this mount into the nested tree was pushed to this mount's remote,
   and a pull wrote this remote's files into the other mount's tree — which sent
   them to *its* remote, another account's — and a remote deletion deleted the
   other mount's files. A rename across the edge is a removal or a creation,
   exactly as for a private conflicts folder. **The marker name is reserved in both
   directions** (`syncengine.reservedPath`, at any depth): pushed, a nested
   drivel's marker written *through* this mount reaches every client and their
   walks prune that subtree for good; pulled, a remote object of the name
   overwrites the live marker, and a remote deletion of it removes it.
3. **The registry is a value, not a package-global.** No `init()` registration, no
   import for side effect. It would be the only process-global mutable state in the
   tree, in the milestone whose premise is that there isn't any — and the explicit
   form is what lets a test register `gdrive` twice and run two Drive stores at
   once, which is M8's seam proof. **The pseudo-provider is test-only and stays
   that way**; nothing shipped registers a duplicate.
4. **Provider config crosses the seam undecoded** — since M9 as the TOML text the
   user wrote (`provider.Config`, whose `Decode` fills a provider-defined struct),
   because a closure cannot cross a process boundary. `internal/config` must never
   learn what a Drive folder ID is. Adding a provider touches neither package.
5. **The config file is only ever appended to, never re-serialized.** TOML was
   chosen for comments; any encoder round trip drops them all. `login` prints an
   existing account for the user to reconcile rather than replacing it.
6. Unknown config keys are an **error** — `lazzy = true` doing nothing is the same
   failure as a flag that stopped being read. Free-form regions (an account's
   provider settings, `[mount.provider]`) are exempt because that is their purpose.
   `max-deletes`/`sweep-interval` are pointers so an explicit `0` survives; merging
   it with "unset" would silently uncap M7b's delete guard.
7. Inside a provider table a value is path-expanded **only when written like a
   path** (`~/`, `./`, `../`). This layer cannot know which keys name files, and
   rewriting a Drive folder ID would be silent corruption. `login` writes absolute
   paths so the common case never relies on it.
8. **Logging is per mount** and a single mount stays unprefixed, so its output is
   byte for byte what it was pre-M8. New log calls belong on `e.logf`/`d.logf`/
   `d.logf`/`n.logf`, never `log.Printf`.
