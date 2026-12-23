## Summary
Briefly describe what changed and why.

Closes #<issue-number>

## SemVer Bump
- [ ] `PATCH` (`x.y.Z`) — bug fix, focused tweak, docs, CI, or release ops
- [ ] `MINOR` (`x.Y.0`) — backwards-compatible multi-component feature or hardening stage
- [ ] `MAJOR` (`X.0.0`) — breaking architectural, API, or database-contract overhaul

## Changes
- **Backend / Domain / Optimization:**
- **Frontend / 3D Viewport / Panels:**
- **Docs / CI / Release Config:**

## Verification
- [ ] `cd backend && pytest -q` passes
- [ ] `python -m pytest tests/test_root_app_module_resolution.py -q` passes
- [ ] `python backend/scripts/generate_api_docs.py --check` passes
- [ ] `cd frontend && npm run lint && npm test -- --watchAll=false && npm run build` passes
- [ ] No secrets, `.db` files, private paths, or PII included

## Code Review Sign-Off
- [ ] Correctness, edge cases & cross-platform behavior checked
- [ ] Security, auth/RBAC & input validation checked (if applicable)
- [ ] Tests cover changed behavior
- [ ] `VERSION`, `frontend/package.json`, `CHANGELOG.md`, `docs/ENGINEERING_LOG.md`, and `README.md` synced
