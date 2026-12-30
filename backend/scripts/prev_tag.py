#!/usr/bin/env python3
"""Print the greatest semantic version tag strictly smaller than ``TAG``.

Uses integer-tuple sorting so zero-padded triple-digit segments such as
``v2.056.000`` sort cleanly above ``v2.55.0``.
"""

from __future__ import annotations

import re
import subprocess
import sys

_TAG_PAT = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")


def find_prev_tag(current_tag: str, existing_tags: list[str]) -> str | None:
    """Return the highest ``vX.Y.Z`` tag strictly smaller than ``current_tag``."""
    m_cur = _TAG_PAT.match(current_tag.strip())
    if not m_cur:
        return None
    cur_key = tuple(int(x) for x in m_cur.groups())
    candidates: list[tuple[tuple[int, int, int], str]] = []
    for raw in existing_tags:
        tag = raw.strip()
        m = _TAG_PAT.match(tag)
        if not m:
            continue
        key = tuple(int(x) for x in m.groups())
        if key < cur_key:
            candidates.append((key, tag))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    return candidates[-1][1]


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("Usage: prev_tag.py <vX.Y.Z>", file=sys.stderr)
        return 2
    raw = subprocess.check_output(["git", "tag", "-l", "v*.*.*"], text=True)
    prev = find_prev_tag(argv[1], raw.splitlines())
    if prev:
        print(prev)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
