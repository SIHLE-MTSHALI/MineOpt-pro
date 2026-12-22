"""
Stage P2 Verification Suite (v2.5.0):
- D-10: Production database config rejects SQLite or missing DATABASE_URL.
- D-03: Config deletion endpoints return HTTP 409 (never unhandled 500) on dependent rows.
- D-08: Alembic upgrade head -> downgrade -1 -> upgrade head round-trip, ORM table parity,
  and enforcement of uq_blocks_model_ijk unique constraint.
- D-11 / D-12: Zero duplicate OpenAPI operationIds and docs/API_DOCUMENTATION.md matches live schema.
"""

from pathlib import Path
import sqlite3
import subprocess
import sys

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.database import Base, get_db, validate_database_config
from app.domain.models_block_model import Block, BlockModelDefinition
from app.domain.models_core import Site
from app.domain.models_flow import ArcQualityObjective, FlowArc, FlowNetwork, FlowNode
from app.domain.models_resource import MaterialType, QualityField, Resource
from app.domain.models_scheduling import ScheduleVersion, Task
from app.main import app
from tests.conftest import grant_role_in_db


BACKEND_DIR = Path(__file__).resolve().parents[1]


def test_d10_production_database_validation():
    with pytest.raises(RuntimeError, match="PostgreSQL"):
        validate_database_config(env="production", db_url=None)
    with pytest.raises(RuntimeError, match="PostgreSQL"):
        validate_database_config(env="production", db_url="sqlite:///mineopt_pro.db")
    with pytest.raises(RuntimeError, match="PostgreSQL"):
        validate_database_config(env="production", db_url="sqlite:///:memory:")
    # Valid PostgreSQL URL passes
    validate_database_config(env="production", db_url="postgresql://user:pass@db:5432/mineopt")
    # Development allows SQLite
    validate_database_config(env="development", db_url="sqlite:///dev.db")


def test_d03_config_delete_returns_409_with_dependents(tmp_path):
    db_file = tmp_path / "p2_del.db"
    eng = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    Local = sessionmaker(autocommit=False, autoflush=False, bind=eng)
    Base.metadata.create_all(bind=eng)

    def _override_db():
        s = Local()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _override_db
    try:
        with TestClient(app) as client:
            client.post("/auth/register", json={"username": "p2_admin", "password": "StrongPassword!999"})
            grant_role_in_db(Local, "p2_admin", "admin")
            tok = client.post("/auth/token", data={"username": "p2_admin", "password": "StrongPassword!999"}).json()["access_token"]
            hdr = {"Authorization": f"Bearer {tok}"}

            with Local() as db:
                db.add(Site(site_id="del-site", name="Del Mine", time_zone="UTC"))
                db.add(Resource(resource_id="del-res", site_id="del-site", name="EX1", resource_type="Excavator"))
                db.add(MaterialType(material_type_id="del-mat", site_id="del-site", name="Coal", category="Coal"))
                db.add(QualityField(quality_field_id="del-qf", site_id="del-site", name="Ash_ADB"))
                db.add(ScheduleVersion(version_id="del-ver", site_id="del-site", name="V1", status="Draft"))
                db.add(Task(task_id="del-task", schedule_version_id="del-ver", material_type_id="del-mat", planned_quantity=100.0))
                db.add(FlowNetwork(network_id="del-net", site_id="del-site", name="Net"))
                db.add(FlowNode(node_id="del-n1", network_id="del-net", name="A", node_type="Source"))
                db.add(FlowNode(node_id="del-n2", network_id="del-net", name="B", node_type="ProductSink"))
                db.add(FlowArc(arc_id="del-arc", network_id="del-net", from_node_id="del-n1", to_node_id="del-n2"))
                db.add(ArcQualityObjective(
                    objective_id="del-ao", arc_id="del-arc", quality_field_id="del-qf", objective_type="Max", max_value=15.0
                ))
                db.commit()

            assert client.delete("/config/sites/del-site", headers=hdr).status_code == 409
            assert client.delete("/config/material-types/del-mat", headers=hdr).status_code == 409
            assert client.delete("/config/quality-fields/del-qf", headers=hdr).status_code == 409
    finally:
        app.dependency_overrides.clear()
        eng.dispose()


def test_d08_alembic_round_trip_parity_and_unique_constraints(tmp_path, monkeypatch):
    db_file = tmp_path / "p2_alembic.db"
    url = f"sqlite:///{db_file}"
    monkeypatch.setenv("DATABASE_URL", url)

    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)

    command.upgrade(cfg, "head")
    command.downgrade(cfg, "-1")
    command.upgrade(cfg, "head")

    conn = sqlite3.connect(str(db_file))
    try:
        db_tables = {
            r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        } - {"alembic_version", "sqlite_sequence"}
    finally:
        conn.close()
    assert db_tables == set(Base.metadata.tables.keys())

    # Verify uq_blocks_model_ijk rejects duplicate (model_id, i, j, k)
    eng = create_engine(url, connect_args={"check_same_thread": False})
    Local = sessionmaker(autocommit=False, autoflush=False, bind=eng)
    try:
        with Local() as db:
            db.add(Site(site_id="uq-site", name="UQ Mine", time_zone="UTC"))
            db.add(BlockModelDefinition(
                model_id="uq-bm", site_id="uq-site", name="BM",
                origin_x=0, origin_y=0, origin_z=0,
                block_size_x=10, block_size_y=10, block_size_z=10,
                count_x=2, count_y=2, count_z=1,
            ))
            db.commit()
            db.add(Block(block_id="b1", model_id="uq-bm", i=0, j=0, k=0, centroid_x=5, centroid_y=5, centroid_z=5))
            db.commit()
            db.add(Block(block_id="b2", model_id="uq-bm", i=0, j=0, k=0, centroid_x=5, centroid_y=5, centroid_z=5))
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()
    finally:
        eng.dispose()


def test_d11_d12_unique_openapi_ops_and_docs_freshness():
    schema = app.openapi()
    seen = set()
    dups = []
    for path, methods in schema["paths"].items():
        for method, spec in methods.items():
            oid = spec.get("operationId")
            if oid in seen:
                dups.append((method, path, oid))
            seen.add(oid)
    assert not dups, f"Duplicate OpenAPI operationIds: {dups}"

    proc = subprocess.run(
        [sys.executable, str(BACKEND_DIR / "scripts" / "generate_api_docs.py"), "--check"],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"API docs drift detected:\n{proc.stdout}\n{proc.stderr}"
