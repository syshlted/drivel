---
paths:
  - "internal/completion/**"
  - "cmd/drivel/completions*.go"
---

# Shell completions

*Level 1 brief; `AGENTS.md` has the map.*

## Shell completions

**The binary prints its own** — `drivel completion bash|zsh`, to stdout. Nothing
is committed under `completions/` and there is no `make completions`. Four things
carry it.

1. **The flags are the source.** `mountFlagSet`/`loginFlagSet` exist so the
   program and the renderer walk one `flag.FlagSet`; that is why flag definition
   is a function rather than a block inside `runMount`. Nothing in
   `completions.go` lists a flag by name.
2. **It stopped being build-tagged, and that was a reversal to make on purpose.**
   The tag kept `internal/completion` out of release binaries and was justified as
   layering rather than size. It was overturned because a **portable single
   binary** has no `make install` behind it to have placed a file in
   `/usr/share`, so the only completion that can exist for it is the one the
   binary prints. The old rationale for committing the files — "a distro package
   has no Go toolchain" — is *better* served, not violated: a package build that
   can run the binary it just built needs no toolchain either. `completions_off.go`
   and the `runExtraCommand` seam are gone with it; `completion` is an ordinary
   subcommand in `main`'s switch.
3. **`completionHints` is the only hand-written part, and it fails both ways.** A
   flag with no entry fails `completionApp`; an entry naming a flag that no longer
   exists fails it too. The kind is cross-checked against `IsBoolFlag`, and enum
   values are the program's own constants (`gdconf.DeleteTrash`, …) so a renamed
   mode cannot leave the completions offering a word the binary refuses. The
   summary is deliberately *not* the flag's usage string — usage is a paragraph,
   a menu line is a line.
4. **What `make completions-check` guarded is now a test**
   (`cmd/drivel/completions_test.go`), and the move is not cosmetic: that target
   compared two committed files against the flags, so it could only ever catch
   "someone forgot to regenerate" — a check on an artefact that no longer exists.
   The four real mistakes live in `completionApp`, which the test runs.
   `App.Validate` is the fourth of them: it refuses one flag name meaning two
   different things across subcommands, because bash completes a value from the
   previous word alone and cannot tell which subcommand it is in.

5. **The zsh renderer is driven, not just parsed.** `TestZshCompletes` runs a
   real zsh through `zsh/zpty` — a completion function only runs inside a
   completion widget, a widget only runs under ZLE, and ZLE needs a tty, so zsh
   cannot be handed `COMP_WORDS` the way bash can. Both install forms are
   exercised because the last line behaves differently in each, and the harness
   asserts `$_comps[prog]` first: with nothing registered every completion below
   falls back to filenames and the case "passes" for the wrong reason. No sleeps
   are needed — ZLE handles keys in order, so the TAB has been processed by the
   time the dump widget runs. Nothing is typed before the child's first prompt
   (as zsh's own `Test/comptest` does), and a timeout prints what the child
   printed: the one failure seen, in a pre-push run on 2026-12-06, said only
   "never answered" and did not recur in ~760 runs under load.
   `TestZshEvalFormIsSilent` covers the same bug
   without a terminal, so it still guards where zpty is unavailable. Both were
   confirmed to fail against the unguarded tail.

`make install` generates at install time by running the binary it just built,
which means **cross-compiling and then installing needs an emulator or a second
native build**. That is the trade, and it is the same one every other Go CLI makes.

The `eval "$(drivel completion bash)"` form is documented but is deliberately not
the only advice: it runs drivel at every shell start, and for zsh it works only
*after* `compinit`, which is what defines `compdef`. Writing the file is what the
man page and `install.md` lead with.

**The zsh script's last line has to do two different things and cannot know which
at render time**, so it branches on `$funcstack[1]`: autoloaded from `$fpath` the
whole file *is* the body of `_drivel`, so it must end by calling the function it
just defined; `eval`'d or sourced, nothing has registered it and calling it runs
`_arguments` outside a completion widget — `can only be called from completion
function`, which is what an unguarded call shipped for two weeks. The else arm
ends in `false` and **not `return 1`**: a `return` inside an `eval` in `.zshrc`
returns from the *sourced file*, silently abandoning the rest of someone's shell
configuration. Neither half of this is visible to `zsh -n`, which is why the zsh
renderer is now tested by completing with it (see rule 5).

The renderers are tested by **running** the output — bash sources the rendered
script and answers a real completion; zsh parses it. An assertion that
cannot fail is worse than none: the opaque-value case only discriminates when the
half-typed value starts with a dash, since with an empty one the flag branch
declines too and the test passes either way.

## Where it lives

- `internal/completion` — leaf, pure: renders bash/zsh completion scripts from a
  description of a program. Imported **only** by `cmd/drivel/completions.go`,
  which is behind the `completions` build tag, so no release binary contains it.
  See "Shell completions" below.
