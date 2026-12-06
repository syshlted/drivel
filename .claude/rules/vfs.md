---
paths:
  - "internal/vfs/**"
  - "internal/mount/**"
  - "internal/syncengine/sparse*.go"
---

# The FUSE mount: vfs, mount modes, special files

*Level 1 brief; `AGENTS.md` has the map. Long form: DESIGN.md §2.1, §2.7; §9, M15.*

## Where it lives

- `internal/mount` — the mount-backend seam: `Backend` interface + `Options`, and
  `ResolveBacking` (separate-dir vs in-place). Platform bits in `backing_*.go`.
- `internal/vfs` — the go-fuse mount backend: loopback that proxies to the backing
  store and emits an `fsevent.Event` per mutation. Reads/lookups/attrs pass through.
  `special.go` holds M15's refusals and skips; `mountopts_*.go` the compulsory
  `nodev`/`nosuid`, which is per platform for a reason (see "Special files" below).

## Mount modes

`drivel mount -mount DIR -data BACKING` uses a separate backing directory
(portable; required off Linux). Omitting `-data` selects **in-place mode**: the
mount dir is its own backing store, so files remain in it after Drivel exits. It
works by opening a dirfd to the mountpoint *before* mounting and routing backing
I/O through `/proc/self/fd/N` (Linux-only). **Cardinal rule:** in in-place mode,
never access the backing store by the mountpoint path — only via `backing.Path`
(the `/proc/self/fd/N` handle) — or reads/writes recurse into our FUSE handler and
deadlock. See DESIGN.md §2.7. New mount backends implement `mount.Backend`; keep
everything below the seam provider- and FUSE-agnostic.

## Special files & mount safety (M15 items 1–3)

What a path-addressed cloud store cannot hold, and what the mount does about it.
Four rules; the first three are the milestone and the fourth is what writing it
turned up.

1. **`nodev`/`nosuid` are compulsory and the list is per platform.** No flag
   disables them. `internal/vfs/mountopts_{linux,darwin,freebsd}.go` — and it has
   to be three files, because **FreeBSD would fail to mount at all** with `nodev`
   in the list: its kernel dropped `MNT_NODEV` (only devfs holds device nodes, so
   the property holds by construction) and `mount_fusefs` parses `-o` against a
   fixed table and exits non-zero on an unknown option — `mount_fusefs: -o dev:
   option not supported`, verified on 15.1. The options cover the **mountpoint**
   and say nothing about the backing store, which is an ordinary directory
   reachable without the mount; §10.4's mask-setuid/setgid rule still stands alone.
2. **Hard links are refused with `EPERM`** (`vfs/special.go`). Not a limitation
   being reported — a refusal chosen over the alternative. Falling through to the
   loopback created the link, emitted no event, and left two *regular* files the
   sweep pushed as two diverging remote objects, having told the caller it worked.
   `EPERM` is what `link(2)` documents for a filesystem that cannot make them.
3. **Non-regular files are skipped and the skip is logged, at both sites that
   decide it** — `vfs.node.Symlink`/`Mknod` when the mount declines to emit, and
   `reconcile.pushLocalOnly` when the sweep's walk steps over one, with a count in
   the sweep summary. The wording is **duplicated on purpose**: `vfs.specialKind`
   and `syncengine.kindOf` say the same words from different input types, because
   sharing one helper means the sync core importing the mount backend, which drags
   go-fuse into every build of it and costs §2.9's cross-compile proof. Keep them
   in step; each side has a test.
4. **A regular file is regular however it was made.** `Mknod` with no type bits
   creates one, so that branch emits `OpCreate` like `Create` does. Silence there
   would make syncing depend on which syscall wrote the file — MC-12's push-path-
   versus-sweep disagreement arriving by a second route, and a bug wherever it
   appears.

**FreeBSD cannot create a special file through the mount at all**, so item 3's line
has nothing to describe there: fusefs sends `rdev = ~0` on the MKNOD for a fifo
while FreeBSD's `mknod(2)` takes `S_IFIFO` only with `dev == 0`, and its `mknod(2)`
refuses `S_IFREG` outright (on plain ZFS too, not just through a mount). Both are
below drivel, neither risks data — loud `EINVAL`, no file — and the tests **assert**
them rather than skipping, so the platform is pinned. Don't "fix" this by rewriting
rdev; it is go-fuse's loopback, and device nodes are not ours to invent.

## What is left of M15

**M15** special files, POSIX metadata & mount safety — **items 1–3 shipped
(2026-09-08); 4 and 5 remain.** See "Special files" below for what landed and the
three things the FreeBSD run corrected. What is left: **POSIX mode/ownership/ACLs
get two per-mount channels** (item 4), provider metadata or a bound sidecar,
because Drive carries no `mode`/`uid`/`gid` at all and because putting permissions
in a cloud API is a disclosure some users refuse; the record must name its path
*and* carry a content digest, or a conflict copy grafts one file's ACL onto
another's bytes. It is a milestone of its own and needs the provider-metadata
capability first. **Two of its symptoms are mitigated without it (2026-10-20),
in `syncengine.fetchTo`**: a download over an existing file keeps that file's
permission bits (never setuid/setgid/sticky — §10.4's mask), a new one stays
`0600` by the owner's choice; and all-zero 4 KiB blocks are left unwritten
(`copySparse`), so a sparse file is sparse again on the receiving side. Neither
carries anything across the seam, which is why neither is item 4. **Symlinks are deferred on purpose** (item 5, and it needs item
4): the human-readable pointer file is a good body and a bad *identity*, because
content-as-identity forces the sweep to download every small file to classify it,
and it is a symlink-injection channel. Cygwin and Git LFS both use two signals with
the out-of-band one primary; that is the shape to copy when it lands.
