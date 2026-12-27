"""Generate docs/API_DOCUMENTATION.md deterministically from the live FastAPI OpenAPI schema."""

from collections import defaultdict
from pathlib import Path
import sys

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
OUTPUT_PATH = REPO_ROOT / "docs" / "API_DOCUMENTATION.md"

sys.path.insert(0, str(BACKEND_DIR))

from app.main import app  # noqa: E402
from app.version import APP_VERSION  # noqa: E402


def render_markdown() -> str:
    schema = app.openapi()
    paths = schema.get("paths", {})
    by_tag = defaultdict(list)
    total_ops = 0

    for path in sorted(paths.keys()):
        methods = paths[path]
        for method in ("get", "post", "put", "patch", "delete"):
            if method not in methods:
                continue
            op = methods[method]
            total_ops += 1
            tags = op.get("tags") or ["General"]
            summary = (op.get("summary") or op.get("operationId") or "").replace("\n", " ").strip()
            summary = summary.replace("|", "\\|")
            if path == "/health/detailed":
                auth = "JWT + Admin"
            elif path == "/health/metrics":
                auth = "Metrics Token / JWT + Admin"
            elif path == "/auth/audit":
                auth = "JWT + Admin"
            elif path.startswith("/admin"):
                auth = "JWT + Admin"
            elif path == "/auth/logout":
                auth = "Public / Optional JWT"
            elif path in {"/auth/logout/all", "/auth/sessions", "/auth/sessions/{session_id}", "/auth/users/me"}:
                auth = "JWT (User Scope)"
            elif path in {"/", "/health", "/health/", "/health/ready", "/auth/token", "/auth/register", "/auth/token/refresh"}:
                auth = "Public"
            else:
                auth = "JWT + Site Scope"
            by_tag[tags[0]].append((method.upper(), path, auth, summary))

    lines = [
        "# MineOpt Pro — API Reference (Generated from OpenAPI)",
        "",
        f"> **Auto-generated from live FastAPI `app.openapi()` for version `{APP_VERSION}`.**",
        f"> Total mounted operations: **{total_ops}** across **{len(by_tag)}** router tags.",
        "> Regenerate with `python backend/scripts/generate_api_docs.py` (verified in CI with `--check`).",
        "",
        "## Authentication",
        "",
        "- Obtain tokens via `POST /auth/token` (OAuth2 password form) and pass `Authorization: Bearer <access_token>`.",
        "- All domain routes require a valid JWT, active DB-backed session, and site-membership enforcement.",
        "- All `/admin/*` routes additionally require the `admin` role.",
        "- Public registration (`/auth/register`) is disabled by default when `ENVIRONMENT=production` (`ALLOW_PUBLIC_REGISTRATION=false`).",
        "",
        "## Endpoint Summary by Tag",
        "",
    ]

    for tag in sorted(by_tag.keys()):
        lines.append(f"### {tag}")
        lines.append("")
        lines.append("| Method | Path | Auth | Summary |")
        lines.append("| :--- | :--- | :--- | :--- |")
        for method, path, auth, summary in by_tag[tag]:
            lines.append(f"| `{method}` | `{path}` | {auth} | {summary} |")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def main() -> int:
    rendered = render_markdown()
    if "--check" in sys.argv:
        if not OUTPUT_PATH.is_file():
            print(f"MISSING: {OUTPUT_PATH}", file=sys.stderr)
            return 1
        existing = OUTPUT_PATH.read_text(encoding="utf-8")
        if existing.replace("\r\n", "\n") != rendered.replace("\r\n", "\n"):
            print(f"OUT OF DATE: {OUTPUT_PATH}. Run `python backend/scripts/generate_api_docs.py`.", file=sys.stderr)
            return 1
        print(f"OK: {OUTPUT_PATH} matches live OpenAPI schema ({APP_VERSION}).")
        return 0

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(rendered, encoding="utf-8")
    print(f"WROTE: {OUTPUT_PATH} ({len(rendered.splitlines())} lines, version {APP_VERSION}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
