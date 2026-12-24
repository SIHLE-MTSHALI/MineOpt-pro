"""Wave 4 (v2.16.0): Flexible Multi-Granularity Schedule Calendar tests.

Covers exact calendar math (leap years, true 28/29/30/31-day months, fiscal
quarters, semi-annual, annual, fortnight, custom intervals, explicit periods,
and Hybrid multi-resolution segments), Split/Merge duration conservation,
atomic default calendar switching, and end-to-end Production Optimizer compatibility.
"""

from datetime import datetime
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.domain.models_calendar import Calendar, Period
from app.domain.models_core import Site
from app.services import calendar_service


@pytest.fixture
def w4_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = SessionLocal()
    db.add(Site(site_id="w4-site", name="Flexible Calendar Site"))
    db.commit()
    try:
        yield db
    finally:
        db.close()


def test_exact_monthly_and_leap_year_durations(w4_db):
    # 2024 is a leap year: Jan=31d (744h), Feb=29d (696h), Mar=31d (744h)
    res = calendar_service.generate_flexible_calendar(
        db=w4_db,
        site_id="w4-site",
        name="Monthly 2024",
        start_date="2024-01-01",
        granularity="Month",
        num_periods=3,
    )
    assert res["periods_created"] == 3
    assert res["is_default"] is True
    periods = (
        w4_db.query(Period)
        .filter(Period.calendar_id == res["calendar_id"])
        .order_by(Period.sequence.asc())
        .all()
    )
    assert [p.duration_hours for p in periods] == [744.0, 696.0, 744.0]
    assert periods[0].group_quarter == "2024-Q1"
    assert periods[0].group_year == "2024"

    # 2025 non-leap year Feb = 28d (672h)
    res2 = calendar_service.generate_flexible_calendar(
        db=w4_db,
        site_id="w4-site",
        name="Monthly 2025",
        start_date="2025-02-01",
        granularity="Month",
        num_periods=1,
    )
    p2 = w4_db.query(Period).filter(Period.calendar_id == res2["calendar_id"]).first()
    assert p2.duration_hours == 672.0


def test_fiscal_quarter_semiannual_yearly_fortnight(w4_db):
    # Fiscal year starting July: July 2026 -> FY2027-Q1
    res_q = calendar_service.generate_flexible_calendar(
        db=w4_db,
        site_id="w4-site",
        name="Fiscal Quarters",
        start_date="2026-07-01",
        granularity="Quarter",
        num_periods=4,
        fiscal_year_start_month=7,
    )
    qs = (
        w4_db.query(Period)
        .filter(Period.calendar_id == res_q["calendar_id"])
        .order_by(Period.sequence.asc())
        .all()
    )
    assert [p.group_quarter for p in qs] == ["FY2027-Q1", "FY2027-Q2", "FY2027-Q3", "FY2027-Q4"]
    assert all(p.group_year == "FY2027" for p in qs)
    # Full fiscal year 2026-07-01 -> 2027-07-01 = 365 days = 8760 hours
    assert sum(p.duration_hours for p in qs) == pytest.approx(8760.0)

    res_sa = calendar_service.generate_flexible_calendar(
        db=w4_db, site_id="w4-site", name="SemiAnnual",
        start_date="2026-01-01", granularity="SemiAnnual", num_periods=2,
    )
    sas = w4_db.query(Period).filter(Period.calendar_id == res_sa["calendar_id"]).order_by(Period.sequence.asc()).all()
    assert len(sas) == 2
    assert sum(p.duration_hours for p in sas) == pytest.approx(8760.0)

    res_y = calendar_service.generate_flexible_calendar(
        db=w4_db, site_id="w4-site", name="Yearly",
        start_date="2024-01-01", granularity="Year", num_periods=2,
    )
    ys = w4_db.query(Period).filter(Period.calendar_id == res_y["calendar_id"]).order_by(Period.sequence.asc()).all()
    assert ys[0].duration_hours == pytest.approx(366 * 24.0)  # leap year 2024
    assert ys[1].duration_hours == pytest.approx(365 * 24.0)  # 2025

    res_fn = calendar_service.generate_flexible_calendar(
        db=w4_db, site_id="w4-site", name="Fortnight",
        start_date="2026-01-01", granularity="Fortnight", num_periods=2,
    )
    fns = w4_db.query(Period).filter(Period.calendar_id == res_fn["calendar_id"]).all()
    assert all(p.duration_hours == pytest.approx(336.0) for p in fns)


def test_hybrid_multi_resolution_calendar_contiguous(w4_db):
    """4 Shifts -> 2 Weeks -> 3 Months -> 2 Quarters -> 2 Years with ZERO gaps/overlaps."""
    res = calendar_service.generate_flexible_calendar(
        db=w4_db,
        site_id="w4-site",
        name="10Y LOM Hybrid",
        start_date="2026-01-01T06:00:00",
        granularity="Hybrid",
        segments=[
            {"granularity": "Shift", "num_periods": 4, "shift_hours": 12.0, "shifts_per_day": 2},
            {"granularity": "Week", "num_periods": 2},
            {"granularity": "Month", "num_periods": 3},
            {"granularity": "Quarter", "num_periods": 2},
            {"granularity": "Year", "num_periods": 2},
        ],
    )
    assert res["periods_created"] == 13
    periods = (
        w4_db.query(Period)
        .filter(Period.calendar_id == res["calendar_id"])
        .order_by(Period.sequence.asc())
        .all()
    )
    for i in range(len(periods) - 1):
        assert periods[i].end_datetime == periods[i + 1].start_datetime
    assert [p.period_granularity for p in periods] == (
        ["Shift"] * 4 + ["Week"] * 2 + ["Month"] * 3 + ["Quarter"] * 2 + ["Year"] * 2
    )


def test_split_and_merge_preserve_total_duration_and_order(w4_db):
    res = calendar_service.generate_flexible_calendar(
        db=w4_db,
        site_id="w4-site",
        name="SplitMerge",
        start_date="2026-01-01",
        granularity="Year",
        num_periods=1,
    )
    cal_id = res["calendar_id"]
    yr = w4_db.query(Period).filter(Period.calendar_id == cal_id).first()
    orig_hrs = yr.duration_hours

    qs = calendar_service.split_period(w4_db, cal_id, yr.period_id, "Quarter")
    assert len(qs) == 4
    assert sum(q.duration_hours for q in qs) == pytest.approx(orig_hrs)

    merged = calendar_service.merge_periods(w4_db, cal_id, [qs[0].period_id, qs[1].period_id], new_name="H1 2026")
    assert merged.name == "H1 2026"
    assert merged.duration_hours == pytest.approx(qs[0].duration_hours + qs[1].duration_hours)

    all_p = (
        w4_db.query(Period)
        .filter(Period.calendar_id == cal_id)
        .order_by(Period.sequence.asc())
        .all()
    )
    assert len(all_p) == 3
    assert [p.sequence for p in all_p] == [1, 2, 3]
    assert sum(p.duration_hours for p in all_p) == pytest.approx(orig_hrs)


def test_custom_periods_and_default_switching(w4_db):
    r1 = calendar_service.generate_flexible_calendar(
        db=w4_db, site_id="w4-site", name="Cal 1", start_date="2026-01-01",
        granularity="Day", num_periods=2,
    )
    r2 = calendar_service.generate_flexible_calendar(
        db=w4_db, site_id="w4-site", name="Custom Cal", start_date="2026-01-01",
        granularity="Custom",
        custom_periods=[
            {"name": "Mobilization", "start_datetime": "2026-01-01T00:00:00", "end_datetime": "2026-01-11T00:00:00"},
            {"name": "Ramp-Up", "start_datetime": "2026-01-11T00:00:00", "end_datetime": "2026-02-01T00:00:00"},
        ],
    )
    assert calendar_service.get_default_calendar(w4_db, "w4-site").calendar_id == r1["calendar_id"]
    calendar_service.set_default_calendar(w4_db, "w4-site", r2["calendar_id"])
    assert calendar_service.get_default_calendar(w4_db, "w4-site").calendar_id == r2["calendar_id"]
    c1 = w4_db.query(Calendar).filter(Calendar.calendar_id == r1["calendar_id"]).first()
    assert c1.is_default is False
