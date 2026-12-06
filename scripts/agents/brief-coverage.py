#!/usr/bin/env python3
"""Check the component briefs in .claude/rules/ against the tree they describe.

    brief-coverage.py [--load FILE...]

A brief loads into an agent's context when a file matching one of its `paths:`
globs is read or edited (AGENTS.md, "How the project's knowledge is laid out").
So a tracked file no brief covers is one whose rules never load, a glob that
matches nothing is a brief that never loads, and a brief with no `paths:` at all
loads into *every* session, which is level 0's job and not a brief's. All three
are reported, together with a brief over SIZE_CAP and an AGENTS.md over
LINE_CAP; the exit status is 1 when any is found.

--load prints, for each FILE, the briefs that reading it loads and what they
cost together — the number to look at before widening a glob.

Run from the repository root after adding a component, moving files, or editing
a `paths:` list. Glob semantics follow Claude Code's: `**` crosses directories,
`*` does not, and `{a,b}` expands.
"""
import re
import subprocess
import sys
from pathlib import Path

SIZE_CAP = 16 * 1024
LINE_CAP = 200

# Files level 0 covers: the build, CI, packaging, licence and the knowledge map
# itself. Everything else belongs to some component.
LEVEL0 = re.compile(
    r"^(AGENTS\.md|CLAUDE\.md|DESIGN\.md|LICENSE|go\.(mod|sum)|Makefile|lefthook\.yml"
    r"|\.lefthook-rc\.sh|\.golangci\.yml|\.gitignore|\.github/|packaging/|scripts/agents/"
    r"|scripts/(dist|release-notes)\.sh|\.claude/)"
)


def expand_braces(pattern):
    m = re.search(r"\{([^{}]*)\}", pattern)
    if not m:
        return [pattern]
    head, tail = pattern[: m.start()], pattern[m.end():]
    return [p for alt in m.group(1).split(",") for p in expand_braces(head + alt + tail)]


def glob_regex(pattern):
    out, i = [], 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("^" + "".join(out) + "$")


def briefs(repo):
    found = {}
    for f in sorted((repo / ".claude" / "rules").rglob("*.md")):
        text = f.read_text()
        m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
        globs = re.findall(r'^\s*-\s*"([^"]+)"\s*$', m.group(1), re.M) if m else []
        name = str(f.relative_to(repo / ".claude" / "rules"))[: -len(".md")]
        found[name] = (globs, len(text.encode()))
    return found


def compile_globs(rules):
    return {
        name: [(g, [glob_regex(p) for p in expand_braces(g)]) for g in globs]
        for name, (globs, _) in rules.items()
    }


def loads(compiled, path):
    return sorted({n for n, gs in compiled.items() for _, rxs in gs if any(rx.match(path) for rx in rxs)})


def report_load(repo, rules, compiled, files):
    for f in files:
        path = str(Path(f).resolve().relative_to(repo.resolve())) if Path(f).is_absolute() else f
        names = loads(compiled, path)
        total = sum(rules[n][1] for n in names)
        print(f"{path}: {total / 1024:.1f} KB  " + " ".join(f"{n}({rules[n][1] / 1024:.1f})" for n in names))


def main():
    repo = Path(".")
    rules = briefs(repo)
    compiled = compile_globs(rules)
    args = sys.argv[1:]
    if args and args[0] == "--load":
        report_load(repo, rules, compiled, args[1:])
        return

    tracked = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
        check=True, capture_output=True, text=True,
    ).stdout.split()
    used, uncovered = set(), []
    for path in tracked:
        hits = [(n, g) for n, gs in compiled.items() for g, rxs in gs if any(rx.match(path) for rx in rxs)]
        used.update(hits)
        if not hits and not LEVEL0.match(path):
            uncovered.append(path)
    dead = [(n, g) for n, gs in compiled.items() for g, _ in gs if (n, g) not in used]
    pathless = [n for n, (globs, _) in rules.items() if not globs]
    big = [(n, size) for n, (_, size) in rules.items() if size > SIZE_CAP]
    agents = Path("AGENTS.md")
    lines = len(agents.read_text().splitlines()) if agents.exists() else 0

    for n in pathless:
        print(f"no paths (loads in every session): {n}")
    for path in uncovered:
        print(f"uncovered: {path}")
    for n, g in dead:
        print(f"matches nothing: {n}: {g}")
    for n, size in big:
        print(f"over {SIZE_CAP // 1024} KB: {n} ({size / 1024:.1f} KB) — split the component")
    if lines > LINE_CAP:
        print(f"AGENTS.md is {lines} lines, over {LINE_CAP} — move what is not true everywhere into a brief")
    total = sum(size for _, size in rules.values())
    print(
        f"{len(rules)} briefs ({total / 1024:.0f} KB), {len(tracked)} files, {len(uncovered)} uncovered, "
        f"{len(dead)} dead globs; AGENTS.md {lines} lines"
    )
    sys.exit(1 if uncovered or dead or pathless or big or lines > LINE_CAP else 0)


if __name__ == "__main__":
    main()
