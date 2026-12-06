---
paths:
  - "site/**"
  - "contrib/**"
  - "docs/dev/website.md"
  - ".github/workflows/pages.yml"
---

# The website

*Level 1 brief; `AGENTS.md` has the map. Long form: `docs/dev/website.md` is the contributor-facing version; when they disagree, it is right.*

## Website

**`docs/dev/website.md` is the contributor-facing version of this section** —
the published one, kept to the standard of the two collections. What follows is
the short form; when they disagree, that file is right.

`site/` is a Hugo site (theme: Hextra, pulled as a Hugo *module*, so `site/` has
a `go.mod` of its own that the root module never sees), published to
`syshlted.github.io/drivel/` by `.github/workflows/pages.yml`, which pins
`HUGO_VERSION` — build with that version or don't trust the result.

**It renders `docs/user/` by mounting it, never by copying it.** `hugo.toml`
mounts `../docs/user` as `assets/manual` and `content/docs/_content.gotmpl` turns
each file into a page, lifting the title out of the H1 those files open with
(they are written to be read on GitHub first) and **stripping that H1 from the
body**, because Hextra prints the title itself and the page otherwise carried it
twice. `layouts/_markup/render-link.html` rewrites their relative `*.md` links:
a sibling becomes its published URL, anything reaching outside `docs/user` goes
to the repository, because it has no published counterpart.

Three things about the layouts. **Do not invent `hx:`-prefixed classes** —
Hextra ships a *precompiled* Tailwind sheet holding only the utilities its own
templates use, so an invented one may simply not exist, silently. Drivel's own
CSS is `assets/css/custom.css` (a path Hextra looks for by name), all of it
prefixed `drivel-`. And **two partials are deliberate overrides of the theme's**,
each with its reason in a comment at the top: `favicons.html`, because the
theme's points at Hextra's own mark, and `banner.html`, because the theme's is
dismissible and this one is the data-loss warning.

Two `//go:build ignore` generators make every image the site serves, both run
with `go run` and neither wired into `make`; **`site/` holds no artwork master
of its own.** `contrib/gen-logo-assets.go` derives everything from the official
artwork — the crop, its braille rendition, the 16:9 scaled set, the two-colour
page backdrop, and the background-removed cut-out the site uses as its hero.
`contrib/gen-site-images.go` cuts the icons out of that cut-out. Its crop
rectangle and braille threshold were *recovered* from the 1.0 artefacts rather
than chosen, and `-verify` asserts that (it needs the 1.0 files, which are no
longer in the tree, so it now reports that it cannot run).

**Background removal is connectivity, never a brightness threshold**, and the
trap is specific: a pass to catch background pockets the border fill cannot
reach was written, measured and deleted because at any tolerance loose enough
to find them it also ate drool drips, puddles and an eye highlight. The
surviving pockets are the paper's colour and cost nothing visible. Don't
reintroduce it. The artwork version is named in `site/hugo.toml` and in
`gen-site-images.go` — both, after a redraw. See `docs/project/mascot.md`.

The backdrop is **mounted from `contrib/`, not copied into `site/`**, and its
URL reaches the stylesheet through `_partials/custom/head-end.html` — because
Hextra serves `custom.css` from two different depths, so no relative `url()` in
it is correct in both, and a root-relative one breaks under the `/drivel/` path
prefix. A template is the only thing that can ask Hugo where the asset landed.

**The work-in-progress warning has one source: `docs/user/status.md`.**
Everything else — the site-wide banner (`hugo.toml`'s `params.banner`), the
`README`s, the man page, `CHANGELOG.md` — is a short pointer at it, and stays
short. It is written as a markdown alert (`> [!CAUTION]`) wherever it appears in
the manual, because GitHub and Hextra both style that already, so one form works
in both places. When it stops being true, it comes out of all of them together.
