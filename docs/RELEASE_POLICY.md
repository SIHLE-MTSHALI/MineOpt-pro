# Release & Strategic Versioning Policy

MineOpt Pro uses **effort- and impact-proportional Semantic Versioning (`MAJOR.MINOR.PATCH`)** with a single source of truth at [`VERSION`](../VERSION), mirrored in [`frontend/package.json`](../frontend/package.json), loaded at runtime by `backend/app/version.py` (`APP_VERSION`), and published on the [GitHub Releases](https://github.com/SIHLE-MTSHALI/MineOpt-pro/releases) page.

---

## Core Principle: Fixed-Width Triple-Digit Versioning (`X.YYY.ZZZ`)

Starting after `v2.55.0` (from `v2.056.000` through `v3.000.000` and beyond), MineOpt Pro uses **fixed-width triple-digit `MAJOR.MINOR.PATCH` notation (`X.YYY.ZZZ`)** so version chronology is unambiguous at a glance (e.g. `2.056.000` → `2.060.000` → `3.000.000` → `3.001.000`).

- **Always update `VERSION`, `frontend/package.json`, and `frontend/package-lock.json` (both root `"version"` and `packages[""].version`) directly** — never run `npm version` or `npm pkg fix`, because npm's SemVer 2.0.0 normalizer rejects or strips leading zeros.
- `.github/workflows/release.yml` sorts tags by integer tuple `(int(major), int(minor), int(patch))` when computing `PREV_TAG`, ensuring exact monotonicity across historic unpadded tags (`v2.55.0`) and triple-digit tags (`v2.056.000`+).
- **Evidence Ledger Closure Rule:** Release notes and changelogs must never declare audit findings "closed" or "CLEAN" unless every finding ID maps to an executable oracle regression test recorded in [`docs/AUDIT_EVIDENCE_LEDGER.md`](AUDIT_EVIDENCE_LEDGER.md).
- Always choose the **smallest** version bump that accurately reflects the scope, effort, and compatibility impact of the change.

---

## Version Bump Criteria

| Bump | Format | When to Use | Examples |
| :--- | :--- | :--- | :--- |
| **PATCH** | `x.y.Z` | Small, backwards-compatible work: bug fixes, single focused UI/UX enhancements, single-endpoint adjustments, documentation/README refreshes, release automation/CI updates, dependency or security patches. | `v2.6.0` → `v2.6.1` (release policy, automated releases & README update); fixing a single solver edge case; tweaking a viewport HUD label. |
| **MINOR** | `x.Y.0` | Significant backwards-compatible work spanning multiple components: new engineering workbenches/modules, new optimization or modeling engines, or multi-subsystem hardening milestones. | `v2.1.0` → `v2.2.0` (full frontend correctness & a11y stage); adding a new 3D design studio or optimization workbench. |
| **MAJOR** | `X.0.0` | Deliberate **breaking** architectural, API, or database-contract overhauls, or a full-generation platform release requiring user/data migration. | `v2.x.x` → `v3.0.0` (breaking REST contract redesign or full platform architecture replacement). |

*(Note: Versions `v2.0.0`–`v2.6.0` were published prior to this policy document; from `v2.6.1` onward, every bump strictly follows the table above.)*

---

## Development & Pull Request Workflow

All engineering changes follow a standard **Issue → Branch → PR → Review → Green CI → Squash Merge → Release** lifecycle. Direct commits to `main` are disallowed for routine feature, fix, docs, or CI work.

1. **Open a GitHub Issue** with descriptive labels (`bug`, `enhancement`, `documentation`, `infrastructure`, `testing`, `priority:*`), clear scope, acceptance criteria, and the target SemVer bump (`PATCH` / `MINOR` / `MAJOR`).
2. **Create a scoped branch off `main`** named `<type>/<issue-id>-<short-slug>`:
   - `fix/<id>-<slug>` · `feat/<id>-<slug>` · `chore/<id>-<slug>` · `docs/<id>-<slug>`
3. **Implement, test locally & sync version/docs** proportionally to scope (see Release Execution Checklist below).
4. **Open a Pull Request** against `main` using [`.github/PULL_REQUEST_TEMPLATE.md`](../.github/PULL_REQUEST_TEMPLATE.md) and link the issue with `Closes #<id>`.
5. **Conduct a structured PR code review** (`gh pr review --comment` on self-authored PRs) verifying correctness, security, cross-platform behavior, test coverage, and version/docs parity before merging.
6. **Wait for green CI** — every required check in [`MineOpt Pro CI`](../.github/workflows/ci.yml) must pass. Never merge a failing PR.
7. **Squash-merge & clean up** (`gh pr merge <pr> --squash --delete-branch`), closing the linked issue automatically.
8. **Tag & verify release** — pull `main`, push the annotated tag `vX.Y.Z` to trigger [`.github/workflows/release.yml`](../.github/workflows/release.yml), and verify the live GitHub Release.

---

## Release Execution Checklist

Every completed version **must** complete all steps below:

1. **Select the strategic version number** (`PATCH`, `MINOR`, or `MAJOR`) proportional to scope.
2. **Update version sources**:
   - Root [`VERSION`](../VERSION)
   - [`frontend/package.json`](../frontend/package.json) (`"version"`)
3. **Regenerate OpenAPI documentation**:
   ```bash
   cd backend && python scripts/generate_api_docs.py
   ```
4. **Update logs and docs**:
   - Prepend the new `## [X.Y.Z] — YYYY-MM-DD (<Subtitle>)` section to [`CHANGELOG.md`](../CHANGELOG.md)
   - Prepend the matching `## vX.Y.Z` entry to [`docs/ENGINEERING_LOG.md`](ENGINEERING_LOG.md)
   - Update [`README.md`](../README.md) whenever capabilities, setup steps, release links, or test counts change
5. **Run verification & hygiene gates**:
   - Frontend: `npm run lint`, `npm test -- --watchAll=false`, `npm run build`
   - Backend: `pytest` (including `tests/test_p2_integrity_migrations_and_docs.py` OpenAPI drift check)
   - Confirm `backend/scripts/extract_release_notes.py --version X.Y.Z` parses the new changelog section cleanly
   - Confirm zero PII and zero unintended untracked files
6. **Commit, annotated-tag, and push**:
   ```bash
   git tag -a vX.Y.Z -m "vX.Y.Z: <Short summary>"
   git push origin main vX.Y.Z
   ```
7. **Publish/update the GitHub Release**:
   - [`.github/workflows/release.yml`](../.github/workflows/release.yml) automatically extracts the notes from `CHANGELOG.md` and creates or updates the GitHub Release on every pushed `v*.*.*` tag (preserving any attached binary/video assets).
   - Verify the live release page with `gh release view vX.Y.Z`.
