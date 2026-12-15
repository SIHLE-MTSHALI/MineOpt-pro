"""
Milestone 3 Verification Tests:
- True 3D Ordinary Kriging distinguishing vertically stacked benches/seams
- Coincident & empty sample safety in experimental variogram
- BlockModelService.create_activity_areas_from_blocks ORM & weighted quality integration
- SurfaceHistoryService.compare_surfaces real TIN volume integration
"""

from datetime import datetime, timezone
import os
import sys

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from app.database import Base
from app.domain.models_block_model import Block, BlockModelDefinition
from app.domain.models_core import Site
from app.domain.models_resource import Activity, ActivityArea
from app.domain.models_surface import Surface
from app.services.block_model_service import BlockModelService
from app.services.kriging_service import KrigingService, SamplePoint, VariogramModel, VariogramParams
from app.services.surface_history_service import SurfaceHistoryService


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine)
    db = SessionLocal()
    yield db
    db.close()
    engine.dispose()


def test_3d_kriging_distinguishes_vertical_benches():
    """3D OrdinaryKriging3D must separate upper bench (z=200) vs lower bench (z=100) grades."""
    svc = KrigingService()
    samples = [
        # Lower bench z=100, Ash ~ 10%
        SamplePoint(0, 0, 100, 10.0),
        SamplePoint(100, 0, 100, 10.5),
        SamplePoint(0, 100, 100, 9.5),
        SamplePoint(100, 100, 100, 10.0),
        # Upper bench z=200, Ash ~ 25%
        SamplePoint(0, 0, 200, 25.0),
        SamplePoint(100, 0, 200, 25.5),
        SamplePoint(0, 100, 200, 24.5),
        SamplePoint(100, 100, 200, 25.0),
    ]
    params = VariogramParams(
        model=VariogramModel.SPHERICAL, nugget=0.1, sill=60.0, range=250.0
    )
    estimates = svc.ordinary_kriging(
        samples=samples,
        target_points=[(50.0, 50.0, 100.0), (50.0, 50.0, 200.0)],
        variogram_params=params,
    )
    assert len(estimates) == 2
    assert estimates[0].estimation_method == "ordinary_kriging_3d"
    assert estimates[0].estimated_value < 13.0
    assert estimates[1].estimated_value > 22.0


def test_variogram_handles_coincident_and_empty_samples():
    """Coincident sample locations or <2 samples must not raise ZeroDivisionError."""
    svc = KrigingService()
    empty_v = svc.calculate_experimental_variogram([])
    assert len(empty_v.lags) == 15

    coincident = [SamplePoint(10.0, 20.0, 100.0, 14.0), SamplePoint(10.0, 20.0, 100.0, 15.0)]
    coin_v = svc.calculate_experimental_variogram(coincident)
    assert all(p == 0 for p in coin_v.pair_counts)


def test_block_model_creates_valid_activity_areas_with_weighted_quality(db_session):
    """create_activity_areas_from_blocks creates valid ActivityArea rows and links blocks."""
    site = Site(site_id="site-m3", name="Geology Test Site")
    act = Activity(site_id="site-m3", name="Coal Mining")
    db_session.add_all([site, act])
    db_session.flush()

    bm = BlockModelDefinition(
        model_id="bm-1",
        site_id="site-m3",
        name="Test Seam Model",
        origin_x=0.0,
        origin_y=0.0,
        origin_z=100.0,
        block_size_x=20.0,
        block_size_y=20.0,
        block_size_z=5.0,
        count_x=2,
        count_y=1,
        count_z=1,
    )
    db_session.add(bm)
    db_session.flush()

    b1 = Block(
        model_id="bm-1",
        i=0, j=0, k=0,
        centroid_x=10.0, centroid_y=10.0, centroid_z=102.5,
        tonnes=1000.0,
        primary_field="CV",
        primary_value=24.0,
        quality_vector={"Ash": 12.0},
        is_mineable=True,
    )
    b2 = Block(
        model_id="bm-1",
        i=1, j=0, k=0,
        centroid_x=30.0, centroid_y=10.0, centroid_z=102.5,
        tonnes=3000.0,
        primary_field="CV",
        primary_value=28.0,
        quality_vector={"Ash": 8.0},
        is_mineable=True,
    )
    db_session.add_all([b1, b2])
    db_session.commit()

    svc = BlockModelService(db_session)
    area_ids = svc.create_activity_areas_from_blocks(
        model_id="bm-1", min_value=20.0, activity_type="Coal Mining", seam_name="SeamA"
    )
    assert len(area_ids) == 1

    area = db_session.query(ActivityArea).filter_by(area_id=area_ids[0]).first()
    assert area is not None
    assert area.activity_id == act.activity_id
    assert area.elevation_rl == pytest.approx(102.5)
    assert area.slice_states[0]["quantity"] == pytest.approx(4000.0)
    # Weighted CV: (1000*24 + 3000*28) / 4000 = 27.0; Ash: (1000*12 + 3000*8) / 4000 = 9.0
    assert area.slice_states[0]["quality_vector"]["CV"] == pytest.approx(27.0)
    assert area.slice_states[0]["quality_vector"]["Ash"] == pytest.approx(9.0)

    db_session.refresh(b1)
    assert b1.linked_activity_area_id == area.area_id


def test_surface_history_compare_surfaces_computes_real_tin_volume(db_session):
    """compare_surfaces integrates real TIN geometry instead of hardcoded 10000m2 fallback."""
    site = Site(site_id="site-surf", name="Surface Test Site")
    db_session.add(site)
    db_session.flush()

    surf = Surface(
        surface_id="surf-1",
        site_id="site-surf",
        name="Pit Topo",
        surface_type="terrain",
        vertex_count=4,
        triangle_count=2,
        vertex_data=[[0, 0, 100], [100, 0, 100], [100, 100, 100], [0, 100, 100]],
        triangle_data=[[0, 1, 2], [0, 2, 3]],
    )
    db_session.add(surf)
    db_session.commit()

    hist = SurfaceHistoryService(db_session)
    base_v = hist.create_version(
        surface_id="surf-1",
        version_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
        version_name="Original Topo",
        geometry_data={
            "vertices": [[0, 0, 100], [100, 0, 100], [100, 100, 100], [0, 100, 100]],
            "triangles": [[0, 1, 2], [0, 2, 3]],
        },
    )
    excav_v = hist.create_version(
        surface_id="surf-1",
        version_date=datetime(2026, 2, 1, tzinfo=timezone.utc),
        version_name="Excavated -5m",
        geometry_data={
            "vertices": [[0, 0, 95], [100, 0, 95], [100, 100, 95], [0, 100, 95]],
            "triangles": [[0, 1, 2], [0, 2, 3]],
        },
    )

    comp = hist.compare_surfaces(
        base_version_id=base_v.version_id,
        compare_version_id=excav_v.version_id,
        grid_spacing_m=10.0,
    )
    # 100m x 100m slab excavated by 5m = 50,000 BCM cut
    assert comp.cut_volume_bcm == pytest.approx(50000.0, rel=1e-3)
    assert comp.fill_volume_bcm == pytest.approx(0.0)
    assert comp.max_cut_m == pytest.approx(5.0)
    assert comp.comparison_area_m2 == pytest.approx(10000.0)
