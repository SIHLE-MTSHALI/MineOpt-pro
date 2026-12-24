"""Third Deep Audit — Wave 3 (v2.15.0): Pit optimizer (GEO-01), block model NaN/stale
primary (GEO-02, GEO-03, S-6), gap & inclined compositing (GEO-04), 3D anisotropy API
(GEO-05), and linked CAD holes (GEO-06) oracle tests.
"""

import math
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.domain.models_block_model import Block, BlockModelDefinition
from app.domain.models_borehole import BoreholeCollar, BoreholeInterval
from app.domain.models_core import Site
from app.services.block_model_service import BlockModelService, EstimationConfig
from app.services.cad_string_service import CADStringService
from app.services.kriging_service import KrigingService, SamplePoint, VariogramModel, VariogramParams
from app.services.pit_optimizer_service import PitOptimizerService


@pytest.fixture
def w3_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = SessionLocal()
    db.add(Site(site_id="w3-audit-site", name="Wave 3 Audit Site"))
    db.commit()
    try:
        yield db
    finally:
        db.close()


def test_geo01_pit_optimizer_rejects_invalid_revenue_factors(w3_db):
    pos = PitOptimizerService(w3_db)
    with pytest.raises(ValueError, match="revenue_factors|Revenue factor|empty"):
        pos.run_pit_optimization(site_id="w3-audit-site", revenue_factors=[])
    with pytest.raises(ValueError, match="non-finite"):
        pos.run_pit_optimization(site_id="w3-audit-site", revenue_factors=[float("nan")])
    with pytest.raises(ValueError, match="out of valid range"):
        pos.run_pit_optimization(site_id="w3-audit-site", revenue_factors=[0.01])


def test_geo01_waste_duration_included_in_npv_and_specified_case_bounded(w3_db):
    """High-strip pit must include waste_bcm * 2.30 in mine life and DCF duration."""
    # Seed 4 corner boreholes with shallow overburden + deep coal seam.
    for idx, (x, y) in enumerate([(0, 0), (100, 0), (100, 100), (0, 100)]):
        c = BoreholeCollar(
            collar_id=f"c-{idx}",
            site_id="w3-audit-site",
            hole_id=f"BH-{idx}",
            easting=float(x),
            northing=float(y),
            elevation=100.0,
            total_depth=50.0,
        )
        w3_db.add(c)
        w3_db.flush()
        w3_db.add(
            BoreholeInterval(
                collar_id=c.collar_id,
                from_depth=35.0,
                to_depth=45.0,
                seam_name="S1",
                lithology_code="COAL",
                quality_vector={"Ash": 14.0, "CV": 24.0},
            )
        )
    w3_db.commit()

    pos = PitOptimizerService(w3_db)
    res = pos.run_pit_optimization(
        site_id="w3-audit-site",
        annual_capacity_mtpa=0.05,
        discount_rate_pct=20.0,
        revenue_factors=[0.6, 0.8, 1.0, 1.2],
    )
    assert res["capacity_basis"] == "total_material_mtpa"
    assert res["specified_case_methodology"] == "bench_lag_pushback_schedule"
    opt = next(s for s in res["shells"] if s["rf"] == res["optimal_rf"])
    # Mine life MUST exceed coal-only life whenever waste > 0!
    coal_only_yrs = opt["coal_tonnes"] / 50_000.0
    total_mat_yrs = (opt["coal_tonnes"] + opt["waste_bcm"] * 2.30) / 50_000.0
    assert opt["mine_life_years"] == pytest.approx(total_mat_yrs, abs=0.3)
    assert opt["mine_life_years"] > coal_only_yrs * 1.5
    lo = min(opt["worst_case_npv"], opt["best_case_npv"]) - 1.0
    hi = max(opt["worst_case_npv"], opt["best_case_npv"]) + 1.0
    assert lo <= opt["specified_case_npv"] <= hi


def test_geo02_cutoff_field_nan_not_rescued_by_other_finite_quality(w3_db):
    bm = BlockModelDefinition(
        model_id="bm-g02",
        site_id="w3-audit-site",
        name="G02",
        origin_x=0.0, origin_y=0.0, origin_z=0.0,
        block_size_x=10.0, block_size_y=10.0, block_size_z=1.0,
        count_x=1, count_y=1, count_z=1,
    )
    w3_db.add(bm)
    w3_db.flush()
    w3_db.add(Block(
        block_id="blk-g02",
        model_id="bm-g02",
        i=0, j=0, k=0,
        centroid_x=5.0, centroid_y=5.0, centroid_z=0.5,
        volume_bcm=100.0, density=2.0, tonnes=200.0,
        primary_field="Ash", primary_value=float("nan"),
        quality_vector={"Ash": float("nan"), "CV": 25.0},
        num_samples=4,
    ))
    w3_db.commit()
    summary = BlockModelService(w3_db).interrogate_reserves("bm-g02", cutoff_field="Ash")
    assert summary["estimated_block_count"] == 0
    assert summary["unestimated_blocks_excluded"] == 1
    assert summary["total_recoverable_tonnes"] == pytest.approx(0.0)


def test_geo03_stale_primary_value_cleared_on_failed_reestimation(w3_db):
    """Initial Ash=42 followed by failed 1m-radius re-estimation must clear primary_value."""
    bm = BlockModelDefinition(
        model_id="bm-g03",
        site_id="w3-audit-site",
        name="G03",
        origin_x=0.0, origin_y=0.0, origin_z=0.0,
        block_size_x=10.0, block_size_y=10.0, block_size_z=10.0,
        count_x=1, count_y=1, count_z=1,
    )
    w3_db.add(bm)
    w3_db.flush()
    w3_db.add(Block(
        block_id="blk-g03",
        model_id="bm-g03",
        i=0, j=0, k=0,
        centroid_x=5.0, centroid_y=5.0, centroid_z=95.0,
        volume_bcm=1000.0, density=2.0, tonnes=2000.0,
        primary_field="Ash", primary_value=42.0,
        quality_vector={"Ash": 42.0},
        num_samples=3,
    ))
    # Place 3 samples far away (100m+) so search_radius=1.0 fails to estimate block.
    cids = []
    for idx in range(3):
        c = BoreholeCollar(
            collar_id=f"far-{idx}",
            site_id="w3-audit-site",
            hole_id=f"FAR-{idx}",
            easting=200.0 + idx * 10.0,
            northing=200.0,
            elevation=100.0,
            total_depth=20.0,
        )
        w3_db.add(c)
        w3_db.flush()
        cids.append(c.collar_id)
        w3_db.add(BoreholeInterval(
            collar_id=c.collar_id,
            from_depth=0.0, to_depth=10.0,
            seam_name="S1",
            quality_vector={"Ash": 15.0},
        ))
    w3_db.commit()

    bms = BlockModelService(w3_db)
    cfg = EstimationConfig(
        quality_field="Ash",
        method="idw",
        search_radius=1.0,
        min_samples=1,
        run_cross_validation=False,
    )
    res = bms.estimate_grades("bm-g03", cids, cfg)
    assert res.success is True
    assert res.blocks_estimated == 0

    blk = w3_db.query(Block).filter(Block.block_id == "blk-g03").first()
    assert blk.primary_value is None
    assert "Ash" not in (blk.quality_vector or {})
    assert blk.estimation_method == "unestimated"

    summary = bms.interrogate_reserves("bm-g03", cutoff_field="Ash")
    assert summary["estimated_block_count"] == 0
    assert summary["unestimated_blocks_excluded"] == 1


def test_geo04_compositing_flushes_on_depth_gap_and_inclined_xyz(w3_db):
    """Intervals 0-3m@1 and 10-13m@3 with 5m composite MUST NOT bridge the 7m gap."""
    c = BoreholeCollar(
        collar_id="bh-gap",
        site_id="w3-audit-site",
        hole_id="BH-GAP",
        easting=100.0, northing=200.0, elevation=300.0,
        azimuth=90.0, dip=-45.0, total_depth=20.0,
    )
    w3_db.add(c)
    w3_db.flush()
    w3_db.add_all([
        BoreholeInterval(
            collar_id="bh-gap", from_depth=0.0, to_depth=3.0,
            seam_name="S1", quality_vector={"Ash": 1.0},
        ),
        BoreholeInterval(
            collar_id="bh-gap", from_depth=10.0, to_depth=13.0,
            seam_name="S1", quality_vector={"Ash": 3.0},
        ),
    ])
    w3_db.commit()

    samples = BlockModelService(w3_db)._get_samples_from_boreholes(
        ["bh-gap"], "Ash", composite_length_m=5.0
    )
    assert len(samples) == 2
    assert samples[0].value == pytest.approx(1.0)
    assert samples[1].value == pytest.approx(3.0)
    # Verify inclined borehole midpoint XYZ (dip=-45 -> incl=45 deg, az=90 -> +X easting shift)
    assert samples[0].x == pytest.approx(100.0 + 1.5 * math.sin(math.radians(45.0)), abs=0.05)
    assert samples[0].z == pytest.approx(300.0 - 1.5 * math.cos(math.radians(45.0)), abs=0.05)


def test_geo05_kriging_3d_anisotropy_and_azimuth_affect_predictions():
    ks = KrigingService()
    samples = [
        SamplePoint(0.0, 0.0, 0.0, 10.0),
        SamplePoint(10.0, 0.0, 0.0, 20.0),
        SamplePoint(0.0, 10.0, 0.0, 30.0),
        SamplePoint(10.0, 10.0, 10.0, 40.0),
        SamplePoint(5.0, 5.0, 5.0, 25.0),
    ]
    target = [(3.0, 7.0, 2.0)]
    p_iso = VariogramParams(VariogramModel.SPHERICAL, nugget=0.1, sill=100.0, range=30.0, anisotropy=(1.0, 1.0, 1.0), azimuth=0.0)
    p_x = VariogramParams(VariogramModel.SPHERICAL, nugget=0.1, sill=100.0, range=30.0, anisotropy=(4.0, 1.0, 1.0), azimuth=0.0)
    p_y = VariogramParams(VariogramModel.SPHERICAL, nugget=0.1, sill=100.0, range=30.0, anisotropy=(1.0, 4.0, 1.0), azimuth=0.0)
    p_az = VariogramParams(VariogramModel.SPHERICAL, nugget=0.1, sill=100.0, range=30.0, anisotropy=(4.0, 1.0, 1.0), azimuth=45.0)

    e_iso = ks.ordinary_kriging(samples, target, p_iso)[0].estimated_value
    e_x = ks.ordinary_kriging(samples, target, p_x)[0].estimated_value
    e_y = ks.ordinary_kriging(samples, target, p_y)[0].estimated_value
    e_az = ks.ordinary_kriging(samples, target, p_az)[0].estimated_value
    assert abs(e_x - e_iso) > 1e-4
    assert abs(e_y - e_iso) > 1e-4
    assert abs(e_x - e_y) > 1e-4
    assert abs(e_az - e_x) > 1e-4


def test_geo06_cad_boolean_links_holes_and_reports_net_area(w3_db):
    svc = CADStringService(w3_db)
    outer = svc.create_string(
        site_id="w3-audit-site",
        name="Outer",
        vertices=[(0, 0, 100), (100, 0, 100), (100, 100, 100), (0, 100, 100)],
        string_type="pit_boundary",
        is_closed=True,
    )
    inner = svc.create_string(
        site_id="w3-audit-site",
        name="Inner",
        vertices=[(25, 25, 100), (75, 25, 100), (75, 75, 100), (25, 75, 100)],
        string_type="pit_boundary",
        is_closed=True,
    )
    res = svc.boolean_strings("w3-audit-site", outer.string_id, inner.string_id, operation="difference")
    assert res["hole_count"] == 1
    assert res["area_ha"] == pytest.approx(0.75, abs=1e-3)
    assert res["persisted_area_ha"] == pytest.approx(0.75, abs=1e-3)
    assert res["total_area_ha"] == pytest.approx(0.75, abs=1e-3)
    hole_str = res["hole_strings"][0]
    assert hole_str.parent_string_id == res["string"].string_id
    # calculate_area on outer subtracts linked interior hole -> 7500 m2 (NOT 10000!)
    assert svc.calculate_area(res["string"].string_id) == pytest.approx(7500.0, abs=1.0)
