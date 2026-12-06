---
paths:
  - "DESIGN.md"
  - "docs/dev/new-provider.md"
---

# Planned backends (M11–M13, M17–M22)

*Level 1 brief; `AGENTS.md` has the map. Long form: DESIGN.md §9: the M17–M21 group preamble, then each entry.*

**v2, backends on the roadmap** (DESIGN.md §9 has the reasoning; these three are
unscheduled, none is started, and each one's shape is *decided* — the entries say
so, so don't re-litigate them). **M11** deduplicating local backend: a
`provider.Store` over a content-addressed local directory, **private to one
machine**, which with `-lazy` is a deduplicating filesystem. It is the first
non-Drive provider, so it also shapes M9. **M12** encrypting backend: a
**decorator over another provider** (`crypt` over `gdrive` = client-side E2E for
Drive), which needs the group's one piece of new framework — `provider.Params`
letting a provider open its inner store through the registry. **M13** block-level
filesystem over a distributed database, **as another async provider behind the
existing engine**, not a cluster filesystem: the cluster version would abandon
§2.1's "FS ops never block on the network" rule and is a different program.

Three things decide those designs and are not settled: M11's garbage collection
(refcounts vs mark-and-sweep, and reclaiming space from packs), M12's filename
encryption (deterministic or path lookup stops working, which would make the M7
index authoritative and break its invariant 2), and M13's engine — where the
recommendation is emphatically **not Cassandra for metadata** (no multi-partition
transactions, LWW by cell timestamp, tombstone pressure under a delete/overwrite
workload) but FoundationDB or TiKV, with Redis/Memcached as cache and never as the
lock of record.

**v2, filesystem backends on the roadmap** (DESIGN.md §9, M17–M21 — written as
*one* design with five faces, so read the group preamble before any single entry;
all unscheduled, none started). **M17** `localfs`, a provider over a plain
directory: no protocol code, and **today it is the honest answer for NFS and SMB**
— mount the share with the kernel and point `localfs` at it. **M18** SFTP —
**shipped 2026-09-10**, see "SFTP" below. **M19** SMB/CIFS. **M20** NFS,
**declined with a stated expiry**. **M21** WebDAV, widest reach for the least code.

Seven things are true of the whole group and are why it is one design. **A
deletion is permanent on all of them and drivel does not emulate a trash**
(decided 2026-09-11, and it covers M11 too): inside the mount root the sweep would
enumerate the graveyard and pull every deleted file back, and outside it is a
second store to garbage-collect, bolted under the one operation with no fallback
above it. `-max-deletes` is therefore the *only* delete guard on these backends —
a fact to disclose on each one's user page, not a gap for a later session to paper
over because the docs read alarmingly. M18 shipping
already discharged the group's central precondition — **a feedless provider now
gets a `Downloader`** (sweep-only), where before `app.Mount` built one solely for a
`ChangeSource` and a store that could only enumerate was silently upload-only.
M19–M21 inherit that; none needs to rediscover it. They are
path-addressed, so **a provider here that grows an M7-style path index has
misunderstood something** — `internal/pathindex` stays Drive-private. None has a
change feed except SMB, so **the M7b sweep *is* the inbound path**: `-sweep-interval`
stops being a safety net and becomes the poll interval (its 24h default is wrong for
every one of them), and the §4 echo store becomes the only memory of what was
synced — which is also M7b's delete baseline, so pruning it harder is a data-loss
bug, not a tuning choice. **The M6 gates come out the reverse of Drive's**: a write
at an offset is native, so `RangePutter` is real and M6's range-write path finally
runs against something that is not a fake, while no server computes a content digest
by default, so gate 3 declines and content pushes are whole-file. `Move` is a real
server-side rename. Case-insensitivity is **the MC-30 same-name-sibling problem by a
third route** (unconditional on SMB, server-dependent elsewhere) — detect and report,
don't mitigate. And the justification test the whole group is built on: what drivel
adds over simply mounting the share is §2.1's "an FS op never blocks on the network",
plus M5 lazy hydration and M4 conflict copies — **a proposed backend that cannot
point at that triple is declined**, which is exactly why M20 is.

One shared precondition, and it is a correctness item rather than a feature: **a
provider configured with a *local* path is inside `app.Validate`'s blind spot.** M8
rule 2 guards overlap between *mounts*; a `localfs` directory (or an M11 store, or a
kernel-mounted share used as either) is a local path belonging to a **provider**, and
nothing checks it. Pointed at a backing tree it syncs a tree into itself; pointed at a
mountpoint it breaks §2.7's cardinal rule from below. Needs `provider.Params` to let a
provider *declare* the local paths it will touch, before validation and before open.

Per-backend, the things that are decided and easy to get wrong. SFTP is now
shipped, so read the "SFTP" section below instead of this line — the one thing it
corrects is gate 3, which turned out to be unreachable through `pkg/sftp` at all
rather than capability-detected per connection. SMB: it has the group's only real `ChangeSource` (CHANGE_NOTIFY, whose
overflow *is* `provider.ErrCursorExpired`), which makes it the only chance to test that
contract against a second feed — but **settle the pure-Go client's maintenance and
whether it exposes notify at all before writing code**, since cgo against libsmbclient
would forfeit §2.9's cross-compile proof. WebDAV: `Depth: infinity` PROPFIND is off by
default on the commonest server, so enumeration **must** be the M7c descent; the ETag is
the echo identity and is *not* a hash (same opaque-version path Drive's Google-native
files already use); Basic auth over plain `http://` is refused at open, and an empty
PROPFIND on the root is an error, never an empty sweep (M7b row 4).

**M22 Google Photos is recommended *against* as a `provider.Store`**, and the reason
is the API rather than the effort: three of the six required methods have no
implementation — the Library API cannot delete from a library, cannot replace an
item's content, and has no stable path to move — so a local `rm` would silently not
propagate and the sweep would put the file back. Scopes for reading a user's existing
library were removed in March 2025 (an app now sees only what it uploaded, plus
Picker selections, and `drivel login`'s loopback/paste flow has no browser surface to
host a Picker — the `drive.file` blocker again). **Verify that scope situation before
scheduling anything here**; the whole entry turns on it. What *is* buildable is a
one-way backup target, which is not a `Store` and should not pretend to be one —
inventing a read-only or append-only store concept to fit a backend that cannot
delete would weaken a contract five other providers rely on.
