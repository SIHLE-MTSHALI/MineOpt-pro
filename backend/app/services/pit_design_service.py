"""
Open-Pit, Strip, Dump & Cross-Section Design Service (Phase 2).

Provides real 3D CAD engineering calculations:
1. Multi-bench open-pit shell projection (batter angle, catch berms, ramp widening) -> CADStrings + PIT_DESIGN TIN Surface
2. Polygon Strip/Block cutting (`Slice Bench`) -> clipped ActivityArea mining solids with volume, tonnes & interrogated grades
3. Waste dump lift projection with swell-adjusted capacity curve
4. Swath 2D Cross-Section slicing across DTMs, boreholes (lithology/assays), and 3D block models
"""

from __future__ import annotations

import math
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from shapely.geometry import Polygon as ShapelyPolygon, box as shapely_box
from sqlalchemy.orm import Session

from ..domain.models_block_model import Block
from ..domain.models_borehole import BoreholeCollar, BoreholeInterval
from ..domain.models_resource import Activity, ActivityArea, MaterialType
from ..domain.models_surface import CADString, StringType, Surface, SurfaceType
from .surface_service import Point3D, SurfaceService, TINSurface, Triangle


class PitDesignService:
    """Interactive 3D pit/strip/dump design and cross-section calculation engine."""

    def __init__(self, db: Session):
        self.db = db

    @staticmethod
    def _ensure_ccw_ring(coords: List[Tuple[float, float]]) -> List[Tuple[float, float]]:
        poly = ShapelyPolygon(coords)
        if not poly.is_valid:
            poly = poly.buffer(0)
        if poly.is_empty:
            raise ValueError("Polygon geometry is empty or self-intersecting")
        if hasattr(poly, "geoms"):
            poly = max(poly.geoms, key=lambda g: g.area)
        ext = list(poly.exterior.coords)[:-1]
        if not poly.exterior.is_ccw:
            ext.reverse()
        return [(float(x), float(y)) for x, y in ext]

    @staticmethod
    def _resample_ring(ring: List[Tuple[float, float]], target_n: int) -> List[Tuple[float, float]]:
        """Uniformly resample a closed 2D ring to `target_n` vertices for clean TIN stitching."""
        n = len(ring)
        if n == target_n:
            return ring
        cum = [0.0]
        for i in range(n):
            p0 = ring[i]
            p1 = ring[(i + 1) % n]
            cum.append(cum[-1] + math.hypot(p1[0] - p0[0], p1[1] - p0[1]))
        total = cum[-1] or 1.0
        out: List[Tuple[float, float]] = []
        for k in range(target_n):
            target_d = (k / target_n) * total
            seg = 0
            while seg < n - 1 and cum[seg + 1] < target_d:
                seg += 1
            d0, d1 = cum[seg], cum[seg + 1]
            t = (target_d - d0) / (d1 - d0) if d1 > d0 else 0.0
            p0, p1 = ring[seg], ring[(seg + 1) % n]
            out.append((p0[0] + t * (p1[0] - p0[0]), p0[1] + t * (p1[1] - p0[1])))
        return out

    @classmethod
    def _stitch_rings_to_tin(
        cls, rings_3d: List[List[Tuple[float, float, float]]], name: str, surface_type: str
    ) -> TINSurface:
        """Stitch concentric closed 3D bench/lift rings into a clean triangulated TIN."""
        if len(rings_3d) < 2:
            raise ValueError("At least two rings required to build pit/dump TIN")
        n_pts = max(24, max(len(r) for r in rings_3d))
        resampled: List[List[Tuple[float, float, float]]] = []
        for ring in rings_3d:
            z_avg = sum(p[2] for p in ring) / len(ring)
            r2d = cls._resample_ring([(p[0], p[1]) for p in ring], n_pts)
            resampled.append([(x, y, z_avg) for x, y in r2d])

        vertices: List[Point3D] = []
        triangles: List[Triangle] = []
        for r_idx, ring in enumerate(resampled):
            for vx, vy, vz in ring:
                vertices.append(Point3D(x=vx, y=vy, z=vz))

        for r_idx in range(len(resampled) - 1):
            base0 = r_idx * n_pts
            base1 = (r_idx + 1) * n_pts
            for k in range(n_pts):
                kn = (k + 1) % n_pts
                a, b = base0 + k, base0 + kn
                c, d = base1 + k, base1 + kn
                triangles.append(Triangle(i=a, j=b, k=d))
                triangles.append(Triangle(i=a, j=d, k=c))

        return TINSurface(
            name=name,
            vertices=vertices,
            triangles=triangles,
            surface_type=surface_type,
        )

    def project_pit_benches(
        self,
        site_id: str,
        base_vertices: List[List[float]],
        direction: str = "up",
        num_benches: int = 3,
        bench_height_m: float = 10.0,
        batter_angle_deg: float = 70.0,
        berm_width_m: float = 6.0,
        ramp_width_m: float = 0.0,
        name_prefix: str = "Pit",
    ) -> Dict[str, Any]:
        """Project multi-bench pit crest/toe CADStrings + PIT_DESIGN TIN surface from a base ring."""
        if len(base_vertices) < 3:
            raise ValueError("Base polygon requires at least 3 vertices")

        ring_2d = self._ensure_ccw_ring([(float(v[0]), float(v[1])) for v in base_vertices])
        base_z = float(sum(float(v[2]) if len(v) > 2 else 0.0 for v in base_vertices) / len(base_vertices))
        poly = ShapelyPolygon(ring_2d)

        angle_rad = math.radians(max(15.0, min(89.5, batter_angle_deg)))
        dx_face = bench_height_m / math.tan(angle_rad)
        sign = 1.0 if direction.lower() == "up" else -1.0
        z_sign = 1.0 if direction.lower() == "up" else -1.0

        rings_3d: List[List[Tuple[float, float, float]]] = []
        created_strings: List[CADString] = []

        # Base ring
        base_3d = [(x, y, base_z) for x, y in ring_2d]
        rings_3d.append(base_3d)
        base_str = CADString(
            site_id=site_id,
            name=f"{name_prefix}_B0_Base",
            layer=f"{name_prefix.upper()}_DESIGN",
            string_type=StringType.BENCH_TOE.value if z_sign > 0 else StringType.BENCH_CREST.value,
            vertex_data=[list(p) for p in base_3d],
            is_closed=True,
            elevation=base_z,
            color="#38bdf8",
        )
        self.db.add(base_str)
        created_strings.append(base_str)

        cur_poly = poly
        cur_z = base_z
        for b in range(1, num_benches + 1):
            # Face projection to crest/toe
            face_offset = sign * dx_face
            next_poly = cur_poly.buffer(face_offset, join_style=2, mitre_limit=5.0)
            if next_poly.is_empty:
                break
            if hasattr(next_poly, "geoms"):
                next_poly = max(next_poly.geoms, key=lambda g: g.area)
            cur_z = cur_z + z_sign * bench_height_m
            ext_face = list(next_poly.exterior.coords)[:-1]
            face_3d = [(float(x), float(y), cur_z) for x, y in ext_face]
            rings_3d.append(face_3d)

            st_face = CADString(
                site_id=site_id,
                name=f"{name_prefix}_B{b}_{'Crest' if z_sign > 0 else 'Toe'}",
                layer=f"{name_prefix.upper()}_DESIGN",
                string_type=StringType.BENCH_CREST.value if z_sign > 0 else StringType.BENCH_TOE.value,
                vertex_data=[list(p) for p in face_3d],
                is_closed=True,
                elevation=cur_z,
                color="#0ea5e9",
            )
            self.db.add(st_face)
            created_strings.append(st_face)

            # Catch berm (plus optional ramp slot width allowance)
            berm_step = berm_width_m + (ramp_width_m * 0.35 if (ramp_width_m > 0 and b % 2 == 1) else 0.0)
            if berm_step > 0 and b < num_benches:
                berm_poly = next_poly.buffer(sign * berm_step, join_style=2, mitre_limit=5.0)
                if not berm_poly.is_empty:
                    if hasattr(berm_poly, "geoms"):
                        berm_poly = max(berm_poly.geoms, key=lambda g: g.area)
                    ext_berm = list(berm_poly.exterior.coords)[:-1]
                    berm_3d = [(float(x), float(y), cur_z) for x, y in ext_berm]
                    rings_3d.append(berm_3d)
                    st_berm = CADString(
                        site_id=site_id,
                        name=f"{name_prefix}_B{b+1}_{'Toe' if z_sign > 0 else 'Crest'}",
                        layer=f"{name_prefix.upper()}_DESIGN",
                        string_type=StringType.BENCH_TOE.value if z_sign > 0 else StringType.BENCH_CREST.value,
                        vertex_data=[list(p) for p in berm_3d],
                        is_closed=True,
                        elevation=cur_z,
                        color="#7dd3fc",
                    )
                    self.db.add(st_berm)
                    created_strings.append(st_berm)
                    cur_poly = berm_poly
                    continue
            cur_poly = next_poly

        tin = self._stitch_rings_to_tin(
            rings_3d,
            name=f"{name_prefix}_PitShell_{num_benches}B",
            surface_type=SurfaceType.PIT_DESIGN.value,
        )
        surf_id = SurfaceService(self.db).save_surface(tin, site_id, source_type="pit_design")
        self.db.commit()

        return {
            "surface_id": surf_id,
            "surface_name": tin.name,
            "strings_created": len(created_strings),
            "benches_projected": num_benches,
            "triangle_count": tin.triangle_count,
            "string_ids": [s.string_id for s in created_strings],
        }

    def slice_polygon_into_blocks(
        self,
        site_id: str,
        boundary_vertices: List[List[float]],
        azimuth_deg: float = 0.0,
        strip_width_m: float = 40.0,
        block_length_m: float = 50.0,
        top_rl: float = 20.0,
        bottom_rl: float = 10.0,
        block_model_id: Optional[str] = None,
        material_type_id: Optional[str] = None,
        density_t_m3: float = 1.45,
        name_prefix: str = "Strip",
    ) -> Dict[str, Any]:
        """
        Clip a closed pit/panel polygon into oriented (strip_width × block_length) mining blocks,
        compute exact polygon volumes, interrogate grades from `block_model_id` if provided,
        and save schedulable `ActivityArea` entities.
        """
        if len(boundary_vertices) < 3:
            raise ValueError("Boundary polygon requires at least 3 vertices")
        bench_h = max(0.5, float(top_rl) - float(bottom_rl))
        mid_rl = 0.5 * (float(top_rl) + float(bottom_rl))

        pts_2d = [(float(v[0]), float(v[1])) for v in boundary_vertices]
        boundary_poly = ShapelyPolygon(pts_2d)
        if not boundary_poly.is_valid:
            boundary_poly = boundary_poly.buffer(0)
        if boundary_poly.is_empty:
            raise ValueError("Boundary polygon is empty")

        cx0, cy0 = boundary_poly.centroid.x, boundary_poly.centroid.y
        theta = math.radians(azimuth_deg)
        cos_t, sin_t = math.cos(theta), math.sin(theta)

        def _to_local(x: float, y: float) -> Tuple[float, float]:
            dx, dy = x - cx0, y - cy0
            return (dx * cos_t + dy * sin_t, -dx * sin_t + dy * cos_t)

        def _to_world(u: float, v: float) -> Tuple[float, float]:
            return (cx0 + u * cos_t - v * sin_t, cy0 + u * sin_t + v * cos_t)

        local_poly = ShapelyPolygon([_to_local(x, y) for x, y in list(boundary_poly.exterior.coords)[:-1]])
        if not local_poly.is_valid:
            local_poly = local_poly.buffer(0)

        min_u, min_v, max_u, max_v = local_poly.bounds

        # Ensure an Activity exists
        act = (
            self.db.query(Activity)
            .filter(Activity.site_id == site_id)
            .first()
        )
        if not act:
            act = Activity(site_id=site_id, name="Mining Excavation")
            self.db.add(act)
            self.db.flush()

        mat = None
        if material_type_id:
            mat = (
                self.db.query(MaterialType)
                .filter(MaterialType.material_type_id == material_type_id)
                .first()
            )
        if not mat:
            mat = (
                self.db.query(MaterialType)
                .filter(MaterialType.site_id == site_id)
                .first()
            )
        eff_density = float(mat.default_density or density_t_m3) if mat else float(density_t_m3)
        mat_id = mat.material_type_id if mat else None
        mat_name = mat.name if mat else "ROM Material"

        # Preload candidate blocks if interrogating grades
        bm_blocks: List[Block] = []
        if block_model_id:
            bm_blocks = (
                self.db.query(Block)
                .filter(
                    Block.model_id == block_model_id,
                    Block.centroid_z >= bottom_rl - 5.0,
                    Block.centroid_z <= top_rl + 5.0,
                )
                .all()
            )

        created_areas: List[ActivityArea] = []
        total_bcm = 0.0
        total_tonnes = 0.0

        nu = max(1, int(math.ceil((max_u - min_u) / max(strip_width_m, 1.0))))
        nv = max(1, int(math.ceil((max_v - min_v) / max(block_length_m, 1.0))))

        for iu in range(nu):
            u0 = min_u + iu * strip_width_m
            u1 = u0 + strip_width_m
            for iv in range(nv):
                v0 = min_v + iv * block_length_m
                v1 = v0 + block_length_m
                cell_local = shapely_box(u0, v0, u1, v1)
                clipped = local_poly.intersection(cell_local)
                if clipped.is_empty or clipped.area < 1.0:
                    continue

                polys = [clipped] if clipped.geom_type == "Polygon" else [g for g in getattr(clipped, "geoms", []) if g.geom_type == "Polygon"]
                for p_idx, lp in enumerate(polys):
                    if lp.area < 1.0:
                        continue
                    world_ring = [_to_world(u, v) for u, v in list(lp.exterior.coords)[:-1]]
                    world_poly = ShapelyPolygon(world_ring)
                    area_m2 = float(world_poly.area)
                    vol_bcm = area_m2 * bench_h
                    w_cx, w_cy = float(world_poly.centroid.x), float(world_poly.centroid.y)
                    wminx, wminy, wmaxx, wmaxy = world_poly.bounds

                    # Interrogate overlapping blocks for grade vector & density
                    q_accum: Dict[str, List[Tuple[float, float]]] = {}
                    dens_samples: List[float] = []
                    for blk in bm_blocks:
                        if wminx <= blk.centroid_x <= wmaxx and wminy <= blk.centroid_y <= wmaxy:
                            dens = float(blk.density or eff_density)
                            dens_samples.append(dens)
                            if isinstance(blk.quality_vector, dict):
                                for k, val in blk.quality_vector.items():
                                    if val is not None:
                                        q_accum.setdefault(k, []).append((float(val), dens))

                    block_density = sum(dens_samples) / len(dens_samples) if dens_samples else eff_density
                    tonnes = vol_bcm * block_density
                    qvec: Dict[str, float] = {}
                    for k, pairs in q_accum.items():
                        w_sum = sum(w for _, w in pairs) or 1.0
                        qvec[k] = round(sum(v * w for v, w in pairs) / w_sum, 3)

                    suffix = f"_{p_idx + 1}" if len(polys) > 1 else ""
                    area_name = f"{name_prefix}-S{iu + 1}-B{iv + 1}{suffix}"
                    area = ActivityArea(
                        site_id=site_id,
                        activity_id=act.activity_id,
                        name=area_name,
                        bench_level=f"RL {int(round(top_rl))}m",
                        elevation_rl=mid_rl,
                        geometry={
                            "polygon": [[round(x, 3), round(y, 3), round(mid_rl, 3)] for x, y in world_ring],
                            "position": [round(w_cx, 3), round(mid_rl, 3), round(w_cy, 3)],
                            "size": [round(max(1.0, wmaxx - wminx), 3), round(bench_h, 3), round(max(1.0, wmaxy - wminy), 3)],
                            "top_rl": top_rl,
                            "bottom_rl": bottom_rl,
                            "area_m2": round(area_m2, 2),
                            "volume_bcm": round(vol_bcm, 2),
                        },
                        slice_count=1,
                        slice_states=[
                            {
                                "slice_index": 0,
                                "status": "Available",
                                "tonnes": round(tonnes, 2),
                                "volume_bcm": round(vol_bcm, 2),
                                "material_type_id": mat_id,
                                "material_name": mat_name,
                                "quality_vector": qvec,
                            }
                        ],
                        priority=max(1, (nu - iu) * 10 + (nv - iv)),
                    )
                    self.db.add(area)
                    created_areas.append(area)
                    total_bcm += vol_bcm
                    total_tonnes += tonnes

        self.db.commit()
        return {
            "blocks_created": len(created_areas),
            "total_volume_bcm": round(total_bcm, 2),
            "total_tonnes": round(total_tonnes, 2),
            "area_ids": [a.area_id for a in created_areas],
        }

    def design_dump_lifts(
        self,
        site_id: str,
        toe_vertices: List[List[float]],
        num_lifts: int = 3,
        lift_height_m: float = 15.0,
        batter_angle_deg: float = 37.0,
        berm_width_m: float = 10.0,
        swell_factor: float = 1.25,
        name_prefix: str = "Dump",
    ) -> Dict[str, Any]:
        """Project upward waste dump lifts and calculate loose/bank capacity."""
        if len(toe_vertices) < 3:
            raise ValueError("Dump footprint requires at least 3 vertices")
        ring_2d = self._ensure_ccw_ring([(float(v[0]), float(v[1])) for v in toe_vertices])
        base_z = float(sum(float(v[2]) if len(v) > 2 else 0.0 for v in toe_vertices) / len(toe_vertices))
        cur_poly = ShapelyPolygon(ring_2d)

        angle_rad = math.radians(max(15.0, min(60.0, batter_angle_deg)))
        dx_face = lift_height_m / math.tan(angle_rad)

        rings_3d: List[List[Tuple[float, float, float]]] = [[(x, y, base_z) for x, y in ring_2d]]
        lifts_summary = []
        cum_loose_m3 = 0.0
        cur_z = base_z

        for l in range(1, num_lifts + 1):
            top_poly = cur_poly.buffer(-dx_face, join_style=2, mitre_limit=5.0)
            if top_poly.is_empty:
                break
            if hasattr(top_poly, "geoms"):
                top_poly = max(top_poly.geoms, key=lambda g: g.area)
            loose_m3 = 0.5 * (cur_poly.area + top_poly.area) * lift_height_m
            bank_m3 = loose_m3 / max(swell_factor, 1.0)
            cum_loose_m3 += loose_m3
            cur_z += lift_height_m

            ext_top = list(top_poly.exterior.coords)[:-1]
            top_3d = [(float(x), float(y), cur_z) for x, y in ext_top]
            rings_3d.append(top_3d)
            self.db.add(
                CADString(
                    site_id=site_id,
                    name=f"{name_prefix}_L{l}_Crest",
                    layer=f"{name_prefix.upper()}_DESIGN",
                    string_type=StringType.BENCH_CREST.value,
                    vertex_data=[list(p) for p in top_3d],
                    is_closed=True,
                    elevation=cur_z,
                    color="#a16207",
                )
            )
            lifts_summary.append(
                {
                    "lift": l,
                    "top_rl": round(cur_z, 2),
                    "loose_m3": round(loose_m3, 1),
                    "bank_m3": round(bank_m3, 1),
                    "cumulative_loose_m3": round(cum_loose_m3, 1),
                }
            )
            berm_poly = top_poly.buffer(-berm_width_m, join_style=2, mitre_limit=5.0)
            if berm_poly.is_empty:
                break
            if hasattr(berm_poly, "geoms"):
                berm_poly = max(berm_poly.geoms, key=lambda g: g.area)
            cur_poly = berm_poly
            if l < num_lifts:
                ext_b = list(berm_poly.exterior.coords)[:-1]
                rings_3d.append([(float(x), float(y), cur_z) for x, y in ext_b])

        tin = self._stitch_rings_to_tin(
            rings_3d,
            name=f"{name_prefix}_DumpShell_{len(lifts_summary)}L",
            surface_type=SurfaceType.DUMP_DESIGN.value,
        )
        surf_id = SurfaceService(self.db).save_surface(tin, site_id, source_type="dump_design")
        self.db.commit()
        return {
            "surface_id": surf_id,
            "lifts": lifts_summary,
            "total_loose_m3": round(cum_loose_m3, 1),
            "total_bank_m3": round(cum_loose_m3 / max(swell_factor, 1.0), 1),
        }

    def compute_section_slice(
        self,
        site_id: str,
        start: List[float],
        end: List[float],
        swath_width_m: float = 40.0,
        surface_ids: Optional[List[str]] = None,
        block_model_id: Optional[str] = None,
        samples_n: int = 80,
    ) -> Dict[str, Any]:
        """
        Compute a 2D geological & mine-design cross-section along segment `start -> end`
        with swath projection of boreholes, TIN surface profiles, mining blocks, and block model cells.
        """
        x0, y0 = float(start[0]), float(start[1])
        x1, y1 = float(end[0]), float(end[1])
        dx, dy = x1 - x0, y1 - y0
        length = math.hypot(dx, dy)
        if length < 1e-3:
            raise ValueError("Section line length must be > 0")
        ux, uy = dx / length, dy / length
        nx, ny = -uy, ux
        half_swath = max(1.0, float(swath_width_m) / 2.0)

        surf_svc = SurfaceService(self.db)
        q_surfs = self.db.query(Surface).filter(Surface.site_id == site_id)
        if surface_ids:
            q_surfs = q_surfs.filter(Surface.surface_id.in_(surface_ids))
        surfs_db = q_surfs.limit(8).all()

        surface_profiles = []
        z_values: List[float] = []
        for s_row in surfs_db:
            tin = surf_svc.load_surface(s_row.surface_id)
            if not tin:
                continue
            pts = []
            for k in range(samples_n + 1):
                ch = (k / samples_n) * length
                px, py = x0 + ux * ch, y0 + uy * ch
                z = surf_svc.query_elevation_at(tin, px, py)
                if z is not None:
                    pts.append({"chainage": round(ch, 2), "z": round(float(z), 2)})
                    z_values.append(float(z))
            if pts:
                surface_profiles.append(
                    {
                        "surface_id": s_row.surface_id,
                        "name": s_row.name,
                        "surface_type": s_row.surface_type,
                        "points": pts,
                    }
                )

        # Boreholes within swath
        collars = (
            self.db.query(BoreholeCollar)
            .filter(BoreholeCollar.site_id == site_id)
            .all()
        )
        bh_profiles = []
        cid_map = {}
        for c in collars:
            rel_x, rel_y = c.easting - x0, c.northing - y0
            ch = rel_x * ux + rel_y * uy
            perp = abs(rel_x * nx + rel_y * ny)
            if -half_swath <= ch <= length + half_swath and perp <= half_swath:
                cid_map[c.collar_id] = (c, ch, perp)

        if cid_map:
            intervals_db = (
                self.db.query(BoreholeInterval)
                .filter(BoreholeInterval.collar_id.in_(list(cid_map.keys())))
                .order_by(BoreholeInterval.from_depth)
                .all()
            )
            iv_by_cid: Dict[str, List[BoreholeInterval]] = {}
            for iv in intervals_db:
                iv_by_cid.setdefault(iv.collar_id, []).append(iv)

            for cid, (c, ch, perp) in sorted(cid_map.items(), key=lambda it: it[1][1]):
                td = float(c.total_depth or 40.0)
                top_z = float(c.elevation)
                bot_z = top_z - td
                z_values.extend([top_z, bot_z])
                ivs = []
                for iv in iv_by_cid.get(cid, []):
                    zf = top_z - iv.from_depth
                    zt = top_z - iv.to_depth
                    z_values.extend([zf, zt])
                    ivs.append(
                        {
                            "z_top": round(zf, 2),
                            "z_bottom": round(zt, 2),
                            "seam_name": iv.seam_name,
                            "lithology": iv.lithology_code,
                            "quality": iv.quality_vector or {},
                        }
                    )
                bh_profiles.append(
                    {
                        "collar_id": cid,
                        "hole_id": c.hole_id,
                        "chainage": round(ch, 2),
                        "offset_m": round(perp, 2),
                        "collar_z": round(top_z, 2),
                        "bottom_z": round(bot_z, 2),
                        "intervals": ivs,
                    }
                )

        # Mining block areas within swath
        areas = self.db.query(ActivityArea).filter(ActivityArea.site_id == site_id).all()
        area_rects = []
        for a in areas:
            g = a.geometry or {}
            pos = g.get("position")
            sz = g.get("size") or [20.0, 6.0, 20.0]
            if not isinstance(pos, list) or len(pos) < 3:
                continue
            ax, ay = float(pos[0]), float(pos[2])
            az = float(a.elevation_rl if a.elevation_rl is not None else pos[1])
            rel_x, rel_y = ax - x0, ay - y0
            ch = rel_x * ux + rel_y * uy
            perp = abs(rel_x * nx + rel_y * ny)
            hw = float(sz[0]) * 0.5
            hh = float(sz[1]) * 0.5
            if -half_swath <= ch <= length + half_swath and perp <= half_swath + hw:
                z_values.extend([az - hh, az + hh])
                area_rects.append(
                    {
                        "area_id": a.area_id,
                        "name": a.name,
                        "ch_min": round(ch - hw, 2),
                        "ch_max": round(ch + hw, 2),
                        "z_min": round(az - hh, 2),
                        "z_max": round(az + hh, 2),
                    }
                )

        # Block model cells within swath (capped cleanly for rendering)
        cell_rects = []
        if block_model_id:
            blks = self.db.query(Block).filter(Block.model_id == block_model_id).all()
            for blk in blks:
                rel_x, rel_y = blk.centroid_x - x0, blk.centroid_y - y0
                ch = rel_x * ux + rel_y * uy
                perp = abs(rel_x * nx + rel_y * ny)
                if 0.0 <= ch <= length and perp <= half_swath:
                    z_values.extend([blk.centroid_z - 2.5, blk.centroid_z + 2.5])
                    cell_rects.append(
                        {
                            "block_id": blk.block_id,
                            "chainage": round(ch, 2),
                            "z": round(blk.centroid_z, 2),
                            "value": blk.primary_value,
                            "quality": blk.quality_vector or {},
                        }
                    )

        z_min = min(z_values) - 5.0 if z_values else -20.0
        z_max = max(z_values) + 5.0 if z_values else 40.0
        return {
            "length_m": round(length, 2),
            "swath_width_m": swath_width_m,
            "z_min": round(z_min, 2),
            "z_max": round(z_max, 2),
            "surfaces": surface_profiles,
            "boreholes": bh_profiles,
            "mining_blocks": area_rects,
            "block_cells": cell_rects[:1500],
        }
