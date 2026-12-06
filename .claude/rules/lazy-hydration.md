---
paths:
  - "internal/hydrate/**"
  - "internal/vfs/xattr*.go"
  - "internal/vfs/hydrate_test.go"
  - "internal/vfs/file.go"
  - "internal/syncengine/lazy_test.go"
  - "docs/user/lazy-mode.md"
---

# Lazy hydration (M5)

*Level 1 brief; `AGENTS.md` has the map. Long form: DESIGN.md §9, M5; §2.1 for `-xattr`.*

## Lazy hydration (M5)

Three invariants; breaking any of them loses user data.

1. **The xattr is authoritative and the DB is not a fallback.** The marker
   (`hydrate.XattrName` — per platform since M10, never the literal) lives on the
   backing file; the `RangeSet` in `internal/state` caches present *ranges* and
   nothing else. `IsPlaceholder` reads the marker and only the marker, so **no
   marker means no placeholder record at all**, immediately — not "after the DB is
   lost", which is what these notes wrongly said until M10. The practical
   consequence is invariant 2's: on a backing filesystem with no user xattrs
   (exFAT/FAT, a tmpfs `/tmp` on FreeBSD) `-lazy` is unsafe and `app.Open` refuses it (a warning until 2026-10-17);
   the mitigation is eager mode or a different `-data`, never "keep the state
   DB". **The test is the filesystem, not the platform** — see "Platform support"
   for why WSL2's drvfs was wrongly on this list.
2. **Never push a placeholder.** `syncengine.Placeholders` gates every content
   upload. A placeholder holds zero bytes at full apparent size, so uploading it
   replaces the remote file with nothing. The guard fails **safe**: unsure ⇒ report
   "placeholder" ⇒ skip. Do *not* replace it with a size heuristic — a legitimate
   truncate-to-zero looks identical and must still sync.
3. **Hydrate on first I/O, not on `Open`.** `fileHandle.ensureResident` does it, so
   open/truncate/rewrite fetches nothing. FUSE delivers `O_TRUNC` as a separate
   `Setattr` unless `atomic_o_trunc` is negotiated, so `Open` handles only the
   atomic case (dropping the mark), and `Setattr` handles truncation.

**Hydration is not durable, and that decides what lazy mode is for** (MC-60,
2026-10-16). A hydrated file is an ordinary file with no marker, so the next
inbound change for that path takes the eager branch: `statMD5` hashes the whole
local copy, finds it equal to its baseline, and `materialize` replaces it with a
fresh placeholder — `[pull] placeholder`, not `[pull] restamp`, which is how to
tell the two apart in a log. Measured on a 1 GiB file: the lazy peer held 4096 B
against the eager peer's gigabyte, read it in 52s on demand, and the next 4 KiB
edit threw that copy away. So **lazy mode trades bandwidth for disk and latency,
and only for files nobody opens** — a client that reads a file after every change
pays exactly what an eager one pays, on the read's critical path, plus a full
local hash per change. Nothing here is a bug: the discarded copy was synced, so
there was nothing for §6 to protect. Don't "fix" it by keeping hydrated content,
which would make every lazy client an eager one with extra steps.

Also: a failed hydration must return `EIO`, never a short read (zeros served as
content are silent corruption); and §6 conflict copies are always downloaded in
full, because their paths exist only locally and could never be hydrated later.
**Both halves of that last sentence were verified live by MC-60** (2026-10-14):
on a lazy client the conflict copy holding a remote 1 MiB came down complete —
on-disk equal to apparent size, no marker — while everything else on that mount
was a placeholder.

## Where it lives

- `internal/hydrate` — M5 lazy hydration: placeholder creation, the authoritative
  `hydrate.XattrName` xattr marker (per platform since M10), and whole-file
  hydrate-on-first-I/O with
  singleflight. Provider-agnostic.

## `-xattr` and the marker

`-xattr` on `mount` (config: `xattr = true`) serves extended attributes through the
mountpoint; **off by default, and the default is a safety property**. M5's
authoritative marker is a `user.*` xattr on the backing file, so passthrough
publishes it at the mountpoint: stripping it from a placeholder makes the uploader
push zeros over the remote file, attaching it to a resident file makes the next
read overwrite local content. Nothing below the mount needs it — the hydrator uses
the backing path — and no xattr is ever synced. Two guards, both required:
`DisableXAttrs` covers only GETXATTR/LISTXATTR, so `internal/vfs/xattr.go`
overrides all four node ops (SETXATTR/REMOVEXATTR would otherwise reach the
backing file). See DESIGN.md §2.1.
