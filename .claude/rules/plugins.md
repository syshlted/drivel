---
paths:
  - "plugin/**"
  - "provider/**"
  - "proto/**"
  - "buf.gen.yaml"
  - "cmd/drivel-provider-*/**"
  - "docs/dev/new-provider.md"
---

# Plugin architecture (M9)

*Level 1 brief; `AGENTS.md` has the map. Long form: DESIGN.md §2.10.*

## Where it lives

- `provider` — **public**: the backend seam. `Store` + the eight optional
  capability interfaces, `Registry` (kind → `Factory`, an explicit value rather
  than an `init()`-filled package map, M8), `Config` (a provider's own settings as
  the TOML the user wrote), and M9's capability negotiation (`Capability`,
  `Declarer`, `Capabilities`, `As*`). Public since M9 because an out-of-tree plugin
  has to import it.

- `plugin` — **public**: M9's out-of-process loading. `Loader` (discovery, the
  safety checks, one `provider.Factory` per kind found), the host-side proxy and
  process supervisor, and `Serve` — the three lines a backend's `main` calls.
  `plugin/internal/pb` is the generated protocol; `proto/` holds the `.proto`.
  `plugin/testdata/drivel-provider-fake` is the config-driven backend the tests
  build; it is under `testdata` so `./...` never matches it.

## Status

M9 plugin architecture **shipped**: every backend runs in its own process,
launched over hashicorp/go-plugin (gRPC on a unix socket), one process per mount.
As M9 shipped it `drivel` linked no backend; **M23 has since bundled the shipped
ones into the host**, which changes how the child is started and nothing below it.
See "Plugin architecture" below for the invariants.

## Plugin architecture (M9, M23)

Every backend runs in its own process, talking to the host over gRPC on a unix
socket (hashicorp/go-plugin). **One plugin process per mount** — two mounts are two
sets of credentials, which is the same per-mount rule that keeps their state DBs,
engines and worker pools apart.

**Two launch paths, differing in one step.** A backend the tree ships is *bundled*
(M23): its code is in `drivel`, which re-executes itself as `drivel plugin-serve
<kind>`. Anything else is an installed `drivel-provider-<kind>` found on the search
path, which is how M9 shipped. `newRegistry` is `bundledBackends` plus a directory
scan for the rest, and precedence is **bundled-wins per kind, with the ignored file
named in the log**. Everything after the exec is identical, and that is a
requirement rather than an observation — a behaviour reachable on one path and not
the other is a difference nothing tests, which is why both are tested separately
(`plugin/bundled_test.go`, `cmd/drivel/bundle_on_test.go`, and the fake plugin for
the installed path).

Ten things carry the correctness.

1. **Capability detection is negotiated, not asserted, and this is the load-bearing
   change.** The host-side proxy is *one type serving every backend*, so it
   implements all eight optional interfaces whatever is behind it — a type assertion
   would answer "yes" eight times for every plugin, and the mount would poll a change
   feed that does not exist and splice extents into a store that cannot patch. Ask
   through `provider.AsChangeSource`/`AsEnumerator`/`AsRangeGetter`/`AsRangePutter`/
   `AsContentHasher`; never `store.(provider.X)`. The invariant is **a declaration
   narrows and can never widen** — `provider.Capabilities` intersects the method set
   with the declaration, so a store cannot talk its way into a method it does not
   have. In-process backends implement what they can honour and do *not* implement
   `Declarer`; only the proxy and test doubles need it.
2. **The capability set is fixed at the first Open and held across restarts.** The
   engine wires itself to the answer once — whether this mount has a pull loop at
   all is decided at mount time — so a set that changed underneath it would leave a
   downloader polling a feed that is gone. A restart reporting something different
   is logged loudly and ignored.
3. **"Unknown kind" has to say where to install one.** `provider.Registry.Hint`
   is set by `Loader.Register` so a config naming an uninstalled backend gets
   "no drivel-provider-gdrive in …" appended to the registry's own message. The
   registry must not learn what a plugin is — it holds factories and nothing else
   — so the layer that knows contributes the sentence.
4. **The kind is the host's word for a backend and nothing the plugin says.** For
   an installed plugin that is its filename; for a bundled one it is the map key
   and the argument the host passes itself (M23 reworded this rule rather than
   violating it). A plugin that named itself could contradict its filename, and two
   files could then claim one kind with a resolution order that is either a
   directory listing or last-install-wins. Two files claiming one kind *by filename*
   resolve first-on-the-path-wins and the loser is named in the log.
5. **Five error classifications are rebuilt on the far side, and each one lost is
   silent.** The plugin classifies (only it can see its backend's error types) and
   sends the classification as a gRPC status detail. `ErrExist` lost ⇒ a first
   push over an unknown remote fails instead of keeping a conflict copy.
   `ErrChanged` lost ⇒ a refused upload reads as a plain failure and is not
   retried as a conflict (the engine wraps it retryable itself, but only if it
   still *is* one). `ErrNotExist` lost ⇒ renames
   stop syncing. `ErrCursorExpired` lost ⇒ inbound sync stops forever, which is the
   bug the sentinel exists for. `IsRetryable` lost ⇒ the first 429 is permanent. The
   concrete error *type* is deliberately not preserved.
6. **A dead backend is a retryable error, not a dead mount.** The next call
   relaunches behind an exponential backoff and the engine's M4 retry loop is what
   waits, so a crash costs a deferred push. A process that lived ≥ 60s has its
   failure counter reset, so a backend that dies hourly does not inherit a crash
   loop's delay. Do not add a supervisor; the retry already is one.
7. **`PutRange` reads backwards through a Content service, and both narrowings are
   deliberate.** `provider.RangePutter` takes an `io.ReaderAt` *because* an
   implementation may seek in whatever order its protocol prefers, so the file
   cannot be streamed into the call — that would change the contract for a backend
   loaded as a plugin while leaving it intact for the same backend constructed
   directly, which is how its own tests run it. The channel is opened **once per
   connection** (go-plugin's `AcceptAndServe` returns only when the whole broker
   shuts down, so a per-call listener accumulates one per range write for the life
   of the mount), and a **handle is registered immediately before the call and
   dropped immediately after**, so the plugin can ask for bytes of the file the host
   chose and never for a path.
8. **The environment is built, not inherited, and this is not a sandbox.**
   `plugin/env.go` holds the allowlist: `PATH`, `HOME`, `TMPDIR`, locale, TLS roots,
   proxy settings, plus `SSH_AUTH_SOCK` — the one entry that *is* a credential, kept
   because the SFTP backend documents the agent as an auth method and has a setting
   for declining it, so scrubbing it would leave that setting silently doing nothing
   (M8 rule 6 again). Everything else is dropped: ambient-credential conventions,
   all `XDG_*` (M16's privilege-drop lesson), all `DRIVEL_*` so a plugin cannot load
   plugins. A plugin still runs as the same user with that user's whole filesystem —
   say so plainly in any doc that describes it. What *is* enforced is narrower: a
   group- or world-writable binary, or a non-sticky world-writable directory, is
   refused, because a binary anybody can replace between install and launch is a
   stranger's code holding the user's credentials.

9. **The host computes content digests itself, and identifies the algorithm by
   observation rather than by declaration.** Proxying `ContentHasher` naively
   streams a whole file across the socket for thirty-two bytes back — and it is
   the call that runs *most*, because M6 gate 3 precedes most content pushes and
   `gdrive` declines `RangePutter`, so gate 2 always falls through to it. A changed
   1 GB file crossed the socket twice: once to be hashed, once in `Put`. On the
   first hash of a mount, `matchLocalHash` asks the backend to digest two fixed
   vectors and adopts a local implementation only if one reproduces **both**
   exactly (`plugin/hash.go`). Three things are load-bearing. **No match is an
   ordinary outcome** — a digest this build cannot compute, or the same one in
   another encoding, keeps streaming, and that fallback is what makes the whole
   thing safe. **Identification cannot be lied about**, which is why it is a probe
   and not a declared name: the answer is checked against the backend's own
   output, the same reasoning as rule 1's negotiated capabilities. And
   **mis-identification fails benign** — a wrong algorithm yields digests that
   never equal what `Stat` reports, so gate 3 declines and the file is pushed; the
   failure mode is a gate that stops helping, never a push that is wrongly
   skipped. Two vectors, not one, because a single input that two functions agree
   on would be adopted for every file after it. `HashContent` takes an `io.Reader`
   and nothing else, so a digest is structurally a function of the bytes alone —
   that is what makes a two-vector probe sufficient. An in-process backend never
   reaches the proxy and is unaffected.

10. **A backend must not outlive its host, and go-plugin has no mechanism for
    that** — the mirror of rule 6, found live by MC-40 (2026-10-13). go-plugin ends
    a plugin by having the *host* call `Client.Kill`, which `process.Close` does;
    a host killed by a signal runs no code, and nothing on the plugin side
    notices, because the child inherits the host's own stdin rather than a pipe to
    it and a gRPC server goes on listening after its last client disconnects. So
    `kill -9` on a mount left `plugin-serve` running indefinitely, holding that
    account's credentials and its connection to the provider, one more per
    crash-restart cycle. `plugin/liveness.go` is a pipe the host holds open for
    its own lifetime and the child reads: a clean EOF means every writer is gone,
    which the kernel guarantees for any way a host can die. Three things about it.
    **Only a clean EOF counts** — any other read error means the descriptor is
    unusable, which is not evidence about the host and must not take a working
    backend down. **A plugin with no pipe is left alone**, which is what makes
    `watchHost` safe to call unconditionally from `Serve` and keeps an
    older out-of-tree plugin working. And **it is cleanup, not a boundary**: a
    plugin is code drivel launched and trusted (rule 8), and one that wanted to
    survive could simply not read the pipe. `Pdeathsig` was rejected — Linux and
    FreeBSD only, and in Go it fires when the forking *thread* exits, so the
    runtime retiring that thread kills a healthy backend. **The child's command
    line is `/proc/self/exe plugin-serve <kind>` and its `comm` is `exe`**, so
    `pgrep -af plugin-serve` finds it and `pkill -x drivel` does not.

    **The mirror image is a backend that dies *before* its host, and SIGTERM did
    exactly that** (found reading the M16 stop path, 2026-10-17). `systemctl stop`
    signals the unit's whole cgroup, the backend included; the host shrugs SIGTERM
    off (it only cancels the context the unmount already ended), but go-plugin
    traps SIGINT and nothing else, so the backend died while the host was still
    draining through it. `watchHost` therefore also ignores SIGTERM — **only once
    the pipe is confirmed**, because the pipe is what still ends it; a plugin run
    by hand keeps the default. A drained `signal.Notify` rather than
    `signal.Ignore`, since `SIG_IGN` is inherited across exec.
    `TestAWatchedBackendSurvivesSIGTERM` fails with it removed.

**Versioning is one number.** `plugin.ProtocolVersion` is in the handshake and a
mismatch refuses the launch naming both. Adding a protobuf field does **not** bump
it — protobuf is already compatible both ways and that is the mechanism for anything
additive, and a capability name the host does not recognise is dropped with a log
line rather than refused. Removing a field or changing its meaning does bump it. A
compatible *range* is what to avoid: an almost-compatible plugin answers most calls
right and loses a sentinel or an mtime in the middle, which surfaces as data not
syncing.

**The protocol is generated and committed.** `make proto` regenerates
`plugin/internal/pb` from `proto/`; `make proto-check` is in `make check` and fails
on drift — the same arrangement the completions use, for the same reason (a distro
package has no protobuf toolchain). The toolchain is pure Go: `buf` is the compiler
as well as the driver, so **there is no protoc anywhere** and adding one would be a
step backwards.

**`gdconf` exists for one reason.** The `-drive-*` flags are the host's, so the host
must build a Drive settings table and generate completions for the two enumerated
values — and completions rule 3 says those words must be the program's own
constants. `internal/provider/gdrive/gdconf` is the leaf that carries the vocabulary
without the SDK; `gdrive` re-exports `Config`/`SweepMode`/`DeleteMode` as aliases, so
nothing below the seam changed. A new backend with enumerated flags needs the same
split, and a backend with no host-side flags needs nothing.

**Do not merge this protocol with M14's control socket.** The trust directions are
opposite — a plugin is code drivel launches and trusts, a control client is a user
drivel serves — and one transport serving both is how a plugin ends up able to stop
the daemon.

**Still compiled in: mount backends.** The `mount.Backend` seam would take the same
treatment, nothing is asking for it, and a FUSE connection is not a thing to hand
across a process boundary casually. **Not implemented: checksum pinning** —
go-plugin offers `SecureConfig`; the mode and directory checks are what ships, and a
pinned digest per kind in the config file is the obvious next step **for an
installed plugin**. M23 made it moot for a bundled one: a digest of code you are
already executing is a digest of yourself.
