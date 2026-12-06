---
paths:
  - "DESIGN.md"
---

# Milestones and the roadmap

*Level 1 brief; `AGENTS.md` has the map. Long form: DESIGN.md §9; each shipped milestone's status is also in its own brief.*

## Milestones

**v1, shipped.** M1 passthrough mount · M2 transport (HTTP/3→HTTP/2) + Drive auth +
push-on-close (incl. file-handle write capture for `OpWrite`) · M3 `changes.list`
pull loop + echo suppression + `internal/state` bbolt cursor/echo store · M4 full
bidirectional: per-path debounce + worker pool, retries/backoff, §6 conflict
copies, bounded drain on shutdown.

**v2, in progress.** M5 lazy hydration **shipped**: `drivel mount -lazy` (opt-in;
default is unchanged eager mode). See "Lazy hydration" below for the invariants.
M6 range writes **shipped**: always on, no flag. See "Range writes" below.
M7 path↔ID index persistence **shipped**: on by default (`-index`, `""` disables).
See "Path resolution" below. M7b initial enumeration & reconcile **shipped**: the
sweep runs automatically on a first run, a resumed sweep or a dead cursor, with
`-resync` to force it. M7c scoped enumeration **shipped**: a subfolder mount
descends its own subtree instead of listing the account, which is what makes the
sweep's cost proportional to what was mounted. See "Enumeration & reconcile" below.

## M25: logging (planned)

**M25** logging — levels + structured output, destinations + rotation, and what a
log line may name. Unscheduled, not started. **A durable record of what synced is
M14, not this**; a log is read once by a human, sync history is state a tool
queries. Four things are decided and in DESIGN.md §9/M25. **drivel has no
verbosity control of its own** — `-debug` is go-fuse's `MountOptions.Debug`, a
FUSE protocol trace from another program, and it must never come to mean two
things. **The per-mount `logf` methods are the interface**: ~124 call sites already
go through `e.logf`/`d.logf`/`n.logf`/`m.logf` rather than `log.Printf`, so levels,
a handler and a redaction filter land behind them without touching callers — and
per mount stays, because one stream carrying two accounts' filenames is M8's
cross-mount coupling arriving as an output format. **`log/slog` is not the
dependency `docs/dev/dependencies.md` declined** (that row rejects a *third-party*
logger, and the judgement stands); rewrite the row rather than overrule it.
And **redaction has a boundary it cannot enforce**: paths and filenames are logged
verbatim today, a §6 conflict copy's *name* contains the original path, and a
plugin's stderr is forwarded onto the mount's logger verbatim (`plugin.lineWriter`
→ `process.logf`) — so either say so where the filter is documented or prefix that
line and never filter it. Rotation is the one with no default at all: M16 rule 3
already sends the fstab daemon's stdio to `logfile=` or `/dev/null`, so the mount
that runs longest writes a file nothing rotates; reopen-on-`SIGHUP` first, because
it forecloses neither internal rotation nor a syslog/journald destination.

## Design notes

**Design notes, unscheduled.** DESIGN.md §10 (POSIX metadata over Drive) and §11
(virtual xattrs: emulate xattrs from a file in the backing store, so they work on
filesystems that have none and sync with the content). §11 is **build-tag gated and
absent from release builds if it is ever written** — a virtual store turns synced
content into filesystem metadata, so `user.drivel.*` and every privileged namespace
have to be refused at the boundary in both directions.

DESIGN.md §10 is a design note on carrying POSIX metadata (mode, ACLs, xattrs,
SELinux) over Drive — unscheduled. If you touch it, the rule is that permission
metadata from a remote source is *executable trust*: authenticate it, bind it to
the file, fail closed, and mask setuid/setgid by default.
