"""Single source of truth for the MineOpt Pro application version."""

from pathlib import Path

_VERSION_FILE = Path(__file__).resolve().parents[2] / "VERSION"


def _read_version() -> str:
    try:
        v = _VERSION_FILE.read_text(encoding="utf-8").strip()
        return v or "2.1.0"
    except OSError:
        return "2.1.0"


APP_VERSION: str = _read_version()
