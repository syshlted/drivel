---
paths:
  - "**/*_test.go"
  - "internal/testenv/**"
  - "docs/dev/testing.md"
---

# Rules for every test

*Level 1 brief; `AGENTS.md` has the map. Long form: `docs/dev/testing.md`; the campaign itself is the `multiclient` brief.*

## Where it lives

- `internal/testenv` — test-only leaf: turns "this machine has no user xattrs / no
  `/dev/fuse`" from a silent `t.Skip` into a failure when `DRIVEL_REQUIRE_TESTENV`
  names the facility (`fuse`, `xattr`, `all`). Skipping is right on a laptop and
  wrong in CI, where the tests that skip are the M5 data-loss guards.

## Rules the test campaigns left behind

Five rules the last rounds left behind. **A commit budget is a disk-cost
regression gate, and the mistakes it catches are invisible otherwise**: the two
redundant `pathindex.Set` calls per re-push stored exactly the right value, so no
correctness test could ever have failed on them — see "Store durability & write
amplification". **A property test nobody has seen fail is a
property test nobody knows the strength of**: `ranges/property_test.go` and
`syncengine/coalescer_property_test.go` were each checked by mutating the code they
cover (round `Mark` outward, let a known event revive a poisoned accumulator, …) and
confirming the property that names the mistake is the one that fails. State the
properties against the *input*, never against an oracle built from the same helpers.
**Credential files are written through `gauth.writeSecret`**, never `os.WriteFile`:
a mode argument applies only when the call creates the file, so a `token.json` that
already exists keeps whatever permissions it arrived with. And **a helper that walks
a tree the code under test is mutating must skip `fs.ErrNotExist`, not fail on it**
— `peer.manifest`/`peer.conflicts` in `multiclient_test.go` did the latter and made
`TestFleetPropagatesABulkDelete` fail two runs in three, with the product innocent.
A sampler in a poll loop is waiting out exactly that race; every *other* error still
fails. And the last, from Group V: **a predicate that answers "has this ever
happened?" cannot be used to wait for it happening again.** `testLog.saw` searches a
peer's whole log, which accumulates across that peer's restarts — so every case that
restarts a peer and then waits for a line its previous life already printed gets a
wait that returns on the first poll and assertions that race the new process.
`mark`/`sawSince` is the fix; it was written twice before being noticed, once as a
test that failed for the wrong reason and once as a test that passed for one.

**A test that serves a mount in its own process waits for `Ready`, never for a
probe file through the mountpoint** (2026-10-21; `docs/dev/testing.md` §"Tests
that serve a mount in their own process" is the authority). The probe is visible
before go-fuse's poll hack has run, and a file opened in that gap is registered
with epoll by a raw syscall that sends FUSE `POLL` while holding a P — so a GC
starting then deadlocks the process past its own `-timeout`, unkillable. That was
the "unexplained" mount-setup hang: reproduced 5 of 5 at the earliest open, 0 of
1000 after `Ready`, and a zombie from it had sat on the machine for three days.
mmap through the mount (bbolt) and exec with a working directory inside it reach
the same deadlock with no window at all.
