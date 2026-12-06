---
paths:
  - "cmd/drivel/main*.go"
  - "cmd/drivel/mount*.go"
  - "cmd/drivel/list*.go"
  - "cmd/drivel/pprof*.go"
  - "cmd/drivel/version*.go"
  - "docs/user/configuration.md"
  - "docs/user/drivel.1"
  - "docs/user/quickstart.md"
---

# The `drivel` command line

*Level 1 brief; `AGENTS.md` has the map. Long form: DESIGN.md §2.8 for `-config`; the flags themselves are `docs/user/configuration.md`.*

## Where it lives

- `cmd/drivel` — entrypoint; flag parsing, the flag→spec mapping, signal context.
  Since M23 it **bundles** every shipped backend (`bundle_on.go`'s
  `bundledBackends`; `bundle_off.go` empties it behind the `nobundle` tag) and
  launches one by re-executing itself as `drivel plugin-serve <kind>`, so
  `newRegistry` is that map plus a scan of the plugin search path for anything
  else. It is the **only** package above the seam allowed to name a provider, and
  `internal/app/seam_test.go` asserts that. `cmd/drivel-provider-gdrive` and
  `cmd/drivel-provider-sftp` still build those two as installable plugins — not in
  the default build, kept because an out-of-tree backend is built that way and
  because the installed launch path would otherwise rot.
  `fstab.go` is the M16 mount(8) helper — argv0 dispatch, the `-o` option table
  and the spec mapping (portable, so its tests run everywhere); `fstab_linux.go`
  holds the privilege drop and the daemonize handshake.

## CLI

`drivel` has two main subcommands (`mount` is the default, so `drivel -mount …
-data …` still works): `drivel login` (interactive OAuth wizard → credentials.json +
token.json) and `drivel mount`. Since M14 four more talk to a running mount over
its control socket — `status`, `pause`, `resume`, `stop` — and do nothing without
`mount -control`. **Both entry points build their registry through
`newRegistry()` in `cmd/drivel/mount.go`** — the flag/config path and the M16 mount
helper — because a backend registered in one but not the other is a config file
that works from the shell and fails at boot. Two more are **hidden and stay
hidden**: `mount-helper` (M16) and `plugin-serve <kind>` (M23, the host as one of
its own backends), both absent from `usage()`, `help` and the completions
deliberately, and the second one with a test asserting it. `drivel login` is Drive-specific by
nature; an SFTP account needs no login step and is written by hand. From M8 both are account-aware: `drivel login
-account NAME` scopes credentials to `$XDG_CONFIG_HOME/drivel/NAME` and appends
`[account.NAME]` to the config file, and `drivel mount` with no flags reads
`$XDG_CONFIG_HOME/drivel/config.toml` and serves every `[[mount]]` in it.
`mount` is **non-interactive**: it requires a token from `login` and never
prompts on stdin. The login loopback server uses
rclone's port **53682**; forward it into the container for auto-capture, else use
the paste fallback. When adding stdin prompts, share ONE bufio reader — multiple
readers on os.Stdin race and swallow buffered lines.

`-pprof ADDR` on `mount` serves `net/http/pprof` for the process (not per mount),
off unless given. It is a debug endpoint that hands out the heap — synced paths
and, in some buffer, contents — so it **binds loopback only**: anything else is
refused at startup and needs `-pprof-allow-remote` (a bare `-pprof 6060` means
`127.0.0.1:6060`), `/debug/pprof/cmdline` is deliberately not registered because
argv names the credentials file, the token, the backing tree and the account, and
a port it cannot bind is a *startup error*: the reason to run it is to be measuring, and
a soak that produced nothing silently is worse than one that refused to start. Its
`WriteTimeout` is deliberately 0, for the same reason `ChunkTransferTimeout` is
unset — a write deadline never resets on progress, so any value becomes the
longest profile the build can ever take.

**A `mount` flag belongs to exactly one of four categories, and the category *is*
the rule about combining it with `-config`.** `mountShapingFlags` describe what to
mount and are refused beside a config file (a precedence rule nobody would
remember). `mountSelectorFlags` (`-name`, `-account`) *choose* among the mounts a
file already describes, so they compose with `-config` and **require** it.
`mountListingFlags` (`-list`, `-full`) read the file and mount nothing.
`mountProcessFlags` (`-debug`, `-pprof`, `-pprof-allow-remote`, `-control`,
`-control-socket`) describe how this *process* reports. `TestFlagCategoriesAreDisjoint` walks `mountFlagSet` and fails
on a flag in two categories or in none, because a flag with no category silently
inherits whatever the fall-through does.

**`-list` prints the config file's mounts and exits; `-full` widens the row.**
Three things are load-bearing. It goes through `config.List`, which is the **one**
resolution — `SpecsFor` and `Specs` are both that function with the config-level
half dropped — because a listing that resolved separately would become a second,
drifting account of what a config file means, and it is read precisely to find out
what the mount will do. It is **not** a validator: `app.Validate`'s cross-mount
guards are deliberately not run, since a listing is what someone reaches for when
a config file is misbehaving and one that refused to print until the file was
correct would be useless at the only moment it is wanted. And the cells that read
`-` are M8 rule 6 as a *display* — a log-only mount still carries `SweepInterval`
and `MaxDeletes`, which never apply, and printing `24h0m0s` for a mount that never
sweeps shows a setting as applied when it is not. `-full` without `-list`, and a
process flag beside `-list`, are both refused for the same reason.

M8 adds `-config FILE` to `mount` and `-account NAME` / `-config FILE` to `login`.
`-config` cannot be combined with any flag describing *what* to mount — that would
need a precedence rule nobody would remember — but `-debug` and `-pprof` compose.
Flags without `-config` synthesize a one-entry config, so there is one code path
below them.
