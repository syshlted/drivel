---
paths:
  - "docs/**"
  - "README.md"
  - "CHANGELOG.md"
  - "MANIFESTO.md"
  - "CONTRIBUTING.md"
  - "SECURITY.md"
---

# Documentation

*Level 1 brief; `AGENTS.md` has the map.*

## Documentation

Two published collections, split by audience, plus repo housekeeping:

- `docs/user/` — quickstart, install, google-cloud-setup, sftp, configuration,
  lazy-mode, data-safety, troubleshooting, platforms, fstab, and `drivel.1`.
  Written for someone who wants to *use* drivel; it never cites DESIGN.md.
  Per-provider facts live on that provider's page: `sftp.md` owns the poll-interval
  warning and the no-trash warning, and `configuration.md` links to it rather than
  restating either.
- `docs/dev/` — architecture (structure), workflows (sequence/decision diagrams),
  schema (the two bbolt DBs), dependencies (why each one), conventions (the
  load-bearing rules), building, testing, releasing, new-provider, glossary, and the
  multiclient test plan. These *do* cite `DESIGN.md §N`, for reasoning.
- `docs/project/` — publishing to pkg.go.dev, marketing copy, the mascot's lore
  and drawing brief, and `licensing.md` (why MPL-2.0; the decision record).
- Root: `README.md` is a slim landing page, `CHANGELOG.md` is the **externally
  facing** change record (abbreviated, in user terms — not a milestone log),
  `CONTRIBUTING.md`, `SECURITY.md`, and `MANIFESTO.md` — the nine commitments
  that decide arguments, written for someone deciding whether to trust Drivel
  with their files. It is **public-facing and normative**: it is quoted back at
  us, so a change to it is a change of position, not an edit. Its claims are
  bound by the same rule as the rest of the copy — no promise about traffic or
  telemetry, and nothing answering for a backend (see `docs/project/marketing.md`).

**`DESIGN.md`, `AGENTS.md` and these briefs are internal working documents** and
are deliberately not part of either collection. Don't link them from `docs/user/`, and don't slim
DESIGN.md to match a docs page — it is the long-form record, and the docs cite it.

Four rules. A user-visible behaviour change lands in `docs/user/`, the man page
**and** `CHANGELOG.md`. A fact lives in exactly one place and everything else
links to it — platform support is `docs/user/platforms.md`, flags are
`docs/user/configuration.md`, the invariants are `docs/dev/conventions.md`. And
mermaid diagrams are validated by parsing them, not by eye.

The fourth is newer and the easiest to lose: **copy that says what drivel *is*
stays backend-neutral.** Drive was the backend that shipped first, not the product
— the reference docs already had this right (`drivel.1` called it "the first and
currently only provider" until SFTP shipped, the flags are namespaced `-drive-*`) while the README and
marketing copy had collapsed the program into a Drive client. Naming the shipping
backend is honest; implying it is the only conceivable one is not, and neither is
implying the others exist yet. Anything true of one provider only — its
credentials mechanism, what it does with the data it receives — is **disclosed on
that provider's page** and nowhere else, because drivel cannot answer for
software it did not write; `docs/user/google-cloud-setup.md` §"What Google sees"
is the pattern. And drivel makes **no product-level claim about traffic or
telemetry at all** — see `docs/project/marketing.md` for why the narrower
versions fail too.
