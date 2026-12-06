---
paths:
  - "scripts/multiclient/**"
  - "internal/app/multiclient_test.go"
  - "internal/app/failure_test.go"
  - "internal/app/faultstore_test.go"
  - "docs/dev/multiclient-test-plan.md"
---

# M0 and the multi-client campaign

*Level 1 brief; `AGENTS.md` has the map. Long form: DESIGN.md §9, M0; every row's result is in `docs/dev/multiclient-test-plan.md` §5.*

**M0 — Test & CI** is a cross-cutting, always-open track (DESIGN.md §9), not a
numbered milestone. Every package has tests, green under `-race`. CI enforces that
on every push, together with `golangci-lint` and `govulncheck`; every gate is a
`make` target that the git hooks and the workflow both call, so "passed locally"
and "passed in CI" cannot drift apart. M8 closed the `cmd/drivel` and end-to-end
items; the property tests, `gauth` and `fsevent` closed after it, which empties the
numbered list. The live testing work is now Tier B of the multi-client campaign
(`docs/dev/multiclient-test-plan.md`), whose Tier A covers Groups I–IV plus **Group
V, failure and degradation** (`internal/app/failure_test.go` over the per-peer fault
injection in `faultstore_test.go`): MC-41, MC-43, MC-44b and MC-46 run in-process,
MC-45's premise turned out not to hold, **MC-47 ran for real on 2026-10-10 over two
processes and a local sshd** (see M8 rule 2), **MC-40 ran on 2026-10-13 over that
same rig** and produced three product fixes — a plugin child that outlived its
host (M9 rule 10), an SFTP temp name two writers shared (SFTP rule 7), and an
upload byte count taken before the transfer — plus the finding that **a crash was
not an outage**: M27 repaired an abandoned push and not a lost one, which is what
M27 part 4 then closed (2026-10-16; re-run live the same day on both backends —
see M27 item 4).
**MC-44 ran the same day and completed**: its
transport half found that a transient UDP block downgraded the transport
permanently and fixed it, and its throughput half then measured the two protocols
against live Drive (both in "Transport" below). Six of the group's findings are products of
running it and not of the plan: an **abandoned push and a failed download were
both repaired only by a sweep**, which `-sweep-interval 0` disables — the push
half is M27, and so since 2026-10-17 is the download half (part 5, no sweep); the
shutdown gap in M8 rule 1 above; **an eager SFTP mount without
`-materialize` never receives anything** (SFTP rule 2); the orphaned plugin
child (M9 rule 10); **one `cp` of a large file costing two full uploads**,
because `OpCreate` and `OpWrite` can only coalesce for a write that finishes
inside the debounce window — which is also the answer to the duplicate upload
MC-11 recorded and the plan had sent to Tier A to be chased, and is **fixed
2026-10-18** by emitting a new file's one event at close (`vfs` `fileHandle.created`,
`TestANewFileIsOneEventAtClose`); a new file held open is now invisible until
closed, which is push-on-close applied to creates too — **and to the sweep**: the
walk's "new locally" row would otherwise find the open, unannounced file and push
it part-written (the live SFTP run did exactly that at a 2s poll), so the mount
publishes its open new files as `fsevent.Writing` and the walk skips them; and the permanent
HTTP/3 downgrade in "Transport" below.

**Groups II, III, IV and V are finished and Group VI is partly done** (ran
2026-10-13/15; §5 of the test plan is the authority and every row carries its own
result). What is left: **MC-52 and MC-53, both declined for wall clock with the
arithmetic stated** — 100 000 files is ~39 hours of pushing at the 0.71 uploads/s
MC-50 measured, and a 24-hour soak cannot be compressed without destroying what it
measures — **MC-10's 5 GiB half and MC-10b**, declined together (~19 min of
uploading plus ~19 min per puller, 20 GiB of local disk, for an assertion the
1 GiB run already answers). **Everything else in Group VI is now run**: MC-51's
three shapes at N = 1, 2, 3 and 5 finished 2026-10-16, holding the traffic law
exactly at a gigabyte — 1 upload + (N−1) downloads of the whole file, 1.00
transfers per client, up to **5120 MiB for a 4 KiB edit**, with no 403 and no
abandoned push anywhere — and turning up the delete-resurrection bug recorded
under `-drive-delete` above. **MC-60's three were finished the same day** by
`scripts/multiclient/mc60-mixed.sh` and found nothing wrong: 151 feed deletes
went through a `-max-deletes` of 100 with zero refusals (the cap bounds
reconcile inference, not the feed), a file rename lands on a lazy peer as a
placeholder at the new path, and the MC-26b directory shape reproduces there too
and is repaired by a forced sweep. What they *did* change is the cost model —
see "Lazy hydration" below.

**Groups II and III (2026-10-14/15) found the two worst defects this exercise has
produced, and both were latent in shipped code**: a folder-scoped sweep that
truncated to two `Enumerate` calls and then ran its delete pass on the prefix
(see "Enumeration & reconcile" rule 6), and M27's back-pressure report flapping
235 times in one burst (see "The sync path's two silences"). The lesson that
outlives both: **MC-01 is the only live cold sweep this plan records, and it ran
two days before M7c existed** — so a feature whose only live evidence predates it
has no live evidence, and any Group I–III result recorded before 2026-09-07 should
be read with that date in mind. The third finding is MC-27's: **renaming a
directory of more than ~100 files doubled that subtree on every other client and
did not heal**, because a folder move was left to the sweep and the sweep's repair
then exceeded `-max-deletes` and refused the whole pass — the only case on record
where two correct guards compose into a stuck state. **Fixed 2026-10-16** by the
seam change in "Directory moves" below, and confirmed against real Drive on
2026-10-17. **Three findings from those groups outrank the rest and are below in
their own sections**: §6's conflict copy protects *unsynced local work* and not content
(MC-31, MC-60), inbound sync stalls while a client drains an outbound backlog
(MC-36, MC-50), and §12's ~36 KB per commit is now confirmed in the field. One
thing about the remaining order is worth keeping: Group VI's constraint
is wall clock and storage quota, **not** API rate — MC-11 recorded zero 403s at
1.09 uploads/s, a single writer cannot burst past ~1 request/s, and storage is
per Google *account*, so a fresh Cloud project buys per-project request
attribution for MC-50/MC-51 and nothing else.
