# Drivel — agent guide

> **Level 0 of four**, loaded into every session (`CLAUDE.md` imports it): only what is true for
> every component. The rest loads when you touch a component, or is read when needed.

## What this is

A Go FUSE filesystem that mounts a local directory as an **interceptor**: every
operation is proxied to an underlying directory (the source of truth / local
cache) and asynchronously, bidirectionally synced with a remote provider. Two
providers ship: **Google Drive**, via the Drive API v3 `changes.list` cursor feed
— **not** the Workspace Events API and **not** webhooks — and **SFTP** (M18), over
an ordinary SSH account, which has no change feed at all and is therefore polled
by the M7b sweep.

Read [DESIGN.md](DESIGN.md) before making architectural changes. The
echo/loop-suppression model (§4) is the load-bearing correctness concern for
bidirectional sync — don't regress it.

> The `-gpu` in the repo/dir name is historical. Deduplication itself is now on the
> roadmap as **M11**, a provider over a content-addressed local directory — not a
> layer inside the mount, and not started. **GPU-accelerated hashing stays out of
> scope**: it optimises a component that does not exist yet. Don't add either unless
> asked.

## How the project's knowledge is laid out

| Level | Where | Loads | Holds |
|---|---|---|---|
| 0 | `AGENTS.md` | every session | what this is, rules true everywhere, hazards, conventions, this map |
| 1 | `.claude/rules/<brief>.md` | when a file matching its `paths:` is read or edited (other tools: read it by hand) | one component's invariants, traps, measurements and status |
| 2 | `scripts/agents/design-map.py [WORD]` | on demand | every `DESIGN.md` section and §9 entry, with its current line range |
| 3 | `DESIGN.md`, `docs/dev/` | on demand | the long-form record: each decision, what lost, what was measured |

**Read ranges, never whole files**: `DESIGN.md` (400 KB; take the range level 2 prints),
`CHANGELOG.md`, and `docs/dev/multiclient-test-plan.md` (grep §5 for the MC number).

**Citations.** `§N` is `DESIGN.md`; "M8 rule 6" or "M27 item 4" is a numbered list in the brief the
table gives for that milestone. A quoted section name ("Path resolution", or `CLAUDE.md "Conflict
policy"` in older code and commits) is a heading in some brief: `grep -rl '^## Path resolution'
.claude/rules`. The briefs were split from one file on 2026-10-26, so "above" or "below" may now
point into another brief.

| Brief | Covers |
|---|---|
| `push-engine` | the push path: debounce, path-hashed workers, `-upload-workers`, `-push-delay`, back-pressure, shutdown |
| `range-writes` | M6: the three gates before a content push; `ranges` |
| `lazy-hydration` | M5: placeholders, the authoritative xattr marker, `-xattr` |
| `conflicts` | §6: what a conflict copy protects; the conflict policy; `internal/trash` |
| `enumeration` | M7b, M7c: the sweep, the reconcile rows, delete inference, `-max-deletes` |
| `deletions` | §4.5's tombstone; feed removals that keep unsynced work |
| `directory-moves` | `MovedFrom` and `state.RenameSubtree` |
| `sync-repair` | M27 items 2–5: abandoned and lost pushes, refetch, the unclean-shutdown mark |
| `state-stores` | §12: both bbolt stores, commit budgets, replacing an unreadable DB |
| `gdrive` | the Drive provider: M7 path resolution, `internal/pathindex`, `-drive-delete` |
| `sftp` | M18: the path-addressed provider with no change feed |
| `transport` | HTTP/3 with HTTP/2 fallback |
| `plugins` | M9: the `provider` seam, capability negotiation, the plugin process and protocol |
| `plugin-distribution` | M23 bundled backends and re-exec launch; M24 plugin registry (planned) |
| `app-composition` | M8: `internal/app`, `internal/config`, `internal/claim`, the cross-mount guards |
| `control-api` | M14: the control socket, status, pause, stop |
| `vfs` | the go-fuse backend, mount modes, M15 special files |
| `platforms` | M10: FreeBSD, macOS, Windows; the xattr marker per platform; case folding |
| `cli` | `cmd/drivel`: subcommands, flag categories, `-pprof`, `-list`, `-config` |
| `credentials` | `internal/gauth`; M26 credentials in a secret service (deferred) |
| `fstab` | M16: the `mount(8)` helper |
| `completions` | `drivel completion bash\|zsh` |
| `testing` | every test: mutation checks, waiting for `Ready`, `DRIVEL_REQUIRE_TESTENV` |
| `multiclient` | M0 and the multi-client campaign, group by group |
| `docs` | the documentation collections and their four rules |
| `website` | the Hugo site in `site/` |
| `roadmap` | what shipped, M25 logging, the unscheduled design notes |
| `roadmap-backends` | M11–M13 and M17–M22: planned backends whose shapes are decided |

**Status.** Shipped: v1 (M1–M4), M5–M9 with M7b and M7c, M14, M15 items 1–3, M16, M18, M23, M27.
Open: M10 (macOS unrun). Unscheduled: M11–M13, M15 items 4–5, M17, M19, M21, M24–M26; M20 declined,
M22 recommended against. Each brief carries its milestone's status.

## Rules that hold in every component (the brief named has each in full)

- **§4 echo suppression is the load-bearing correctness concern.** A path whose baseline is lost or
  wrong loops, duplicates or resurrects (`deletions`, `directory-moves`).
- **Refuse, never reinterpret** (M8 rule 6, `app-composition`): an unknown config key, an explicit `0`
  where `0` means something else, an unreadable enum value is refused at every boundary.
- **An optimisation is a gate in front of a path that is never wrong**, and when it cannot decide it
  falls through: M6's gates to the whole-file `Put`, a declined `MovedFrom` to what the feed did
  before it, the plugin hash probe to streaming (`range-writes`, `directory-moves`, `plugins`).
- **Never push a placeholder**: it replaces the remote file with nothing. A failed hydration is `EIO`,
  never a short read (`lazy-hydration`).
- **A deletion is inferred only from a baseline.** `-max-deletes` abandons a pass rather than trimming
  it, and a partial listing may materialise but never conclude (`enumeration`).
- **A bbolt commit costs ~36 KB of disk however small.** Compare in a `View` before an `Update`; the
  per-operation commit budgets are a ratchet (§12, `state-stores`).
- **Logging is per mount**: `e.logf`/`d.logf`/`n.logf`/`m.logf`, never `log.Printf` (M8 rule 8).
- **A fact lives in one place.** A user-visible change lands in `docs/user/`, the man page **and**
  `CHANGELOG.md`; copy saying what drivel *is* stays backend-neutral (`docs`).

## Hazards, and what this project keeps finding

- **In-place mode: never touch the backing store by the mountpoint path**, only through
  `backing.Path` (`/proc/self/fd/N`), or I/O recurses into the FUSE handler and deadlocks (`vfs`, §2.7).
- **A test that serves a mount in its own process waits for `Ready`.** A file opened through it
  earlier can deadlock the process past its own `-timeout`, unkillably (`testing`).
- **A test that has never failed has not been tested**: mutate the code it covers and watch it fail.
- **A green unit suite is not evidence that a backend works.** SFTP rules 12–13, the scoped-sweep
  truncation and MC-27 were found only by live runs (`multiclient`).
- **Defects live where correct pieces meet**: two right guards composed into MC-27's stuck state. In
  anything that deletes, check *when* it runs as well as what it is given.

## Build / test / run

```sh
make help                                      # every gate as a target, plus examples
make check                                     # everything CI runs, in CI's order
make build                                     # ONE binary: drivel with its backends inside
make build TAGS=nobundle                       # ...or the host alone, backends off the search path
make build-plugins                             # ...the backends as installable drivel-provider-*
make proto                                     # regenerate plugin/internal/pb after editing proto/
drivel completion bash                         # print the bash completion script
make hooks                                     # install the git hooks (once per clone)
make run ARGS='-debug'                         # build, then mount ./mnt over ./data

go build ./...
go vet ./...
go test -race ./...                            # what `make test` runs
DRIVEL_REQUIRE_TESTENV=all go test -race ./... # ...and nothing silently skipped

# One build is the whole program since M23 — the backends are in it, and it starts
# one by re-executing itself. bin/ is still first on the plugin search path, so a
# `drivel-provider-*` built there is found for any kind the binary does not carry
# (a bundled kind wins over a file of its own name, and logs that it did).
go build -o ./bin/drivel ./cmd/drivel
./bin/drivel mount -mount ./mnt -data ./data   # separate backing dir; -debug for FUSE tracing
./bin/drivel mount -mount ./dir                # in-place: ./dir is its own backing (Linux)

sudo make install                              # + /sbin/mount.fuse.drivel (plugins only for TAGS=nobundle)
```

`./mnt` and `./data` are gitignored scratch dirs; create them (the binary
mkdirs them too). Operate on `./mnt`; changes land in `./data` and log as sync
events. Ctrl-C unmounts.

## Environment notes

- Mounting needs the `fusermount3` helper from the **`fuse3`** package (Debian);
  `libfuse3-dev` alone is only headers. Install: `sudo apt-get install -y fuse3`.
- This runs in a **privileged Docker container** with passwordless `sudo` and
  `/dev/fuse` present, so unprivileged FUSE mounts work once `fuse3` is installed.
- If a run leaves a stale mount: `fusermount3 -u ./mnt`.
- HTTP/3/QUIC wants a larger UDP receive buffer or quic-go logs a warning; raise it
  with `sudo sysctl -w net.core.rmem_max=7500000` (and `wmem_max`) when testing sync.

## Conventions

- `context.Context` threaded for cancellation/shutdown; the mount unmounts on
  SIGINT/SIGTERM, which makes `server.Wait()` return.
- Change events use root-relative paths (no leading slash); `NewPath` is set only
  for `OpRename`.
- Keep the FS layer provider-agnostic — depend on `provider`, never on a concrete
  Drive type. Nothing above the seam may import `internal/provider/gdrive` or
  `internal/provider/sftp` — **`internal/app/seam_test.go` is what says so** since
  M23, over `go list -deps`, because the host now links both and the property
  stopped being readable off the binary. `cmd/drivel` is the composition root and
  the one exception, in `bundledBackends` and nowhere else.
- Ask a store what it can do with `provider.As*`, never with a type assertion. See
  "Plugin architecture" rule 1 for what the assertion answers wrongly.
- FS operations must not block on the network; sync happens off the FUSE path via
  the buffered event channel.
- Secrets (`credentials.json`, `token.json`, `*.local.json`) are gitignored —
  never commit them.
- **MPL-2.0, copyright SystemHalted and Jeremy Melanson** (AGPLv3 until 2026-09-21;
  `docs/project/licensing.md` records why it changed and what the alternatives cost).
  `LICENSE` is Mozilla's verbatim text — never edit it, never append to it, and never
  add a second license file at the root (both break the `licensecheck` detector
  pkg.go.dev uses; see `docs/project/publishing.md`). **The copyleft is per file**, so
  a closed-source backend against the `provider` seam is permanently fine and anything
  that would oblige a *caller* to open its source is outside what this licence asks —
  that boundary is the reason for the choice, not a side effect of it. **Every `.go`
  file carries the Exhibit A header**; without it a file copied out of this tree says
  nothing about what it is, which is exactly where file-level copyleft leaks. The
  copyright notice lives in four places that must stay in sync: README §License,
  `docs/user/drivel.1`, the `cmd/drivel` package doc comment, and the `usage()` text
  `drivel help` prints. What the licence cannot require, `README` §License *asks* —
  publish your backends, report your platforms; keep that a request and never let it
  drift into sounding like a term.

## Recording what is learned

1. **A settled design question goes in `DESIGN.md`** (a §9 entry, or a decision record like §12),
   with what was rejected and measured; **the rule it leaves goes in every brief it governs.**
2. **New component or moved files**: fix the `paths:` lists, then run
   `python3 scripts/agents/brief-coverage.py` (uncovered files, dead globs, briefs over 16 KB, this
   file over 200 lines; `--load FILE` prints what reading FILE loads). Split a brief, don't grow it.
3. **This file changes only when something becomes true everywhere.** Machine-specific facts (rigs,
   VMs, tokens) go in auto-memory; facts about the code go in the repo, never only in memory.
4. When a brief and `DESIGN.md` disagree, the code and the test that pins it decide; fix the stale
   one in the same commit.
