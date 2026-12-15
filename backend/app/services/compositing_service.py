"""
Drillhole Compositing Service (Phase 3).

Supports:
1. Stratigraphic Seam-Interval Compositing (thickness × RD mass-weighted coal qualities)
2. Fixed-Length Bench Compositing (e.g., 5m regular benches along 3D minimum-curvature trace)
3. Top-Cut / Outlier Capping per quality field
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple
import numpy as np
from sqlalchemy.orm import Session

from ..domain.models_borehole import Borehole3DTrace, BoreholeCollar, BoreholeInterval


def interpolate_point_on_trace(
    collar: BoreholeCollar,
    traces: List[Borehole3DTrace],
    depth_m: float,
) -> Tuple[float, float, float]:
    """Interpolate 3D (easting, northing, elevation) along a minimum-curvature borehole trace."""
    if not traces:
        return (float(collar.easting), float(collar.northing), float(collar.elevation) - depth_m)
    if depth_m <= traces[0].depth:
        t0 = traces[0]
        return (float(t0.easting), float(t0.northing), float(t0.elevation))
    for i in range(len(traces) - 1):
        t0, t1 = traces[i], traces[i + 1]
        if t0.depth <= depth_m <= t1.depth:
            span = (t1.depth - t0.depth) or 1.0
            f = (depth_m - t0.depth) / span
            return (
                float(t0.easting + f * (t1.easting - t0.easting)),
                float(t0.northing + f * (t1.northing - t0.northing)),
                float(t0.elevation + f * (t1.elevation - t0.elevation)),
            )
    tl = traces[-1]
    extra = depth_m - tl.depth
    return (float(tl.easting), float(tl.northing), float(tl.elevation) - extra)


class CompositingService:
    """Computes mass-weighted or length-weighted 3D borehole composites."""

    def __init__(self, db: Session):
        self.db = db

    def composite_boreholes(
        self,
        site_id: str,
        mode: str = "seam",
        seam_name: Optional[str] = None,
        composite_length_m: float = 5.0,
        quality_fields: Optional[List[str]] = None,
        density_field: str = "RD",
        default_density: float = 1.45,
        top_cuts: Optional[Dict[str, float]] = None,
    ) -> Dict[str, Any]:
        """Produce composited 3D sample points for seam modeling or block kriging."""
        collars = (
            self.db.query(BoreholeCollar)
            .filter(BoreholeCollar.site_id == site_id)
            .all()
        )
        if not collars:
            return {"mode": mode, "count": 0, "composites": []}

        cid_map = {c.collar_id: c for c in collars}
        cids = list(cid_map.keys())

        traces_all = (
            self.db.query(Borehole3DTrace)
            .filter(Borehole3DTrace.collar_id.in_(cids))
            .order_by(Borehole3DTrace.collar_id, Borehole3DTrace.sequence)
            .all()
        )
        traces_by_cid: Dict[str, List[Borehole3DTrace]] = {}
        for tr in traces_all:
            traces_by_cid.setdefault(tr.collar_id, []).append(tr)

        intervals_all = (
            self.db.query(BoreholeInterval)
            .filter(BoreholeInterval.collar_id.in_(cids))
            .order_by(BoreholeInterval.collar_id, BoreholeInterval.from_depth)
            .all()
        )
        ivs_by_cid: Dict[str, List[BoreholeInterval]] = {}
        for iv in intervals_all:
            ivs_by_cid.setdefault(iv.collar_id, []).append(iv)

        composites: List[Dict[str, Any]] = []
        mode_low = (mode or "seam").lower().strip()
        cuts = top_cuts or {}

        for cid, collar in cid_map.items():
            ivs = ivs_by_cid.get(cid, [])
            if not ivs:
                continue
            tr_list = traces_by_cid.get(cid, [])

            if mode_low == "seam":
                grouped: Dict[str, List[BoreholeInterval]] = {}
                for iv in ivs:
                    sname = iv.seam_name or iv.lithology_code
                    if not sname:
                        continue
                    if seam_name and sname.lower() != seam_name.lower():
                        continue
                    grouped.setdefault(sname, []).append(iv)

                for sname, s_ivs in grouped.items():
                    from_d = min(x.from_depth for x in s_ivs)
                    to_d = max(x.to_depth for x in s_ivs)
                    mid_d = 0.5 * (from_d + to_d)
                    ex, ny, rl = interpolate_point_on_trace(collar, tr_list, mid_d)

                    q_accum: Dict[str, Tuple[float, float]] = {}
                    total_thick = 0.0
                    for x in s_ivs:
                        thk = max(0.01, float(x.to_depth - x.from_depth))
                        total_thick += thk
                        qvec = x.quality_vector or {}
                        rd = float(qvec.get(density_field) or default_density)
                        mass_w = thk * rd
                        for k, val in qvec.items():
                            if quality_fields and k not in quality_fields:
                                continue
                            if val is None:
                                continue
                            v = float(val)
                            if k in cuts and v > cuts[k]:
                                v = float(cuts[k])
                            prev_num, prev_den = q_accum.get(k, (0.0, 0.0))
                            q_accum[k] = (prev_num + v * mass_w, prev_den + mass_w)

                    q_out = {
                        k: round(num / den, 4) for k, (num, den) in q_accum.items() if den > 0
                    }
                    composites.append(
                        {
                            "collar_id": cid,
                            "hole_id": collar.hole_id,
                            "seam_name": sname,
                            "from_depth": round(from_d, 3),
                            "to_depth": round(to_d, 3),
                            "thickness": round(total_thick, 3),
                            "x": round(ex, 3),
                            "y": round(ny, 3),
                            "z": round(rl, 3),
                            "quality_vector": q_out,
                        }
                    )
            else:
                comp_len = max(0.5, float(composite_length_m))
                max_d = max(x.to_depth for x in ivs)
                min_d = min(x.from_depth for x in ivs)
                cur = min_d
                while cur < max_d - 1e-4:
                    nxt = min(max_d, cur + comp_len)
                    q_accum: Dict[str, Tuple[float, float]] = {}
                    overlap_tot = 0.0
                    for x in ivs:
                        ov = min(nxt, x.to_depth) - max(cur, x.from_depth)
                        if ov <= 1e-4:
                            continue
                        overlap_tot += ov
                        qvec = x.quality_vector or {}
                        rd = float(qvec.get(density_field) or default_density)
                        w = ov * rd
                        for k, val in qvec.items():
                            if quality_fields and k not in quality_fields:
                                continue
                            if val is None:
                                continue
                            v = float(val)
                            if k in cuts and v > cuts[k]:
                                v = float(cuts[k])
                            prev_num, prev_den = q_accum.get(k, (0.0, 0.0))
                            q_accum[k] = (prev_num + v * w, prev_den + w)
                    if overlap_tot > 0:
                        mid_d = 0.5 * (cur + nxt)
                        ex, ny, rl = interpolate_point_on_trace(collar, tr_list, mid_d)
                        q_out = {
                            k: round(num / den, 4) for k, (num, den) in q_accum.items() if den > 0
                        }
                        composites.append(
                            {
                                "collar_id": cid,
                                "hole_id": collar.hole_id,
                                "seam_name": seam_name,
                                "from_depth": round(cur, 3),
                                "to_depth": round(nxt, 3),
                                "thickness": round(overlap_tot, 3),
                                "x": round(ex, 3),
                                "y": round(ny, 3),
                                "z": round(rl, 3),
                                "quality_vector": q_out,
                            }
                        )
                    cur = nxt

        return {
            "mode": mode_low,
            "count": len(composites),
            "composites": composites,
        }
