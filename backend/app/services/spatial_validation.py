"""Shared spatial coordinate magnitude, finiteness, and grid-budget validators (SEC-9-01).

Bounds all mine-grid, UTM, and projected coordinates safely inside IEEE-754 float64
arithmetic range so derived cross products, shoelace areas, distances, and volumes
can never overflow to ``inf`` or persist corrupt database rows.
"""

from __future__ import annotations

import math
from typing import Any, Iterable, Sequence

# 1e8 m covers all Earth projected coordinates (~4e7 m circumference) with wide headroom,
# while guaranteeing (dx^2 + dy^2 + dz^2) <= 1.2e17 << 1.8e308 (float64 max).
MAX_COORD_ABS: float = 1.0e8
MAX_DERIVED_MAGNITUDE: float = 1.0e20
MAX_VOLUME_GRID_CELLS: int = 2_000_000


def validate_coord_finite_bounded(
    val: Any,
    label: str = "coordinate",
    max_abs: float = MAX_COORD_ABS,
) -> float:
    """Validate that a numeric coordinate is finite and within ``[-max_abs, max_abs]``."""
    if isinstance(val, bool):
        raise ValueError(f"{label} must be a finite number, not boolean")
    try:
        fv = float(val)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{label} must be a finite number") from exc
    if not math.isfinite(fv):
        raise ValueError(f"{label} must be finite, got {val!r}")
    if abs(fv) > max_abs:
        raise ValueError(
            f"{label} magnitude ({fv:.3e}) exceeds safe spatial bound (±{max_abs:.0e} m)"
        )
    return fv


def validate_finite_positive(
    val: Any,
    label: str = "value",
    max_abs: float = MAX_COORD_ABS,
) -> float:
    """Validate a strictly positive, finite, bounded scalar (e.g., block size, grid spacing)."""
    fv = validate_coord_finite_bounded(val, label=label, max_abs=max_abs)
    if fv <= 0.0:
        raise ValueError(f"{label} must be strictly positive, got {fv}")
    return fv


def validate_finite_derived(
    val: Any,
    label: str = "derived metric",
    max_abs: float = MAX_DERIVED_MAGNITUDE,
) -> float:
    """Validate that a computed area, length, or volume is finite and within safe bounds."""
    if isinstance(val, bool):
        raise ValueError(f"{label} must be numeric")
    try:
        fv = float(val)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{label} overflowed or is non-numeric") from exc
    if not math.isfinite(fv):
        raise ValueError(f"{label} must be finite, got {val!r}")
    if abs(fv) > max_abs:
        raise ValueError(
            f"{label} ({fv:.3e}) exceeds safe numerical bound ({max_abs:.0e})"
        )
    return fv


def validate_vertices_bounded(
    vertices: Iterable[Sequence[Any]],
    label: str = "vertex",
    max_abs: float = MAX_COORD_ABS,
) -> None:
    """Validate an iterable of 2D or 3D coordinate sequences."""
    for idx, pt in enumerate(vertices):
        if pt is None or len(pt) < 2:
            raise ValueError(f"{label} {idx + 1} must contain at least X and Y coordinates")
        validate_coord_finite_bounded(pt[0], f"{label} {idx + 1} X", max_abs=max_abs)
        validate_coord_finite_bounded(pt[1], f"{label} {idx + 1} Y", max_abs=max_abs)
        if len(pt) > 2 and pt[2] is not None:
            validate_coord_finite_bounded(pt[2], f"{label} {idx + 1} Z", max_abs=max_abs)


def validate_grid_cell_budget(
    min_x: float,
    max_x: float,
    min_y: float,
    max_y: float,
    grid_spacing: float,
    max_cells: int = MAX_VOLUME_GRID_CELLS,
) -> tuple[int, int]:
    """Validate that a 2D regular grid stays within ``max_cells`` and return ``(nx, ny)``."""
    step = validate_finite_positive(grid_spacing, label="grid_spacing")
    span_x = validate_finite_derived(max(0.0, float(max_x) - float(min_x)), label="grid span X")
    span_y = validate_finite_derived(max(0.0, float(max_y) - float(min_y)), label="grid span Y")
    # Pre-division check prevents OverflowError when step is tiny (e.g. 1e-308)
    if span_x > max_cells * step or span_y > max_cells * step:
        raise ValueError(
            f"Requested grid exceeds safe limit of {max_cells:,} cells for grid_spacing={step}. "
            "Increase grid_spacing or clip boundary."
        )
    nx = int(span_x / step) + 1
    ny = int(span_y / step) + 1
    if nx <= 0 or ny <= 0 or nx * ny > max_cells:
        raise ValueError(
            f"Requested grid ({nx} x {ny} = {nx * ny:,} cells) exceeds safe limit of {max_cells:,} cells. "
            "Increase grid_spacing or clip boundary."
        )
    return nx, ny
