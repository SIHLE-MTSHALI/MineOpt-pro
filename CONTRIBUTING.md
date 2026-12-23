# Contributing to MineOpt Pro

Thank you for contributing to **MineOpt Pro**.

## Getting Started

1. Fork the repository and create a branch from `main`.
2. Set up the backend (`Python 3.11+`) and frontend (`Node 20+`):
   ```bash
   cd backend
   pip install -r requirements.txt
   alembic upgrade head
   cd ../frontend
   npm ci
   ```
3. Run the automated verification suite before opening a PR:
   ```bash
   # Backend tests + root ASGI check
   cd backend && pytest -q
   cd .. && PYTHONPATH=. pytest tests -q

   # Frontend lint, unit tests & production build
   cd frontend && npm run lint && npm test -- --watchAll=false && npm run build
   ```

## Standards

- Keep PRs scoped to a single coherent feature or fix.
- Add backend `pytest` or frontend Jest coverage for new endpoints, optimization models, and UI workflows.
- Ensure no secrets, database files (`.db`), local paths, or personal data are committed.
- Update relevant documentation under `docs/` or `README.md` when routes or setup commands change.
- Follow the effort-proportional Semantic Versioning and GitHub Releases checklist in [`docs/RELEASE_POLICY.md`](docs/RELEASE_POLICY.md) (update `VERSION`, `frontend/package.json`, `CHANGELOG.md`, `docs/ENGINEERING_LOG.md`, and regenerate `docs/API_DOCUMENTATION.md`).
