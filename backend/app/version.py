"""Single source of truth for the MineOpt Pro application version."""

import os
from pathlib import Path

_CANDIDATE_VERSION_FILES = (
    Path(__file__).resolve().parents[1] / "VERSION",  # Container layout: /app/VERSION
    Path(__file__).resolve().parents[2] / "VERSION",  # Repo layout: <repo>/VERSION
)


def _read_version(
    candidates: tuple[Path, ...] = _CANDIDATE_VERSION_FILES,
    env_override: str | None = None,
) -> str:
    override = (os.environ.get("APP_VERSION", "") if env_override is None else env_override).strip()
    if override:
        return override
    for path in candidates:
        try:
            v = path.read_text(encoding="utf-8").strip()
            if v:
                return v
        except OSError:
            continue
    searched = ", ".join(str(p) for p in candidates)
    raise RuntimeError(
        f"MineOpt Pro VERSION file not found or empty (searched: {searched}). "
        "Ensure VERSION is bundled into the runtime image or APP_VERSION is set."
    )


APP_VERSION: str = _read_version()
