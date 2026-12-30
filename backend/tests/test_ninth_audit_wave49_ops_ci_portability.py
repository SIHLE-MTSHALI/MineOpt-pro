"""Wave 49 (v2.060.000) oracle tests for Ninth Deep Audit Phase I final closure:
- DEP-9-01: TRUST_PROXY_HEADERS hardcoded "true" in docker-compose.prod.yml + CI guard
- DEP-9-02: Dynamic Nginx realip entrypoint (strict CIDR/globbing) + deterministic frontend IP (172.28.0.10 outside ip_range)
- DEP-9-03: /secrets/ & /backups/ gitignored, umask 077, chmod 700/600, canonical physical out-of-repo check BEFORE mkdir/chmod
- DEP-9-04: Executable git mode 100755 and pure Unix LF on all tracked .sh scripts
- DEP-9-05: Fail-closed raster backup, container umask 077, tar -tzf verify, basename .sha256, preserved backup_last_success_timestamp_seconds
- DEP-9-06: Live http_5xx_total metric (both 503 response & unhandled Exception without double-count), Alertmanager, blackbox /health/ready, node-exporter, systemd timer
- DEP-9-07: Node 22, Nginx 1.28-alpine, Alpine 3.21 base image refreshes
- PORT-9-01: .gitattributes LF rules & bare root pytest.ini
"""

from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import sys

import yaml
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from app.main import app
from app.services.observability import get_metrics_snapshot


REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]


def _load_compose_yaml(path: pathlib.Path):
    class _ComposeLoader(yaml.SafeLoader):
        pass

    _ComposeLoader.add_constructor("!reset", lambda loader, node: loader.construct_sequence(node))
    return yaml.load(path.read_text(encoding="utf-8"), Loader=_ComposeLoader)


def _find_sh() -> str:
    sh = shutil.which("sh")
    if sh:
        return sh
    for cand in (r"C:\Program Files\Git\bin\sh.exe", r"C:\Program Files\Git\usr\bin\sh.exe"):
        if pathlib.Path(cand).exists():
            return cand
    return ""


def test_dep9_01_prod_compose_hardcodes_proxy_trust():
    raw_prod = (REPO_ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8")
    prod = _load_compose_yaml(REPO_ROOT / "docker-compose.prod.yml")
    be_env = prod["services"]["backend"]["environment"]
    assert be_env["TRUST_PROXY_HEADERS"] == "true"
    assert "${TRUST_PROXY_HEADERS" not in raw_prod

    ci_txt = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert 'TRUST_PROXY_HEADERS="false"' in ci_txt
    assert 'prod_be["environment"]["TRUST_PROXY_HEADERS"] == "true"' in ci_txt


def test_dep9_02_realip_entrypoint_and_deterministic_frontend_ip(tmp_path):
    prod = _load_compose_yaml(REPO_ROOT / "docker-compose.prod.yml")
    assert prod["services"]["backend"]["environment"]["TRUSTED_PROXY_IPS"] == "${TRUSTED_PROXY_IPS:-172.28.0.10}"
    assert prod["services"]["frontend"]["networks"]["mineopt-network"]["ipv4_address"] == "172.28.0.10"
    assert "OUTER_TRUSTED_PROXIES" in prod["services"]["frontend"]["environment"]
    ipam_cfg = prod["networks"]["mineopt-network"]["ipam"]["config"][0]
    assert ipam_cfg["subnet"] == "172.28.0.0/24"
    assert ipam_cfg["ip_range"] == "172.28.0.128/25"

    nginx_txt = (REPO_ROOT / "frontend" / "nginx.conf").read_text(encoding="utf-8")
    assert "include /tmp/mineopt-realip.conf;" in nginx_txt

    realip_sh = REPO_ROOT / "frontend" / "docker-entrypoint.d" / "15-mineopt-realip.sh"
    assert b"\r" not in realip_sh.read_bytes()

    sh = _find_sh()
    if sh:
        out_conf = tmp_path / "realip.conf"
        base_env = {**os.environ, "REALIP_CONF_PATH": str(out_conf)}

        # Empty -> empty file
        r_empty = subprocess.run([sh, str(realip_sh)], env={**base_env, "OUTER_TRUSTED_PROXIES": ""}, capture_output=True, text=True)
        assert r_empty.returncode == 0, r_empty.stderr
        assert out_conf.read_text(encoding="utf-8") == ""

        # Valid IPv4 CIDR + IPv6 address
        r_ok = subprocess.run(
            [sh, str(realip_sh)],
            env={**base_env, "OUTER_TRUSTED_PROXIES": "172.28.0.1, 10.0.0.0/8, 2001:db8::1/64"},
            capture_output=True,
            text=True,
        )
        assert r_ok.returncode == 0, r_ok.stderr
        conf_txt = out_conf.read_text(encoding="utf-8")
        assert "set_real_ip_from 172.28.0.1;" in conf_txt
        assert "set_real_ip_from 10.0.0.0/8;" in conf_txt
        assert "set_real_ip_from 2001:db8::1/64;" in conf_txt
        assert "real_ip_header X-Forwarded-For;" in conf_txt
        assert "real_ip_recursive on;" in conf_txt

        # Invalid/wildcard/glob entries must ALL fail non-zero
        for bad in ("999.999.999.999/99", "0.0.0.0/0", "::/0", "///", "dead:beef", "*"):
            r_bad = subprocess.run(
                [sh, str(realip_sh)],
                env={**base_env, "OUTER_TRUSTED_PROXIES": bad},
                capture_output=True,
                text=True,
            )
            assert r_bad.returncode != 0, f"Expected failure for bad CIDR '{bad}', stdout={r_bad.stdout}"


def test_dep9_03_secrets_and_backups_gitignored_and_hardened():
    gi = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "/secrets/" in gi
    assert "/backups/" in gi

    for target in ("secrets/mineopt_metrics_token", "backups/mineopt_test.dump"):
        res = subprocess.run(
            ["git", "check-ignore", target],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
        )
        assert res.returncode == 0, f"{target} must be gitignored"

    sh_path = REPO_ROOT / "scripts" / "backup_and_verify.sh"
    sh_txt = sh_path.read_text(encoding="utf-8")
    assert "umask 077" in sh_txt
    assert 'BACKUP_DIR="${BACKUP_DIR:-/var/backups/mineopt}"' in sh_txt
    assert "pwd -P" in sh_txt
    assert sh_txt.index("ALLOW_IN_REPO_BACKUP") < sh_txt.index('mkdir -p "${BACKUP_CANON}"')
    assert 'chmod 700 "${BACKUP_CANON}"' in sh_txt
    assert "chmod 600" in sh_txt

    # Live execution check: in-repo BACKUP_DIR must fail BEFORE creating directory
    bash = shutil.which("bash")
    if not bash:
        cand = pathlib.Path(r"C:\Program Files\Git\bin\bash.exe")
        bash = str(cand) if cand.exists() else ""
    if bash:
        nonexistent_in_repo = REPO_ROOT / "_w49_should_not_exist_backups"
        if nonexistent_in_repo.exists():
            shutil.rmtree(nonexistent_in_repo)
        res = subprocess.run(
            [bash, str(sh_path)],
            env={**os.environ, "BACKUP_DIR": str(nonexistent_in_repo)},
            capture_output=True,
            text=True,
        )
        assert res.returncode != 0
        assert not nonexistent_in_repo.exists(), "backup_and_verify.sh created in-repo BACKUP_DIR before rejecting!"

    ops_txt = (REPO_ROOT / "docker-compose.ops.yml").read_text(encoding="utf-8")
    assert "./backups:/backups" not in ops_txt
    assert "${BACKUP_DIR:-/var/backups/mineopt}:/backups" in ops_txt
    assert "umask 077" in ops_txt


def test_dep9_04_tracked_shell_scripts_executable_and_lf():
    out = subprocess.check_output(
        ["git", "ls-files", "-s", "*.sh"],
        cwd=str(REPO_ROOT),
        text=True,
    ).strip()
    assert out, "Expected tracked .sh scripts"
    for line in out.splitlines():
        mode, _sha, _stage, rel = line.split(None, 3)
        assert mode == "100755", f"{rel} has git mode {mode}, expected 100755"
        raw = (REPO_ROOT / rel).read_bytes()
        assert b"\r" not in raw, f"{rel} must use pure Unix LF"


def test_dep9_05_backup_script_fails_closed_on_missing_raster_and_verifies_tar():
    sh_txt = (REPO_ROOT / "scripts" / "backup_and_verify.sh").read_text(encoding="utf-8")
    assert "${COMPOSE_PROJECT_NAME}_raster_storage" in sh_txt
    assert "ALLOW_MISSING_RASTER_VOLUME" in sh_txt
    assert "umask 077 && tar -czf" in sh_txt
    assert "tar -tzf" in sh_txt
    assert 'basename "${DUMP_FILE}"' in sh_txt
    assert 'basename "${RASTER_ARCHIVE}"' in sh_txt
    assert "backup_last_success_timestamp_seconds" in sh_txt
    assert "backup_last_exit_code" in sh_txt
    assert "WITH (FORCE)" in sh_txt
    assert "prev_ts=" in sh_txt


def test_dep9_06_full_ops_loop_and_live_http_5xx_metric():
    prom = yaml.safe_load((REPO_ROOT / "docs" / "monitoring" / "prometheus.yml").read_text(encoding="utf-8"))
    am = yaml.safe_load((REPO_ROOT / "docs" / "monitoring" / "alertmanager.yml").read_text(encoding="utf-8"))
    bb = yaml.safe_load((REPO_ROOT / "docs" / "monitoring" / "blackbox.yml").read_text(encoding="utf-8"))
    alerts = yaml.safe_load((REPO_ROOT / "docs" / "monitoring" / "alerts.yml").read_text(encoding="utf-8"))
    ops = yaml.safe_load((REPO_ROOT / "docker-compose.ops.yml").read_text(encoding="utf-8"))

    assert prom["alerting"]["alertmanagers"][0]["static_configs"][0]["targets"] == ["alertmanager:9093"]
    job_names = {j["job_name"] for j in prom["scrape_configs"]}
    assert {"mineopt-backend", "mineopt-readiness", "node-exporter"}.issubset(job_names)
    assert am.get("route") and am.get("receivers")
    assert "http_ready_2xx" in bb["modules"]

    for svc in ("prometheus", "alertmanager", "blackbox-exporter", "node-exporter", "backup-runner"):
        assert svc in ops["services"], f"Missing service {svc} in docker-compose.ops.yml"

    rules = {
        r["alert"]: r["expr"]
        for g in alerts["groups"]
        for r in g["rules"]
    }
    for req in ("MineOptHttp5xxSpike", "MineOptReadinessProbeFailed", "MineOptBackupStale", "MineOptHostDiskLow"):
        assert req in rules, f"Missing alert rule {req}"
    assert "absent(backup_last_success_timestamp_seconds" in rules["MineOptBackupStale"]
    assert "squashfs" in rules["MineOptHostDiskLow"] and "> 0" in rules["MineOptHostDiskLow"]

    svc_file = REPO_ROOT / "deploy" / "systemd" / "mineopt-backup.service"
    tmr_file = REPO_ROOT / "deploy" / "systemd" / "mineopt-backup.timer"
    svc_txt = svc_file.read_text(encoding="utf-8")
    assert b"\r" not in svc_file.read_bytes() and "backup_and_verify.sh" in svc_txt
    assert "Encrypted" not in svc_txt
    assert "EnvironmentFile=-/opt/mineopt-pro/.env" in svc_txt
    assert b"\r" not in tmr_file.read_bytes() and "OnCalendar=" in tmr_file.read_text(encoding="utf-8")

    # Live middleware + unhandled_exception_handler check: verify NO double-count and clean route removal
    orig_routes = list(app.router.routes)
    orig_openapi = app.openapi_schema
    try:
        @app.get("/__wave49_503_probe__")
        def _probe_503():
            return JSONResponse(status_code=503, content={"detail": "simulated 503"})

        @app.get("/__wave49_exc_probe__")
        def _probe_exc():
            raise RuntimeError("simulated unhandled crash")

        client = TestClient(app, raise_server_exceptions=False)
        before = int(get_metrics_snapshot().get("http_5xx_total", 0))
        r503 = client.get("/__wave49_503_probe__")
        assert r503.status_code == 503
        after_503 = int(get_metrics_snapshot().get("http_5xx_total", 0))
        assert after_503 == before + 1

        rexc = client.get("/__wave49_exc_probe__")
        assert rexc.status_code == 500
        after_exc = int(get_metrics_snapshot().get("http_5xx_total", 0))
        assert after_exc == after_503 + 1, f"Expected +1 (no double-count), got {after_exc - after_503}"
    finally:
        app.router.routes[:] = orig_routes
        app.openapi_schema = orig_openapi


def test_dep9_07_and_port9_01_base_images_gitattributes_and_root_pytest():
    fe_df = (REPO_ROOT / "frontend" / "Dockerfile").read_text(encoding="utf-8")
    assert "FROM node:22-alpine AS builder" in fe_df
    assert "FROM nginxinc/nginx-unprivileged:1.28-alpine" in fe_df

    ci_txt = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert 'node-version: "22"' in ci_txt

    sh_txt = (REPO_ROOT / "scripts" / "backup_and_verify.sh").read_text(encoding="utf-8")
    assert 'ALPINE_IMAGE="${ALPINE_IMAGE:-alpine:3.21}"' in sh_txt

    ga_txt = (REPO_ROOT / ".gitattributes").read_text(encoding="utf-8")
    assert "*.sh text eol=lf" in ga_txt
    assert "docs/monitoring/*.yml text eol=lf" in ga_txt

    root_ini = (REPO_ROOT / "pytest.ini").read_text(encoding="utf-8")
    assert "pythonpath = backend" in root_ini

    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "tests/test_root_app_module_resolution.py"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
