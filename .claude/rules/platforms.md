---
paths:
  - "**/*_darwin*.go"
  - "**/*_freebsd*.go"
  - "**/*_bsd*.go"
  - "**/*_other*.go"
  - "**/*_unix*.go"
  - "internal/hydrate/xattr*.go"
  - "internal/syncengine/alias*.go"
  - "internal/mount/backing*.go"
  - "internal/vfs/mountopts*.go"
  - "docs/user/platforms.md"
---

# Platform support

*Level 1 brief; `AGENTS.md` has the map. Long form: DESIGN.md §2.9 (the full matrix).*

## Platform support

Tested on Linux and FreeBSD; macOS is compile-verified only. The whole tree
*compiles* for `darwin/{amd64,arm64}`,
`freebsd/*` and every `linux/*` arch; on `windows/amd64` everything builds except
`internal/vfs` (and `app`/`config`/`cmd`, which merely import it). **Every
cross-compile failure on every target traces to go-fuse and nothing else** — which
is the strongest available proof that the §2.5/§2.7 seams hold. Adding a platform is
a `mount.Backend`, never a port. DESIGN.md §2.9 has the full matrix and reasoning;
don't re-derive it, and don't promote "builds" to "supported" without a live test.

Four things differ off Linux. The second is now a *filesystem* matter rather than a
platform one, and the fourth is not a degradation at all — it is a kernel behaviour
the mount layer has to accommodate:

1. **In-place mode is Linux-only** — `/proc/self/fd/N` has no portable equivalent;
   `openInPlace` refuses elsewhere. `-data` is mandatory there.
2. **M5's xattr marker is implemented on all three platforms (M10) and absent on any
   backing store that cannot hold it.** `hydrate/xattr_unix.go` is one body for linux
   **and** darwin over `golang.org/x/sys/unix`; `xattr_freebsd.go` is separate
   because `extattr_*` takes the namespace as an argument; `xattr_linux.go` /
   `xattr_darwin.go` hold only the missing-attribute errno (`ENODATA` vs `ENOATTR`)
   and the native-store probe. Keep the linux+darwin body shared — it is what makes a
   Linux test run cover the macOS code on a platform no maintainer can run. **The
   freebsd file is verified on its own OS (2026-09-06, FreeBSD 15.1, `=all`, nothing
   skipped, `TMPDIR` on ZFS); the darwin half is not — don't promote it.** Neither
   thing that file feared appeared on FreeBSD: no short write from
   `extattr_set_file`, and no sign of the `//go:uintptrescapes` wrappers failing.

   **The marker name is per platform**: `user.drivel.placeholder` on linux/darwin,
   `drivel.placeholder` in `EXTATTR_NAMESPACE_USER` on freebsd. Always
   `hydrate.XattrName`, never the literal.

   **Where the backing filesystem has no user xattrs, `-lazy` is unsafe, full stop**
   — exFAT/FAT, a tmpfs `/tmp` on FreeBSD. `setxattr` fails, `CreatePlaceholder`
   continues unmarked, and there is then no placeholder record at all, because
   **`IsPlaceholder` reads the marker and nothing else**. The state DB does *not*
   stand in: its hydration entries cache present ranges (`Hydrator.Ranges`, which
   nothing outside tests reads) and no path has ever consulted them for
   placeholder-ness. Docs said otherwise until M10 — "don't delete the state DB" was
   never the mitigation; "don't run `-lazy` there" is.

   **WSL2's drvfs was on that list until 2026-09-29 and should not have been**, and
   the correction is worth more than the entry was: the thing that decides is the
   **underlying Windows filesystem**, not the drvfs layer. `/mnt/c` mounts as 9p
   with `aname=drvfs` and maps Linux user xattrs onto NTFS extended attributes, so
   the marker **set, read back, listed, survived `sync`, and survived a full
   `wsl --shutdown`** — measured, not assumed. The same mount over exFAT would still
   fail, which is exactly the point. Do not put drvfs back on the list; put the
   *filesystem* on it. `/mnt/c` is still a poor `-data` for an unrelated and
   stronger reason — NTFS is case-insensitive, which is rule 3 below.
3. **A case-insensitive backing filesystem is a correctness surface**, and macOS
   defaults to one (APFS and HFS+). Drive is case-sensitive, so `Foo.txt` and
   `foo.txt` collide into one local path — the MC-30 sibling problem arriving by a
   second route. **Detected and reported since 2026-10-20, not emulated**
   (`syncengine/alias.go`): `app.Open` runs `ProbeFolding` on the backing root
   (case and Unicode normalisation) and warns; on a folding store the pull
   refuses a remote path whose components resolve to an entry *stored under a
   different name* (`aliasOf`), because the temp-then-rename download onto
   `foo.txt` replaced `Foo.txt`'s bytes and kept its name — measured on a casefold
   tmpfs, as was a case-only `rename(2)` succeeding and doing nothing. A remote
   removal of the folded name and the sweep's `deleteGone` leave the other file
   alone; the engine uploads a write made through the mount under another
   spelling under the stored name; a reported folder move that only changes case
   goes through a temporary name (`moveEntry`). The stored name comes from an
   `O_PATH` descriptor's `/proc` link on Linux and from the directory listing
   elsewhere. **Tested on a Linux casefold tmpfs, not on APFS** —
   `DRIVEL_CASEFOLD_DIR` runs the real-filesystem tests; a live macOS run is
   still owed. Only the root is probed, so a `+F` directory below a
   case-sensitive root is not covered.
4. **A kernel may read through a write handle, so `node.Open` opens the backing file
   readable whatever the caller asked for.** FreeBSD's fusefs fills a buffer-cache
   block before writing part of it and falls back to the write filehandle for that
   read-modify-write, so a READ arrives on a handle opened `O_WRONLY`; the backing
   fd is then write-only, go-fuse preads it to serialise the fd-backed `ReadResult`
   when it writes the reply, and the `EBADF` surfaces as the *write* failing. It is
   deliberately unconditional rather than build-tagged, so Linux CI covers the path
   — the `xattr_unix.go` argument again — and the fallback to the caller's flags is
   not decoration: write permission does not imply read permission. Found by running
   `internal/vfs` on FreeBSD; darwin shares the same go-fuse reply path, so if
   macFUSE does the same thing the case is already covered. `Create` needs no
   equivalent: its handle only ever needs blocks it authored.

5. **The fstab mount helper (M16) is Linux-only**, by mechanism rather than
   omission: the `/sbin/mount.<type>` lookup, the helper argument protocol, the
   privilege drop and the re-exec handshake are all how Linux brings a filesystem
   up unattended. `runMountHelper` refuses elsewhere and says to run `drivel
   mount`. The *option parser* is deliberately in the portable file, so its tests
   run on every platform.

**On macOS a successful `setxattr` does not mean the filesystem stored it.** On a
volume without native EAs (exFAT, FAT, some SMB/NFS) macOS emulates them in an
AppleDouble `._name` sidecar, which would put M5's marker in a *file inside the
backing tree* — synced like any other file and detachable from what it describes.
`xattrNative` (darwin) probes for the sidecar and reports emulation as "no xattrs".
Don't drop that check for looking redundant; keep macOS backing dirs on APFS/HFS+.

**On FreeBSD the `//go:uintptrescapes` wrappers are load-bearing, not decoration.**
x/sys types the extattr buffer as a `uintptr`, which neither keeps the array alive
nor survives a stack copy, and escape analysis confirms the buffer would otherwise
stay on the stack. `runtime.KeepAlive` does not fix this one. Also: `extattr_set_file`
returns a byte count, so a short write is a real case there and must stay an error.

**macOS specifics.** go-fuse probes exactly two paths (`mount_macfuse`,
`mount_osxfuse`) — verified in v2.10.1 *and* v2.11.0 — so **FUSE-T does not work**,
and it is not a build-tag away: go-fuse speaks the raw FUSE protocol rather than
linking libfuse, which is FUSE-T's integration point. If that is ever fixed, the
selection must be **runtime detection, not build tags** — which helper exists is a
property of the running machine.

**Licensing is not in conflict with macFUSE, and under MPL-2.0 barely arises.** The
copyleft is per file and never reaches a separate program, so there is no combined-work
question; go-fuse also contains no cgo and does not link libfuse, which is why the same
answer held under AGPL. The only rule this imposes is a distribution one: **never
bundle macFUSE, never ship an installer that fetches it.** macFUSE 4.x's own non-free
terms are a burden on the user, not a licence conflict — don't restate them as one.
§2.9.2 has the argument and flags it as belt-and-braces now.

**Windows is a decided non-goal, not a gap** (§2.9.4): WSL2 covers the audience,
Drive for Desktop covers the rest, WinFsp/cgofuse forfeits the pure-Go build, and
NTFS case-insensitivity opens a *new* variant of the MC-30 same-name-sibling problem
(Drive is case-sensitive; `Foo.txt` and `foo.txt` collide into one local path). Keep
the seam clean anyway — the cross-compile shows that costs nothing.

## M10 status

**v2, planned** (DESIGN.md §9 has the detail). **M10** platform parity — both xattr halves are written; **FreeBSD has been
run on its own OS (2026-09-06), macOS has not**: one shared linux+darwin
implementation, plus FreeBSD `extattr_*` in its own file (different API, namespace
as an argument, so `hydrate.XattrName` is now per platform — `drivel.placeholder`
there, `user.drivel.placeholder` elsewhere). What remains is the macOS run and the
two FUSE-T questions, so M10 is open. Writing it also corrected a claim these
notes had carried since M5: losing `drivel-state.db` was never what turned a
placeholder into an empty file — no marker means no placeholder record at all.

**The FreeBSD run found nothing wrong with M10 and one real bug underneath it**, so
don't read a green xattr suite as a green platform. `DRIVEL_REQUIRE_TESTENV=all`
on FreeBSD 15.1 passes now; on the first attempt four `internal/vfs` tests failed,
every one of them writing through an `O_WRONLY` handle — see "Platform support"
below for why the backing file is opened readable regardless.

Independent of M9, nothing waits on either.
