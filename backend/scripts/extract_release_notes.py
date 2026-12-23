#!/usr/bin/env python3
"""Extract structured release title and notes for a version from CHANGELOG.md.

Stdlib-only helper used locally and by .github/workflows/release.yml so every
GitHub Release mirrors the exact curated CHANGELOG.md section.
"""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys


_HEADING_RE = re.compile(
    r"^##\s+\[(?P<ver>[^\]]+)\]\s*(?:[—–-]\s*(?P<rest>.*))?$"
)


def _split_heading_subtitle(rest: str) -> str:
    """Extract subtitle from e.g. '2026-12-23 (Short Title)'."""
    text = (rest or "").strip()
    m = re.match(r"^\d{4}-\d{2}-\d{2}\s*\((.+)\)\s*$", text)
    if m:
        return m.group(1).strip()
    m_plain = re.match(r"^\d{4}-\d{2}-\d{2}\s*(?:[—–-]\s*)?(.*)$", text)
    if m_plain and m_plain.group(1).strip():
        return m_plain.group(1).strip()
    return text


def extract_section(changelog_text: str, version: str) -> tuple[str, str]:
    """Return (title, body_markdown) for the requested version (no leading 'v')."""
    target = version.lstrip("v").strip()
    lines = changelog_text.splitlines()
    start_idx: int | None = None
    heading_rest = ""

    for idx, line in enumerate(lines):
        m = _HEADING_RE.match(line.strip())
        if m and m.group("ver").strip() == target:
            start_idx = idx
            heading_rest = m.group("rest") or ""
            break

    if start_idx is None:
        raise ValueError(f"Version [{target}] not found in changelog.")

    body_lines: list[str] = []
    for line in lines[start_idx + 1 :]:
        if line.startswith("## "):
            break
        body_lines.append(line)

    body = "\n".join(body_lines).strip()
    subtitle = _split_heading_subtitle(heading_rest)
    title = f"MineOpt Pro v{target} — {subtitle}" if subtitle else f"MineOpt Pro v{target}"
    return title, body


def main() -> int:
    parser = argparse.ArgumentParser(description="Extract release notes from CHANGELOG.md")
    parser.add_argument("--version", required=True, help="Version number (e.g. 2.6.1 or v2.6.1)")
    parser.add_argument(
        "--changelog",
        default=str(Path(__file__).resolve().parents[2] / "CHANGELOG.md"),
        help="Path to CHANGELOG.md",
    )
    parser.add_argument("--prev-tag", default=None, help="Previous git tag for compare link")
    parser.add_argument(
        "--repo",
        default="SIHLE-MTSHALI/MineOpt-pro",
        help="GitHub owner/repo slug for compare link",
    )
    parser.add_argument("--title-only", action="store_true", help="Print only the release title")
    parser.add_argument("--output", default=None, help="Optional file path to write output (UTF-8)")
    args = parser.parse_args()

    changelog_path = Path(args.changelog)
    if not changelog_path.is_file():
        print(f"ERROR: changelog not found: {changelog_path}", file=sys.stderr)
        return 1

    text = changelog_path.read_text(encoding="utf-8")
    try:
        title, body = extract_section(text, args.version)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if args.title_only:
        result = title
    else:
        tag = f"v{args.version.lstrip('v').strip()}"
        parts = [body] if body else []
        if args.prev_tag:
            prev = args.prev_tag.strip()
            parts.append(f"**Full Changelog**: https://github.com/{args.repo}/compare/{prev}...{tag}")
        result = "\n\n".join(parts).strip() + "\n"

    if args.output:
        Path(args.output).write_text(result, encoding="utf-8")
    else:
        sys.stdout.write(result + ("\n" if args.title_only else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
