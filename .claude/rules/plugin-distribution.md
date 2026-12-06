---
paths:
  - "cmd/drivel/bundle*.go"
  - "plugin/bundled*.go"
  - "plugin/loader*.go"
  - "internal/app/seam_test.go"
  - "internal/app/plugin_e2e_test.go"
---

# Bundled backends (M23) and the plugin registry (M24)

*Level 1 brief; `AGENTS.md` has the map. Long form: DESIGN.md §2.10 and §9, M23 and M24.*

## M23: bundled backends and re-exec launch

**M23** bundled backends & re-exec launch **shipped 2026-10-02** (except the
external-plugin authentication below, which M24 inherits): the host binary carries
its backends' *code* and launches one by re-executing itself as `drivel
plugin-serve <kind>`. **It is a supply-chain milestone rather than an isolation
one**: it retires the discovery surface (`DRIVEL_PLUGIN_PATH`, the five-directory
search path, shadowed kinds, and `safeToRun`'s check-then-exec race, which cannot be
closed while a plugin is named by a path) **for the kinds the host carries, which is
every backend that ships, and for no others** — the search path and the mode checks
still exist and still run for a kind the binary does not have, so don't write "M23
removed the search path". It changes nothing about what a plugin may do once
running — that lever is Landlock/seccomp and is a different piece of work. It
supersedes M9's "pinned digest per kind" note **for a bundled backend only**; an
external plugin is still a file reached by a path, so pinning stays live there and
merges with M24's signing question.

**What landed.** `cmd/drivel/bundle_on.go`'s `bundledBackends` (kind →
`provider.Factory`, `gdrive` + `sftp`), emptied by `bundle_off.go` under the
`nobundle` tag — that tag *is* the build option, `TAGS=nobundle` through the
Makefile. `drivel plugin-serve <kind>` is the child entry point, dispatched in
`main` beside `mount-helper`. In `plugin`, one `launchSpec` describes both paths and
`open` is the only thing that consumes it, so the exec is the single place they
differ; `Loader.Bundled` carries the precedence. **Precedence is bundled-wins per
kind and the losing file is named in the log** — a bundled kind is never looked for
on the path and never mode-checked, since refusing a file nobody will launch would
register a Factory that fails. `make build-nobundle` is a `check` gate and a CI step;
`internal/app/seam_test.go` is the import-graph test the milestone owed. Measured
**33.8 MB bundled against 76.4 MB as three files** — and **a bigger binary costs
less memory, not more**: host and child map one inode, so combined PSS is 33.8 MB
against 45.9 MB for host-plus-plugin as separate files, with 18.2 MB shared-clean
against none. DESIGN.md §9/M23 has the table and the two things not to misread off
it (residency is not execution; private-dirty, 5.3/8.4 MB, is what scales per
mount). What did *not* ship: the switch
that would disable the external path wholesale — precedence shipped, the opt-in
waits on authentication, because "allow external at all" and "allow *unsigned*
external" must not be met one at a time.

**Re-exec replaced an earlier memfd+zip design on 2026-10-01, and the record of
that design is kept in DESIGN.md as a working fallback** (`memfd_create` + all four
seals + `ExtraFiles` + `/proc/self/fd/3`; `archive/zip` reads a prefixed archive
natively). Re-exec won on five axes and four are not about size: **30.7 MB for one
link unit against 48.8 MB for host-plus-zip and 72.6 MB for three files** (measured,
because the runtime, gRPC, protobuf and `plugin`/`provider` link once instead of
three times); **one implementation on every platform** where the zip needed three,
which dissolves FreeBSD's unverified `shm_open(SHM_ANON)`+`fexecve` and macOS's
weaker extract-and-unlink path; no `vm.memfd_noexec` sysctl trap; **the build graph
no longer inverts** and a wrong-arch payload is impossible rather than needing to be
refused by name; and the embed-versus-zip question dissolves because there is no
payload. The pattern is M16's — argv0 dispatch, a hidden subcommand, a re-exec of
`/proc/self/exe` — applied a second time, not a new one.

Four things are decided. **gRPC is retained and behavioural equivalence is the
requirement**: a bundled backend reaches the host through the same socket,
handshake and generated protocol, so the launch mechanism is the only difference
between the two paths. go-plugin's `net/rpc` protocol would work unmodified and is
rejected — no streaming, while `Put`/`Get` are streams and a 50 GB copy arrives as
one `OpCreate` plus one `OpWrite` — and `net/rpc` is frozen. **The bundled binary is
the default build**, so a fresh checkout is usable the moment it compiles; the
separate `cmd/drivel-provider-*` targets stay, because they are how an out-of-tree
backend is built and because `plugin/testdata/drivel-provider-fake` is a real
on-disk executable, so the suite keeps exercising both launch paths rather than
letting the external one rot — which is also why the bundled path has its own tests
(`plugin/bundled_test.go` for the host half, `cmd/drivel/bundle_on_test.go` reading
go-plugin's handshake out of the built binary for the child half). **§2.9's
cross-compile proof survives** — it is a claim about the tree, not a link set, and
both providers plus `plugin` build clean for `windows/amd64` where only go-fuse
fails — but the *inference* that nothing above the seam imports a provider stopped
being readable off the host binary, which is what `internal/app/seam_test.go` now
asserts directly. **`govulncheck` reporting shifts** from `drivel-provider-gdrive`
to `drivel` for a Drive SDK advisory; same risk, accepted.

Two consequences are easy to get wrong. **M9 rule 4 was reworded, not violated** —
there is no filename to be the kind, so the kind is the argument the *host* passed,
which is still not anything the plugin says about itself; one `plugin-serve <kind>`
subcommand rather than one per kind. And **the hidden subcommand stays out of
`usage()`, `help` and the completions**, now by a test (`cmd/drivel/bundle_test.go`)
rather than by habit, the way `completionApp` already refuses a flag with no hint
entry; direct invocation is inert anyway because `MagicCookieKey` is
`DRIVEL_PLUGIN`.

**An external plugin proves what produced it with a pinned Ed25519 signature —
not OpenPGP, not a CA** (decided 2026-10-01; M24 inherits it). The signature covers
a `(kind, version, sha256)` manifest whose digest is the number `SecureConfig`
already checks, so it adds provenance to an existing integrity check. What decides
the format is that verification happens **offline at mount startup**, which removes
OCSP, CRL fetching and shelling out to `gpg(1)` before any comparison: OpenPGP fails
on the *verifying* side (`x/crypto/openpgp` deprecated and frozen since 2021, the
maintained route a third-party fork) and a CA costs an operated PKI for delegation
nobody needs yet, with **certificate expiry as an active hazard** — a lapsed cert
breaks every mount using that plugin at a moment nobody chose. `crypto/ed25519` is
stdlib; pin a **list** so rotation needs no CA. Precedent is the Go toolchain
pinning `sum.golang.org`'s key.

**Whose key is the harder half: two paths, never one.** Signing someone else's
binary with drivel's key is the trap (we either build it, needing reproducible
builds, or we attest to provenance we never verified). So **drivel signs only what
drivel builds**, and a third-party plugin is checked against *its author's* key,
pinned by the user at install. **That TOFU happens at install and never at mount** —
the SFTP host-key rule again (M18: a boot mount has nobody to answer a prompt, so it
refuses). A signature proves provenance only: not that code is good, and **not that
it outranks what is bundled**. **Overrides are three switches** — allow external at
all; allow *unsigned* external; name a custom location — because folding the third
into the second means someone who wanted a custom directory silently accepted
unsigned code, and a boot mount must reach neither of the last two by default.

**Unsettled, in order.** Whether a *newer* authenticated external plugin should
outrank the bundled one automatically: the recommendation is **no** — it
reintroduces the invisible precedence this milestone removes, cannot read a version
without launching the thing it is deciding about, turns an install into a mount
outage (a bundled backend is protocol-matched by construction and an external one is
not, so a newer plugin speaking the next `ProtocolVersion` is refused at handshake),
and makes a signed artifact with a high version number a permanent override. The
goal behind it is right, and the alternative is that an external plugin wins because
a **record** says so (kind, version, digest, key, written at install), making "a
newer one exists" something `drivel plugin list` reports rather than something that
happens silently. Then **replace vs precede** (it decides whether out-of-tree
backends, the reason `provider` is public, remain possible, and whether M24 has an
install target at all). Then whether `Loader`'s `refused`/`shadowed` machinery
survives as the external path or is deleted with the search path it serves.

## M24: plugin registry (planned)

**M24** plugin registry — a named, versioned, verifiable way to install a
`drivel-provider-*` executable, modelled on `registry.terraform.io`. Unscheduled,
not started. **Protocol and client first, service possibly never**: Terraform's
registry protocol is implementable by a static file tree over plain HTTPS, which is
what makes private and air-gapped ones work, so `drivel plugin install acme/s3` is
testable against `testdata` long before anyone operates a server — and operating one
is a supply-chain target with an abuse policy attached, not a coding task. It serves
metadata and URLs, never bytes. **The catalogue and the install protocol are two
systems and only one is on the install path** — Terraform's `/browse/providers` and
`search.opentofu.org` are search UIs over a database and a scraper (OpenTofu's is a
Cloudflare Worker over Postgres), and `terraform init` never touches them; the
install protocol beside them is two unauthenticated GETs returning cacheable JSON,
which OpenTofu serves by pre-generating every possible response into
an R2 bucket with **no API server at all**. Build that half — the catalogue is
optional and is where the operating cost lives. **Four divergences from Terraform's
version are decided**: no `.well-known` indirection, a base URL from config as
Terraform's own *network mirror* protocol does, because drivel's config names a bare
`kind` and never a hostname; every path ends in `.json`, so `python3 -m http.server`
over `testdata` is a conforming registry; **the digest is of the executable**, not of
an archive, because that is the number `SecureConfig` checks before exec and two
different numbers make the pinning decoration; and `protocol` is one number used as a
*filter* — selection takes the newest version whose protocol this host speaks, or
`install` succeeds and the handshake fails at boot. Four more things decide the rest
and are in DESIGN.md §9/M24.
**M9 made the filename the kind**, so a namespaced registry name (`acme/s3`) and a
bare local kind (`s3`) need an explicit mapping plus a collision *refused at install
time naming both* — never a resolution rule, because first-on-the-path-wins is
tolerable today only because nobody can install two by accident. **There is no
version solver** — one provider per mount, no dependencies between plugins, so an
exact version or the newest, and record what you got. **Checksum pinning stops being
optional** (go-plugin's `SecureConfig`) — M23's "moot" note covers bundled backends
only, and an installed plugin is the external case it explicitly does not cover — and
the trust anchor must *not* be the registry itself — that is the one part of Terraform's design
not to copy, and it is circular for everyone but HashiCorp, whose key is pinned in
the binary. What works over there is `.terraform.lock.hcl`; drivel's version is an
**install manifest beside the binary** recording name, version, source registry and
the executable's `sha256` — trust-on-first-use with a durable record, no cryptography
beyond a hash, shippable before any signature scheme exists, and the same record a
collision refusal needs in order to name the incumbent — and since M23 decided the
signature scheme, the manifest records the author's **key** too, which is what turns
"the same bytes as last time" into "the same author as last time". The registry
carries the signature and **never** the key: the key is pinned at install, because a
registry that served both would be the circular trust anchor this entry already
rejects. And **it is a consumer of M23's
external-plugin flag**: an installed plugin lives in the very search path M23
proposes to retire, so if bundled-only ever wins, M24 has no install target and is
withdrawn rather than reconciled. **M23 also shrinks it**: a bundled default build
answers "installing a backend needs a Go toolchain" for every backend drivel ships,
so what is left for the registry is third-party backends — which moves the
authentication question to the front, since M23's external path and M24's install
path need one answer between them. **The
licence question is answered and was dissolved rather than resolved**: under MPL-2.0
a plugin may carry any licence whether it imports `provider` or speaks only protobuf,
because the copyleft reaches drivel's own files and no further. The registry records a
declared licence per plugin as metadata, not as a gate.
