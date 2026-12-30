"""Wave 50 (v2.061.000): Pillar 1A oracle tests for multi-commodity profiles,
living project terminology, safe AST derived formulas, linear-then-ratio blending,
commodity-aware classification, and unlimited dynamic quality ingestion.
"""

from __future__ import annotations

import pathlib
import sqlite3
import uuid

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.domain.models_core import Site
from app.domain.models_resource import QualityField
from app.main import app
from app.services.borehole_import_service import BoreholeImportService
from app.services.commodity_profiles import (
    COMMODITY_PROFILES,
    get_commodity_profile,
    list_commodity_profiles,
    resolve_site_terminology,
)
from app.services.formula_evaluator import (
    evaluate_formula,
    parse_formula,
    topological_sort_derived_fields,
    validate_formula,
)
from app.services.material_classification import (
    classify_material_tristate,
    classify_ore_tristate,
    classify_task_is_coal,
    classify_task_is_ore,
)
from app.services.quality_service import QualityService
from app.services.reconciliation_service import ReconciliationService
from app.services.security import UserContext, get_current_user
from app.services.tabular_parser import TabularParser


REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]


@pytest.fixture()
def db_session():
    eng = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=eng)
    SessionLocal = sessionmaker(bind=eng)
    sess = SessionLocal()
    try:
        yield sess
    finally:
        sess.close()
        eng.dispose()
EXPECTED_PROFILES = {
    "coal",
    "iron_ore",
    "bauxite",
    "manganese",
    "chromite",
    "phosphate",
    "limestone",
    "gypsum_potash",
    "custom_stratified",
}


def test_all_eight_presets_plus_custom_and_coal_wording_preserved():
    profiles = list_commodity_profiles()
    ids = {p["id"] for p in profiles}
    assert ids == EXPECTED_PROFILES

    coal = get_commodity_profile("coal")
    assert coal["terminology"]["ore_label"] == "Coal"
    assert coal["terminology"]["unit_label"] == "Seam"
    assert coal["terminology"]["plant_label"] == "CHPP"
    assert coal["terminology"]["reporting_standard"] == "SANS 10320"
    assert coal["supports_moisture_basis"] is True
    assert coal["supports_washability"] is True

    # Every preset's derived formulas must parse cleanly and form a valid DAG
    for pid, prof in COMMODITY_PROFILES.items():
        derived = [
            (f["name"], f["formula_expression"])
            for f in prof["quality_fields"]
            if f.get("field_type") == "derived"
        ]
        if derived:
            ordered = topological_sort_derived_fields(derived)
            assert len(ordered) == len(derived), f"Cycle in {pid}"
        all_names = [f["name"] for f in prof["quality_fields"]]
        for fname, expr in derived:
            res = validate_formula(expr, available_fields=all_names)
            assert res["valid"] is True, f"Invalid formula {pid}.{fname}: {expr}"

    # Overrides merge cleanly without mutating preset defaults
    ov_site = {"commodity_profile": "chromite", "terminology_overrides": {"plant_label": "Spiral Plant"}}
    terms = resolve_site_terminology(ov_site)
    assert terms["ore_label"] == "Chromite Ore"
    assert terms["unit_label"] == "Reef"
    assert terms["plant_label"] == "Spiral Plant"
    assert get_commodity_profile("chromite")["terminology"]["plant_label"] == "Concentrator"


def test_formula_evaluator_security_math_and_cycles():
    # Real industrial moduli checks
    assert evaluate_formula("(100 * CaO) / (2.8 * SiO2 + 1.18 * Al2O3 + 0.65 * Fe2O3)", {"CaO": 44.0, "SiO2": 14.0, "Al2O3": 3.5, "Fe2O3": 2.0}) == pytest.approx(4400.0 / (39.2 + 4.13 + 1.3), rel=1e-9)
    assert evaluate_formula("SiO2 / (Al2O3 + Fe2O3)", {"SiO2": 14.0, "Al2O3": 3.5, "Fe2O3": 1.5}) == pytest.approx(2.8, rel=1e-9)
    assert evaluate_formula("Al2O3 / Fe2O3", {"Al2O3": 4.0, "Fe2O3": 2.5}) == pytest.approx(1.6, rel=1e-9)
    assert evaluate_formula("(Cr2O3 * 0.6842) / (FeO * 0.7773)", {"Cr2O3": 42.0, "FeO": 21.0}) == pytest.approx((42.0 * 0.6842) / (21.0 * 0.7773), rel=1e-9)
    assert evaluate_formula("Mn / Fe", {"Mn": 38.0, "Fe": 12.0}) == pytest.approx(38.0 / 12.0, rel=1e-9)
    assert evaluate_formula("Al2O3 / SiO2", {"Al2O3": 48.0, "SiO2": 4.0}) == pytest.approx(12.0, rel=1e-9)
    assert evaluate_formula("(Fe2O3 + Al2O3 + MgO) / P2O5", {"Fe2O3": 0.9, "Al2O3": 0.6, "MgO": 0.9, "P2O5": 30.0}) == pytest.approx(0.08, rel=1e-9)

    # Zero divisor, negative sqrt, missing variable -> None
    assert evaluate_formula("Mn / Fe", {"Mn": 38.0, "Fe": 0.0}) is None
    assert evaluate_formula("sqrt(x)", {"x": -4.0}) is None
    assert evaluate_formula("Mn / Fe", {"Mn": 38.0}) is None

    # Unsafe syntax must raise ValueError
    for bad in (
        "__import__('os').system('id')",
        "a.b + 1",
        "a[0] + 1",
        "(lambda x: x)(1)",
        "2 ** 100",
        "eval('1+1')",
        "round(1.23, ndigits=1)",
        "__builtins__",
    ):
        with pytest.raises(ValueError):
            parse_formula(bad)

    # Cycle detection
    with pytest.raises(ValueError, match="Circular"):
        topological_sort_derived_fields([("A", "A + 1")])
    with pytest.raises(ValueError, match="Circular"):
        topological_sort_derived_fields([("A", "B + 1"), ("B", "A + 1")])


def test_linear_then_ratio_blending_and_derived_coverage():
    fields = [
        QualityField(name="Cr2O3", field_type="base", aggregation_rule="WeightedAverage", display_precision=2),
        QualityField(name="FeO", field_type="base", aggregation_rule="WeightedAverage", display_precision=2),
        QualityField(
            name="Cr_Fe_Ratio",
            field_type="derived",
            formula_expression="(Cr2O3 * 0.6842) / (FeO * 0.7773)",
            display_precision=4,
        ),
    ]
    sources = [
        # Pre-computed naive ratio in input MUST be ignored in favor of post-blend formula
        {"quantity_tonnes": 700.0, "quality_vector": {"Cr2O3": 44.0, "FeO": 20.0, "Cr_Fe_Ratio": 99.0}},
        {"quantity_tonnes": 300.0, "quality_vector": {"Cr2O3": 34.0, "FeO": 26.0, "Cr_Fe_Ratio": 1.0}},
    ]
    res = QualityService.calculate_blend_quality(sources, fields=fields)
    expected_cr = 41.0
    expected_feo = 21.8
    expected_ratio = (expected_cr * 0.6842) / (expected_feo * 0.7773)
    naive_avg_ratio = 0.7 * ((44.0 * 0.6842) / (20.0 * 0.7773)) + 0.3 * ((34.0 * 0.6842) / (26.0 * 0.7773))

    assert res.quality_vector["Cr2O3"] == pytest.approx(expected_cr, abs=1e-4)
    assert res.quality_vector["FeO"] == pytest.approx(expected_feo, abs=1e-4)
    assert res.quality_vector["Cr_Fe_Ratio"] == pytest.approx(expected_ratio, abs=1e-4)
    assert abs(res.quality_vector["Cr_Fe_Ratio"] - naive_avg_ratio) > 0.02
    assert res.field_coverage["Cr_Fe_Ratio"] == 1.0

    # Partial coverage propagates conservatively (min of operands)
    partial_sources = [
        {"quantity_tonnes": 600.0, "quality_vector": {"Cr2O3": 42.0, "FeO": 20.0}},
        {"quantity_tonnes": 400.0, "quality_vector": {"Cr2O3": 38.0}},
    ]
    pres = QualityService.calculate_blend_quality(partial_sources, fields=fields)
    assert pres.field_coverage["Cr2O3"] == 1.0
    assert pres.field_coverage["FeO"] == 0.6
    assert pres.field_coverage["Cr_Fe_Ratio"] == 0.6
    assert "Cr_Fe_Ratio" in pres.partial_fields


def test_chained_derived_formulas_and_coverage_propagation():
    fields = [
        QualityField(name="A", field_type="base", aggregation_rule="WeightedAverage", display_precision=4),
        QualityField(name="B", field_type="derived", formula_expression="A * 2", display_precision=4),
        QualityField(name="C", field_type="derived", formula_expression="B + 10", display_precision=4),
    ]
    # Deliberately supply partial coverage on A
    sources = [
        {"quantity_tonnes": 400.0, "quality_vector": {"A": 5.0}},
        {"quantity_tonnes": 600.0, "quality_vector": {}},
    ]
    res = QualityService.calculate_blend_quality(sources, fields=fields)
    assert res.quality_vector["A"] == pytest.approx(5.0, abs=1e-4)
    assert res.quality_vector["B"] == pytest.approx(10.0, abs=1e-4)
    assert res.quality_vector["C"] == pytest.approx(20.0, abs=1e-4)
    assert res.field_coverage["A"] == 0.4
    assert res.field_coverage["B"] == 0.4
    assert res.field_coverage["C"] == 0.4
    assert {"A", "B", "C"}.issubset(set(res.partial_fields))


def test_wave50_cross_tenant_authz_and_material_reporting_group(db_session):
    Base.metadata.create_all(bind=db_session.get_bind())
    site_a = Site(site_id=str(uuid.uuid4()), name="Site A Iron", commodity_profile="iron_ore")
    site_b = Site(site_id=str(uuid.uuid4()), name="Site B Coal", commodity_profile="coal")
    db_session.add_all([site_a, site_b])
    db_session.commit()

    from app.domain.models_core import User, UserSiteAccess
    user_a = User(user_id="user-a", username="user-a", email="user-a@example.com", password_hash="x", is_active=True)
    db_session.add(user_a)
    db_session.flush()
    db_session.add(UserSiteAccess(user_id="user-a", site_id=site_a.site_id, access_level="write"))
    db_session.commit()

    def _override_db():
        yield db_session

    def _override_user_a_only():
        return UserContext(
            user_id="user-a",
            username="user-a",
            email="user-a@example.com",
            roles=["planner"],
            site_access=[site_a.site_id],
            session_id="sess-a",
            token_exp=9999999999,
            is_admin=False,
        )

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_current_user] = _override_user_a_only
    try:
        client = TestClient(app)
        # Allowed on Site A
        assert client.get(f"/config/sites/{site_a.site_id}/terminology").status_code == 200
        # Cross-tenant denied (403) on Site B across all new Wave 50 site-scoped endpoints
        assert client.get(f"/config/sites/{site_b.site_id}/terminology").status_code == 403
        assert client.post(f"/quality/fields/seed-profile/{site_b.site_id}").status_code == 403
        assert client.post(
            "/quality/validate-formula",
            json={"site_id": site_b.site_id, "expression": "1 + 1"},
        ).status_code == 403
        assert client.post(
            "/quality/blend",
            json={"site_id": site_b.site_id, "sources": [{"quantity_tonnes": 100, "quality_vector": {"Fe": 60.0}}]},
        ).status_code == 403

        # Commodity-aware MaterialType reporting_group default (switch to admin for site B write check)
        r_ore = client.post(
            "/config/material-types",
            json={"site_id": site_a.site_id, "name": "Hematite Lump", "category": "ROM", "default_density": 4.0},
        )
        assert r_ore.status_code == 201, r_ore.text
        assert r_ore.json()["reporting_group"] == "Ore"

        app.dependency_overrides[get_current_user] = lambda: UserContext(
            user_id="admin-w50",
            username="admin-w50",
            email="admin@example.com",
            roles=["admin"],
            site_access=["*"],
            session_id="sess-adm",
            token_exp=9999999999,
            is_admin=True,
        )
        r_coal = client.post(
            "/config/material-types",
            json={"site_id": site_b.site_id, "name": "Seam 2 ROM", "category": "ROM", "default_density": 1.45},
        )
        assert r_coal.status_code == 201, r_coal.text
        assert r_coal.json()["reporting_group"] == "Coal"
    finally:
        app.dependency_overrides.clear()


def test_commodity_aware_material_classification():
    assert classify_task_is_ore({"is_ore": True}) == (True, "kpi_tag")
    assert classify_task_is_ore({"is_ore": "false"}) == (False, "kpi_tag")
    assert classify_task_is_ore({}, material_category="Hematite", commodity_profile="iron_ore") == (True, "material_category")
    assert classify_task_is_ore({}, material_category="Bauxite", commodity_profile="bauxite") == (True, "material_category")
    assert classify_task_is_ore({}, material_name="LG6 Chromitite Reef", commodity_profile="chromite") == (True, "material_name")
    assert classify_task_is_ore({}, material_name="Pyroxenite Waste", commodity_profile="chromite") == (False, "material_name")
    assert classify_task_is_coal({}, material_name="Seam 4 Coal") == (True, "material_name")

    class _Mat:
        def __init__(self, name, cat, grp=None):
            self.name = name
            self.category = cat
            self.reporting_group = grp

    assert classify_ore_tristate({}, _Mat("Phosphate Bed A", "Phosphorite", "Ore"), "phosphate") == "ore"
    assert classify_material_tristate({}, _Mat("Limestone Bed 1", "Limestone", "Ore"), "limestone") == "coal"
    assert classify_ore_tristate({}, _Mat("Marl Overburden", "Waste", "Waste"), "phosphate") == "waste"


def test_dynamic_borehole_and_reconciliation_csv_ingestion(db_session):
    # Borehole parser detects >100 ppm and multi-commodity oxide columns
    csv_text = (
        "HoleID,From,To,Horizon,Fe,SiO2,Al2O3,Cr2O3,P2O5,CaO,Cl_ppm\n"
        "BH1,0,2,BedA,62.4,4.2,1.8,0.0,0.05,0.4,240.5\n"
        "BH1,2,4,BedB,59.1,6.5,2.4,0.0,0.08,0.7,315.0\n"
    ).encode("utf-8")
    parsed = TabularParser().parse_bytes(csv_text, "assays.csv")
    cols = BoreholeImportService(db_session)._detect_quality_columns(parsed)
    for expected in ("Fe", "SiO2", "Al2O3", "Cr2O3", "P2O5", "CaO", "Cl_ppm"):
        assert expected in cols, f"Missing {expected} in {cols}"

    # Reconciliation ingests arbitrary multi-commodity numeric columns + rejects Inf
    site = Site(site_id=str(uuid.uuid4()), name="Kalahari Mn", commodity_profile="manganese")
    db_session.add(site)
    db_session.commit()

    rec_svc = ReconciliationService(db_session)
    act_csv = (
        "record_date,source_type,tonnes,Mn,Fe,SiO2,Al2O3,P,Cr2O3,Ash\n"
        "2026-06-01,weighbridge,1500,38.5,11.2,6.4,0.8,0.035,0.01,12.1\n"
    ).encode("utf-8")
    out = rec_svc.import_actuals_csv(site.site_id, act_csv)
    assert out["records_imported"] == 1
    from app.domain.models_reconciliation import ActualProductionRecord
    row = db_session.query(ActualProductionRecord).filter_by(site_id=site.site_id).one()
    assert row.actual_quality_vector["Mn"] == 38.5
    assert row.actual_quality_vector["SiO2"] == 6.4
    assert row.actual_quality_vector["Ash"] == 12.1

    bad_csv = (
        "record_date,source_type,tonnes,Mn\n"
        "2026-06-01,weighbridge,1500,inf\n"
    ).encode("utf-8")
    with pytest.raises(ValueError, match="INVALID_ASSAY_VALUE"):
        rec_svc.import_actuals_csv(site.site_id, bad_csv)


def test_alembic_migration_m9b3c4d5e6f7_roundtrip(tmp_path):
    db_file = tmp_path / "wave50_mig.db"
    cfg = Config(str(REPO_ROOT / "backend" / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "backend" / "migrations"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_file.as_posix()}")

    command.upgrade(cfg, "l8a2b3c4d5e6")
    command.upgrade(cfg, "m9b3c4d5e6f7")

    con = sqlite3.connect(str(db_file))
    try:
        site_cols = {r[1] for r in con.execute("PRAGMA table_info(sites)").fetchall()}
        qf_cols = {r[1] for r in con.execute("PRAGMA table_info(quality_fields)").fetchall()}
        assert {"commodity_profile", "terminology_overrides"}.issubset(site_cols)
        assert {"field_type", "formula_expression", "is_key_grade", "display_precision", "display_order"}.issubset(qf_cols)
    finally:
        con.close()

    command.downgrade(cfg, "l8a2b3c4d5e6")
    command.upgrade(cfg, "m9b3c4d5e6f7")


def test_wave50_api_endpoints_and_formula_validation(db_session):
    Base.metadata.create_all(bind=db_session.get_bind())

    def _override_db():
        yield db_session

    def _override_user():
        return UserContext(
            user_id="w50-user",
            username="w50",
            email="w50@example.com",
            roles=["admin"],
            site_access=["*"],
            session_id="sess-w50",
            token_exp=9999999999,
            is_admin=True,
        )

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_current_user] = _override_user
    try:
        client = TestClient(app)
        # List profiles
        r_prof = client.get("/config/commodity-profiles")
        assert r_prof.status_code == 200
        assert len(r_prof.json()["profiles"]) == 9

        # Invalid profile -> 422
        r_bad = client.post("/config/sites", json={"name": "Bad Mine", "commodity_profile": "unobtanium"})
        assert r_bad.status_code == 422

        # Create chromite site with seeded base+derived fields & override
        r_site = client.post(
            "/config/sites",
            json={
                "name": "Bushveld LG6 Chromite",
                "commodity_profile": "chromite",
                "seed_default_qualities": True,
                "terminology_overrides": {"plant_label": "Spiral Concentrator"},
            },
        )
        assert r_site.status_code == 201, r_site.text
        sid = r_site.json()["site_id"]
        assert r_site.json()["commodity_profile"] == "chromite"

        r_terms = client.get(f"/config/sites/{sid}/terminology")
        assert r_terms.status_code == 200
        assert r_terms.json()["ore_label"] == "Chromite Ore"
        assert r_terms.json()["unit_label"] == "Reef"
        assert r_terms.json()["plant_label"] == "Spiral Concentrator"

        # Seeded fields include derived Cr_Fe_Ratio
        r_qf = client.get(f"/config/quality-fields?site_id={sid}")
        assert r_qf.status_code == 200
        names = {q["name"] for q in r_qf.json()}
        assert {"Cr2O3", "FeO", "Cr_Fe_Ratio"}.issubset(names)

        # Unsafe formula -> 422; cycle -> 422
        assert client.post(
            "/config/quality-fields",
            json={"site_id": sid, "name": "BadF", "field_type": "derived", "formula_expression": "__import__('os')"},
        ).status_code == 422
        assert client.post(
            "/config/quality-fields",
            json={"site_id": sid, "name": "Cr2O3_Loop", "field_type": "derived", "formula_expression": "Cr2O3_Loop + 1"},
        ).status_code == 422

        # Quality router POST /quality/fields uses fixed ORM columns cleanly
        r_qr = client.post(
            "/quality/fields",
            json={
                "site_id": sid,
                "name": "Gangue_Index",
                "display_name": "Silica + Alumina",
                "unit": "%",
                "unit_basis": "DB",
                "field_type": "derived",
                "formula_expression": "SiO2 + Al2O3",
            },
        )
        assert r_qr.status_code == 200, r_qr.text
        assert r_qr.json()["formula_expression"] == "SiO2 + Al2O3"

        # Validate formula preview endpoint
        r_val = client.post(
            "/quality/validate-formula",
            json={"site_id": sid, "expression": "(Cr2O3 * 0.6842) / (FeO * 0.7773)", "sample_values": {"Cr2O3": 40.0, "FeO": 20.0}},
        )
        assert r_val.status_code == 200
        assert r_val.json()["sample_result"] == pytest.approx((40.0 * 0.6842) / (20.0 * 0.7773), rel=1e-9)

        # /quality/blend with site_id computes derived Cr_Fe_Ratio post-blend
        r_blend = client.post(
            "/quality/blend",
            json={
                "site_id": sid,
                "sources": [
                    {"quantity_tonnes": 700, "quality_vector": {"Cr2O3": 44.0, "FeO": 20.0}},
                    {"quantity_tonnes": 300, "quality_vector": {"Cr2O3": 34.0, "FeO": 26.0}},
                ],
            },
        )
        assert r_blend.status_code == 200
        expected_cr_fe = (41.0 * 0.6842) / (21.8 * 0.7773)
        assert r_blend.json()["quality_vector"]["Cr_Fe_Ratio"] == pytest.approx(expected_cr_fe, abs=0.01)
    finally:
        app.dependency_overrides.clear()
