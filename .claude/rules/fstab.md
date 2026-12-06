---
paths:
  - "cmd/drivel/fstab*.go"
  - "docs/user/fstab.md"
---

# fstab & non-interactive mount (M16)

*Level 1 brief; `AGENTS.md` has the map. Long form: DESIGN.md §9, M16.*

## The mount helper

From M16 `drivel` is also the **mount(8) helper**, when reached through
`/sbin/mount.fuse.drivel` (argv[0] dispatch) or as `drivel mount-helper` — so a
mount can live in `/etc/fstab` and come up at boot. **Linux only.** `make install`
places the symlinks. See "fstab" below and `docs/user/fstab.md`.

## Status

**M16** fstab & non-interactive mount **shipped** (Linux only): `drivel` is a
`mount(8)` helper as well as a command. See "fstab" below. It was built as "M15"
before that number went to special files; if you meet a stray M15 in an old
branch or note meaning the mount helper, this is it.

## fstab & non-interactive mount (M16)

`drivel` is a `mount(8)` helper when reached as `/sbin/mount.fuse.drivel` (or
`drivel mount-helper`), so a mount can live in `/etc/fstab`. **Linux only.**
`docs/user/fstab.md` is the user-facing half. Four things carry the correctness.

1. **The fstab type is `fuse.drivel`, not `drivel`.** go-fuse mounts as `fuse.` +
   `MountOptions.Name`, so `/proc/self/mountinfo` says `fuse.drivel` whatever the
   line says — and systemd's fstab-generator compares the two. `mount.drivel` is
   installed as an alias only. `MountSpec.FsName` carries the fstab device field
   for the same class of reason (`findmnt`/`umount` match on it); empty still means
   `"drivel"`, so nothing pre-M16 changed.
2. **The helper exits once the filesystem is live, and not before.** `mount(8)`
   blocks until the helper returns, so serving in the foreground hangs the boot,
   and exiting early makes `mount` report success for a mount that may never
   appear. The parent re-execs `/proc/self/exe` with the original argv and a marker
   env var; the child mounts and reports `ok` or the error through an inherited
   pipe (fd 3). This is what `mount.Options.Ready` is for — **do not replace it
   with polling `/proc/self/mountinfo`**, which cannot tell "starting" from
   "wedged" and has to guess which entry is ours.
3. **The daemon's stdio goes to `logfile=` or `/dev/null`, never to the caller's.**
   An inherited descriptor stays open for the life of the mount, so a caller
   capturing output through a pipe (`out=$(mount -a 2>&1)`, Go's `CombinedOutput`)
   blocks until unmount — the exact opposite of daemonizing. Journal integration is
   what this gives up; `logfile=` is the replacement. Relatedly there is **no
   default `mount-timeout`**: systemd already bounds a mount unit's startup, and a
   second bound with a different default is a second answer to one question.
4. **The privilege option is `run-as=`, never `user=`.** `user` is fstab's "a
   non-root user may mount this", and util-linux passes `user=NAME` down to the
   helper to record who did — acting on it would act on an option nobody aimed at
   us. `user`/`users`/`owner`/`group` are accepted and ignored. In `runAsEnv`,
   **unsetting the inherited `XDG_*` variables is the load-bearing half**: root's
   `XDG_CONFIG_HOME` surviving the drop leaves the mount running as the user while
   reading the wrong account's token.

**Every mount-shaping flag has an option, and `TestEveryShapingFlagHasAnFstabOption`
is what keeps it that way** — it walks `mountShapingFlags` and fails on "unknown
option", asserting only that the name is *recognised* (the value it passes is
deliberately nonsense, so a type error still counts and the test needs no table of
plausible values to drift). It was added because four flags had already gone
missing: `drive-delete`, `drive-sweep-mode`, `upload-workers`, `hydrate-workers`.
`-pprof`/`-pprof-allow-remote` are the deliberate exception — a debug endpoint on
the *process* is not something an unattended boot mount should open — and they are
not shaping flags, so the test does not ask for them.

Below that it is a translation layer and must stay one: the option table ends in
the same `app.MountSpec` the flag and config paths build, so validation, opening
and the shutdown ordering keep one implementation. `config=` refuses the shaping
options exactly as `-config` does, and **derives that set from
`mountShapingFlags`** rather than restating it. `ro`/`remount`/`bind`/`move` are
*refused*, not ignored — a line claiming a read-only mount over a writable one is
`lazzy = true` in a new place — and an unknown option is an error unless `mount
-s` asked otherwise. The state DB defaults under `$XDG_STATE_HOME`, because an
fstab mount's working directory is `/`, where the flag path's `drivel-state.db`
would mean `/drivel-state.db`.

**systemd: verified 2026-09-29**, on WSL2's Debian (systemd as PID 1), together
with `mount`, `mount -a` (`-T`) and `umount`, which were already verified for real.
`systemd-fstab-generator` turns an `fuse.drivel` line into
`/run/systemd/generator/<esc>.mount`; `systemctl start` mounts it, `findmnt`
reports `fuse.drivel` (rule 1, from the other side), `systemctl stop` unmounts
cleanly — and **the daemon is in the unit's cgroup**, which is what this note
feared and could not check: `CGroup: /system.slice/mnt-<x>.mount └─ /sbin/
mount.fuse.drivel …`. Reached directly from a shell it lands in `/init.scope`
instead. **Mounting at boot ran on 2026-10-18** (same host, `wsl --shutdown`
then a cold start, a line *without* `noauto`, `_netdev,x-systemd.requires=` a
systemd-run sshd): the unit came up on its own, `Before=remote-fs.target`,
`After=` the sshd unit, and synced both ways. The sshd unit was `Type=simple`,
so it counted as started before it listened — the first enumeration met
`connection refused` and the sweep's retry recovered 30s later, while the mount
itself never waited, which is §2.1 holding at boot.

**The drain-on-stop question was answered on 2026-10-17, and the premise was
wrong**: systemd does *not* kill the cgroup on `stop`. A mount unit's stop is
`umount`, which returns in ~0.2s; the unit goes inactive and the journal says
`Unit process N (exe) remains running after unit stopped` — for the host *and*
the backend. So the drain runs **outside the unit's lifetime**, completes (40 MiB
over a throttled SFTP loopback, remote byte-identical), and nothing waits for
it. What *does* signal every leftover is system shutdown (systemd-shutdown's
kill-all, and WSL's idle stop does the same), which is where the backend dying on
SIGTERM mattered — fixed, see M9 rule 10; the A/B with a SIGTERM to both
processes mid-drain is "connection refused → relaunch → drain deadline" before
and a completed upload after. A shutdown that still cuts the drain short leaves
the unclean-shutdown mark, so the next start sweeps (M27 item 4). Anyone who
needs `stop` to *wait* should use a service unit (`drivel mount -config`,
`TimeoutStopSec`): measured, `stop` returned after the 20s drain with nothing
left running; `docs/user/fstab.md` carries the unit. The same run found Serve's
unmount goroutine re-unmounting an already-unmounted filesystem at exit and
printing the failure to stdout; it now exits with the mount and logs per mount.
