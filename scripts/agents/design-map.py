#!/usr/bin/env python3
"""Print a map of DESIGN.md: every section and every §9 milestone entry, with its line range.

    design-map.py [WORD...]

DESIGN.md is the long-form record and is far too large to read whole. This is
level 2 of the knowledge map in AGENTS.md: find the entry, then read just its
lines (`sed -n 'START,ENDp' DESIGN.md`, or a Read with an offset). It is a
script rather than a committed index because the line numbers move with every
edit, and an index that is out of date sends a reader to the wrong paragraph.

With WORDs, only entries whose heading contains every one of them
(case-insensitively; a milestone id as a whole word) are printed —
`design-map.py M24`, `design-map.py echo`.
An entry's range runs to the next entry at its level or above, so a section's
range includes its subsections.
"""
import re
import sys
from pathlib import Path

HEADING = re.compile(r"^(#{1,4}) (.*)")
# A §9 entry: "12. **M10 — Platform parity …**", at column 0 only — the indented
# numbered lists inside an entry are its rules, not entries.
ENTRY = re.compile(r"^\d+\. \*\*(M\d+[a-z]?) — (.*?)(?:\*\*|$)")
# The shared half of a group of entries, written as a bold lead between them.
PREAMBLE = re.compile(r"^\*\*(M\d+–M\d+) (.*?)\*\*")


def entries(lines):
    found = []
    in_fence = False
    for i, line in enumerate(lines, 1):
        if line.startswith("```"):
            in_fence = not in_fence
        if in_fence:
            continue
        if m := HEADING.match(line):
            found.append([i, len(m.group(1)), line])
        elif m := ENTRY.match(line):
            found.append([i, 3, f"   {m.group(1)} — {m.group(2).rstrip('.')}"])
        elif m := PREAMBLE.match(line):
            found.append([i, 3, f"   {m.group(1)} {m.group(2).rstrip('.')}"])
    for k, (start, level, _) in enumerate(found):
        end = next((s - 1 for s, lv, _ in found[k + 1:] if lv <= level), len(lines))
        found[k].append(end)
    return found


def main():
    path = Path("DESIGN.md")
    lines = path.read_text().splitlines()
    sizes = [len(line.encode()) + 1 for line in lines]
    # A milestone id matches as a whole word, so M2 is not also M20–M27; any
    # other word matches anywhere in the heading.
    words = [
        re.compile(rf"\b{re.escape(w)}\b" if re.fullmatch(r"M\d+[a-z]?", w, re.I) else re.escape(w), re.I)
        for w in sys.argv[1:]
    ]
    for start, _, title, end in entries(lines):
        if not all(w.search(title) for w in words):
            continue
        kb = sum(sizes[start - 1 : end]) / 1024
        print(f"{start:5d}-{end:<5d} {kb:6.1f} KB  {title}")


if __name__ == "__main__":
    main()
