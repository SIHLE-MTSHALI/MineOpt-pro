# Contributing to MineOpt Pro

Thank you for contributing to **MineOpt Pro**.

## Getting Started

1. Open a labeled GitHub Issue describing the scope, acceptance criteria, and target SemVer bump (`PATCH` / `MINOR` / `MAJOR`).
2. Fork the repository (or branch directly if you have write access) and create a scoped branch off `main` (`fix/<id>-<slug>`, `feat/<id>-<slug>`, `chore/<id>-<slug>`, or `docs/<id>-<slug>`). Do not commit directly to `main`.
3. Set up the backend (`Python 3.11+`) and frontend (`Node 20+`):
   ```bash
   cd backend
   pip install -r requirements.txt
   alembic upgrade head
   cd ../frontend
   npm ci
   ```
4. Run the automated verification suite before opening a PR:
   ```bash
   # Backend tests + root ASGI check + OpenAPI drift check
   cd backend && pytest -q && python scripts/generate_api_docs.py --check
   cd .. && python -m pytest tests/test_root_app_module_resolution.py -q

   # Frontend lint, unit tests & production build
   cd frontend && npm run lint && npm test -- --watchAll=false && npm run build
   ```
5. Open a Pull Request using [`.github/PULL_REQUEST_TEMPLATE.md`](.github/PULL_REQUEST_TEMPLATE.md) with `Closes #<issue>`, complete a structured code review on the PR diff, wait for all **`MineOpt Pro CI`** checks to pass green, and squash-merge to `main` (deleting the branch).
6. For completed versions, tag `vX.Y.Z` on `main` and push the tag to publish the GitHub Release automatically via [`.github/workflows/release.yml`](.github/workflows/release.yml).

## Standards

- Keep PRs scoped to a single coherent feature or fix.
- Add backend `pytest` or frontend Jest coverage for new endpoints, optimization models, and UI workflows.
- Ensure no secrets, database files (`.db`), local paths, or personal data are committed.
- Update relevant documentation under `docs/` or `README.md` when routes or setup commands change.
- Follow the effort-proportional Semantic Versioning and GitHub Releases checklist in [`docs/RELEASE_POLICY.md`](docs/RELEASE_POLICY.md) (update `VERSION`, `frontend/package.json`, `CHANGELOG.md`, `docs/ENGINEERING_LOG.md`, and regenerate `docs/API_DOCUMENTATION.md`).
