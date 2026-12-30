"""Wave 44 (v2.55.0) RC freeze verification tests: DEP-8-06 ops artifacts, docs & version sync."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import yaml


REPO_ROOT = Path(__file__).resolve().parents[2]


def _read_text(rel: str) -> str:
    return (REPO_ROOT / rel).read_text(encoding="utf-8")


def test_prometheus_and_alerts_yaml_reference_real_metrics():
    prom_path = REPO_ROOT / "docs" / "monitoring" / "prometheus.yml"
    alerts_path = REPO_ROOT / "docs" / "monitoring" / "alerts.yml"
    prom = yaml.safe_load(prom_path.read_text(encoding="utf-8"))
    alerts = yaml.safe_load(alerts_path.read_text(encoding="utf-8"))

    assert "alerts.yml" in (prom.get("rule_files") or [])
    assert isinstance(alerts.get("groups"), list) and len(alerts["groups"]) >= 2

    # Collect all emitted metric names from backend/app
    app_corpus = "\n".join(
        p.read_text(encoding="utf-8", errors="ignore")
        for p in (REPO_ROOT / "backend" / "app").rglob("*.py")
    )
    referenced_metrics = set()
    rule_count = 0
    for grp in alerts["groups"]:
        for rule in grp.get("rules") or []:
            rule_count += 1
            assert rule.get("alert") and rule.get("expr") and rule.get("labels", {}).get("severity")
            if "mineopt_" in rule["expr"]:
                # Ensure lazy counters fire on first rare event via `unless ... offset`
                assert "unless" in rule["expr"], f"Alert '{rule['alert']}' must guard lazy counters with 'unless'"
            for m in re.findall(r"\bmineopt_[a-z0-9_]+\b", rule["expr"]):
                referenced_metrics.add(m)
    assert rule_count >= 7
    assert referenced_metrics, "Expected at least one mineopt_* metric referenced in alerts.yml"
    for metric_id in sorted(referenced_metrics):
        raw_name = metric_id[len("mineopt_"):]
        assert raw_name in app_corpus, f"Alert metric '{metric_id}' not emitted anywhere in backend/app"
    assert b"\r" not in prom_path.read_bytes(), "docs/monitoring/prometheus.yml must use pure Unix LF"
    assert b"\r" not in alerts_path.read_bytes(), "docs/monitoring/alerts.yml must use pure Unix LF"


def test_backup_and_verify_script_unix_lf_and_safety_guards():
    sh_path = REPO_ROOT / "scripts" / "backup_and_verify.sh"
    raw = sh_path.read_bytes()
    assert b"\r" not in raw, "scripts/backup_and_verify.sh must use pure Unix LF line endings"
    txt = raw.decode("utf-8")
    assert txt.startswith("#!/usr/bin/env bash\n")
    for token in ("set -euo pipefail", "pg_dump", "pg_restore", "sha256sum", "trap cleanup EXIT", "alembic_version", "printf '%s  %s\\n'"):
        assert token in txt, f"Missing '{token}' in scripts/backup_and_verify.sh"
    assert re.search(r"\bsed\s+", txt) is None, "Avoid unescaped sed path replacement in scripts/backup_and_verify.sh"


def test_docker_compose_ops_overlay_valid_and_mounts_monitoring():
    ops_path = REPO_ROOT / "docker-compose.ops.yml"
    data = yaml.safe_load(ops_path.read_text(encoding="utf-8"))
    svcs = data.get("services") or {}
    assert "prometheus" in svcs
    vols = "\n".join(str(v) for v in (svcs["prometheus"].get("volumes") or []))
    assert "docs/monitoring/prometheus.yml" in vols
    assert "docs/monitoring/alerts.yml" in vols
    assert "127.0.0.1:9090:9090" in [str(p) for p in (svcs["prometheus"].get("ports") or [])]
    br_cmd = "\n".join(str(c) for c in (svcs["backup-runner"].get("command") or []))
    assert "set -eu" in br_cmd and "DONE=1" in br_cmd
    assert br_cmd.index("sha256sum") < br_cmd.index('mv "$${TMP}"')
    assert "basename" in br_cmd


def test_version_sync_docs_and_no_competitor_names():
    ver = _read_text("VERSION").strip()
    pkg = json.loads(_read_text("frontend/package.json"))
    lock = json.loads(_read_text("frontend/package-lock.json"))
    assert pkg["version"] == ver
    assert lock["version"] == ver
    assert lock["packages"][""]["version"] == ver

    readme = _read_text("README.md")
    assert f"v{ver}" in readme
    assert "alerts.yml" in readme
    assert "backup_and_verify.sh" in readme
    assert "docker-compose.ops.yml" in readme

    contributing = _read_text("CONTRIBUTING.md")
    dev_guide = _read_text("docs/DEVELOPER_GUIDE.md")
    runbook = _read_text("docs/OPERATIONS_RUNBOOK.md")
    assert "Python 3.12+" in contributing
    assert "Python 3.12 or newer" in dev_guide
    assert "src/" not in dev_guide or "Legacy Dash" not in dev_guide

    for required in ("RPO", "RTO", "MINEOPT_MIGRATION_ALLOW_DESTRUCTIVE", "backup_and_verify.sh", "CVE-2026-137940", "13.1.0", "ImageMath", "65534", "set_real_ip_from", "TLSv1.2"):
        assert required in runbook, f"Missing '{required}' in docs/OPERATIONS_RUNBOOK.md"

    banned = ("deswik", "rpmglobal", "minex", "vulcan", "microstation", "surpac", "mineplanner")
    for doc_name, content in (
        ("README.md", readme),
        ("CONTRIBUTING.md", contributing),
        ("docs/DEVELOPER_GUIDE.md", dev_guide),
        ("docs/OPERATIONS_RUNBOOK.md", runbook),
    ):
        low = content.lower()
        for word in banned:
            assert word not in low, f"Competitor name '{word}' found in {doc_name}"
