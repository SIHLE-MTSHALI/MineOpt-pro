"""Third Deep Audit — Wave 2 (v2.14.0): Bench-above-terrain, triangle clip,
pinch-out/berm-frustum volume (S-4), and haul ramp gate (GEO-07) tests.
"""

import math
import numpy as np
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.domain.models_core import Site
from app.domain.models_surface import CADString, StringType
from app.services.pit_design_service import PitDesignService
from app.services.surface_service import Point3D, SurfaceService, TINSurface, Triangle


@pytest.fixture
def w2_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = SessionLocal()
    db.add(Site(site_id="w2-site", name="Wave 2 Pit Site"))
    db.commit()
    try:
        yield db
    finally:
        db.close()


def _save_flat_topo(db, x0=-50.0, y0=-50.0, x1=150.0, y1=150.0, z=100.0, name="FlatTopo"):
    verts = [
        Point3D(x0, y0, z),
        Point3D(x1, y0, z),
        Point3D(x1, y1, z),
        Point3D(x0, y1, z),
    ]
    tris = [Triangle(0, 1, 2), Triangle(0, 2, 3)]
    tin = TINSurface(name=name, vertices=verts, triangles=tris, surface_type="terrain")
    if hasattr(tin, "_compute_bounds"):
        tin._compute_bounds()
    return SurfaceService(db).save_surface(tin, "w2-site", source_type="terrain")


def _save_sloping_topo(db, x0=0.0, y0=0.0, x1=200.0, y1=200.0, z0=100.0, slope_x=0.1):
    verts = [
        Point3D(x0, y0, z0 + slope_x * x0),
        Point3D(x1, y0, z0 + slope_x * x1),
        Point3D(x1, y1, z0 + slope_x * x1),
        Point3D(x0, y1, z0 + slope_x * x0),
    ]
    tris = [Triangle(0, 1, 2), Triangle(0, 2, 3)]
    tin = TINSurface(name="SlopingTopo", vertices=verts, triangles=tris, surface_type="terrain")
    if hasattr(tin, "_compute_bounds"):
        tin._compute_bounds()
    return SurfaceService(db).save_surface(tin, "w2-site", source_type="terrain")


def test_sec2_default_direction_is_down_and_never_above_flat_terrain(w2_db):
    """Exact Section 2.2 reproduction: default payload on flat z=100 terrain must NEVER reach 130m."""
    topo_id = _save_flat_topo(w2_db, x0=0.0, y0=0.0, x1=40.0, y1=40.0, z=100.0)
    pds = PitDesignService(w2_db)
    base = [[10, 10, 100], [20, 10, 100], [20, 20, 100], [10, 20, 100]]
    res = pds.project_pit_benches(
        site_id="w2-site",
        base_vertices=base,
        # direction omitted intentionally!
        num_benches=3,
        bench_height_m=10.0,
        batter_angle_deg=70.0,
        berm_width_m=6.0,
        clip_to_surface_id=topo_id,
    )
    assert res["direction"] == "down"
    assert res["pinched_out"] is True
    assert res["requested_benches"] == 3
    assert res["benches_projected"] == 1
    assert res["pit_depth_m"] == pytest.approx(10.0, abs=0.1)
    # Exact frustum volume for 10x10 -> 2.72x2.72 x 10m (10/3*(100+7.40+sqrt(740)) = 448.7 m3)
    w_top = 10.0
    dx_chk = 10.0 / math.tan(math.radians(70.0))
    w_bot = w_top - 2.0 * dx_chk
    expected_frustum = (10.0 / 3.0) * (w_top**2 + w_bot**2 + w_top * w_bot)
    assert res["excavation_volume_bcm"] == pytest.approx(expected_frustum, abs=0.5)
    audit = res["geometry_audit"]
    assert audit["max_z"] <= 100.0 + 1e-3
    assert audit["vertices_above_terrain"] == 0

    tin = SurfaceService(w2_db).load_surface(res["surface_id"])
    assert max(v.z for v in tin.vertices) <= 100.0 + 1e-3


def test_sec2_explicit_up_daylights_at_terrain_and_never_projects_air(w2_db):
    """Upward mode from a sub-surface toe must cap at terrain and stop at daylight."""
    topo_id = _save_flat_topo(w2_db, x0=-100.0, y0=-100.0, x1=200.0, y1=200.0, z=100.0)
    pds = PitDesignService(w2_db)
    # Toe at z=90 -> 1 bench reaches z=100 daylight; benches 2 and 3 must NOT climb to 110/120!
    base = [[20, 20, 90], [80, 20, 90], [80, 80, 90], [20, 80, 90]]
    res = pds.project_pit_benches(
        site_id="w2-site",
        base_vertices=base,
        direction="up",
        num_benches=3,
        bench_height_m=10.0,
        batter_angle_deg=70.0,
        berm_width_m=6.0,
        clip_to_surface_id=topo_id,
    )
    audit = res["geometry_audit"]
    assert audit["max_z"] <= 100.0 + 1e-3
    assert audit["vertices_above_terrain"] == 0
    assert audit["daylight_reached"] is True
    assert res["benches_projected"] == 1


def test_sec2_sloping_terrain_drapes_base_per_vertex(w2_db):
    """Flat Z polygon on sloping terrain drapes each vertex individually with zero vertices above terrain."""
    topo_id = _save_sloping_topo(w2_db, x0=0.0, y0=0.0, x1=200.0, y1=200.0, z0=100.0, slope_x=0.1)
    pds = PitDesignService(w2_db)
    base = [[40, 40, 100.0], [140, 40, 100.0], [140, 140, 100.0], [40, 140, 100.0]]
    res = pds.project_pit_benches(
        site_id="w2-site",
        base_vertices=base,
        direction="down",
        num_benches=2,
        bench_height_m=10.0,
        batter_angle_deg=70.0,
        berm_width_m=6.0,
        clip_to_surface_id=topo_id,
    )
    audit = res["geometry_audit"]
    assert audit["base_terrain_mismatch_m"] > 5.0
    assert audit["vertices_above_terrain"] == 0


def test_sec2_small_tin_clips_outside_triangles(w2_db):
    """Expanded upward ring exceeding terrain footprint must drop outside triangles (no air geometry)."""
    # Tiny terrain only covers [15..85] x [15..85] while upward bench expands beyond.
    topo_id = _save_flat_topo(w2_db, x0=15.0, y0=15.0, x1=85.0, y1=85.0, z=100.0)
    pds = PitDesignService(w2_db)
    base = [[20, 20, 80], [80, 20, 80], [80, 80, 80], [20, 80, 80]]
    res = pds.project_pit_benches(
        site_id="w2-site",
        base_vertices=base,
        direction="up",
        num_benches=3,
        bench_height_m=10.0,
        batter_angle_deg=60.0,
        berm_width_m=8.0,
        clip_to_surface_id=topo_id,
    )
    audit = res["geometry_audit"]
    assert audit["triangles_dropped_outside_terrain"] > 0
    assert audit["vertices_above_terrain"] == 0
    assert audit["max_z"] <= 100.0 + 1e-3


def test_s4_wide_downward_pit_exact_3_bench_berm_frustum_volume(w2_db):
    """3x10m downward benches on 100x100m square must match exact berm-stepped frustum volume."""
    pds = PitDesignService(w2_db)
    base = [[0, 0, 100], [100, 0, 100], [100, 100, 100], [0, 100, 100]]
    bh = 10.0
    batter = 70.0
    berm = 6.0
    dx = bh / math.tan(math.radians(batter))

    # Exact hand-computed square side lengths and frustum volumes:
    w0 = 100.0
    w1_toe = w0 - 2 * dx
    w1_crest = w1_toe - 2 * berm
    w2_toe = w1_crest - 2 * dx
    w2_crest = w2_toe - 2 * berm
    w3_toe = w2_crest - 2 * dx
    oracle_vol = (
        (bh / 3.0) * (w0**2 + w1_toe**2 + math.sqrt((w0**2) * (w1_toe**2)))
        + (bh / 3.0) * (w1_crest**2 + w2_toe**2 + math.sqrt((w1_crest**2) * (w2_toe**2)))
        + (bh / 3.0) * (w2_crest**2 + w3_toe**2 + math.sqrt((w2_crest**2) * (w3_toe**2)))
    )

    res = pds.project_pit_benches(
        site_id="w2-site",
        base_vertices=base,
        direction="down",
        num_benches=3,
        bench_height_m=bh,
        batter_angle_deg=batter,
        berm_width_m=berm,
    )
    assert res["benches_projected"] == 3
    assert res["pinched_out"] is False
    assert res["pit_depth_m"] == pytest.approx(30.0, abs=0.1)
    assert res["excavation_volume_bcm"] == pytest.approx(oracle_vol, abs=1.0)


def test_geo07_non_compliant_ramp_rejected_and_not_persisted(w2_db):
    """Impossible ramp geometry (tight radius vs wide truck ramp) must NOT emit HAUL_ROAD string."""
    pds = PitDesignService(w2_db)
    angles = np.linspace(0, 2 * math.pi, 37)[:-1]
    base_tight = [[round(12 * math.cos(a), 2), round(12 * math.sin(a), 2), 100.0] for a in angles]
    res = pds.project_pit_benches(
        site_id="w2-site",
        base_vertices=base_tight,
        direction="up",
        num_benches=3,
        bench_height_m=10.0,
        batter_angle_deg=70.0,
        berm_width_m=4.0,
        ramp_width_m=24.0,  # requires min turn radius >= 18m > ring radius 12m!
        ramp_gradient_pct=10.0,
    )
    audit = res["ramp_audit"]
    assert audit["turn_radius_compliant"] is False
    assert audit["emitted"] is False
    assert audit.get("rejection_reason")
    haul_rows = (
        w2_db.query(CADString)
        .filter(
            CADString.site_id == "w2-site",
            CADString.string_type == StringType.HAUL_ROAD.value,
        )
        .count()
    )
    assert haul_rows == 0


def test_invalid_direction_rejected(w2_db):
    pds = PitDesignService(w2_db)
    with pytest.raises(ValueError, match="Invalid projection direction"):
        pds.project_pit_benches(
            site_id="w2-site",
            base_vertices=[[0, 0, 100], [10, 0, 100], [10, 10, 100]],
            direction="sideways",
        )
