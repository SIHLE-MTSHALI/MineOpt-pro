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

from scipy.spatial import Delaunay
from shapely.geometry import Point as ShapelyPoint, Polygon as ShapelyPolygon, box as shapely_box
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
    def _largest_polygon(geom: Any) -> Optional[ShapelyPolygon]:
        """Safely extract the largest valid Polygon from a Polygon/MultiPolygon/GeometryCollection."""
        if geom is None or geom.is_empty:
            return None
        if geom.geom_type == "Polygon":
            return geom if geom.area > 1e-9 else None
        if hasattr(geom, "geoms"):
            polys: List[ShapelyPolygon] = []
            for sub in geom.geoms:
                p = PitDesignService._largest_polygon(sub)
                if p is not None:
                    polys.append(p)
            return max(polys, key=lambda g: g.area) if polys else None
        return None

    @staticmethod
    def _ensure_ccw_ring(coords: List[Tuple[float, float]]) -> List[Tuple[float, float]]:
        poly = ShapelyPolygon(coords)
        if not poly.is_valid:
            poly = poly.buffer(0)
        poly = PitDesignService._largest_polygon(poly)
        if poly is None or poly.is_empty:
            raise ValueError("Polygon geometry is empty or self-intersecting")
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

    @staticmethod
    def _resample_ring_3d(
        ring: List[Tuple[float, float, float]], target_n: int
    ) -> List[Tuple[float, float, float]]:
        """Uniformly resample a closed 3D ring preserving per-vertex elevation."""
        n = len(ring)
        if n == target_n:
            return ring
        cum = [0.0]
        for i in range(n):
            p0 = ring[i]
            p1 = ring[(i + 1) % n]
            cum.append(cum[-1] + math.hypot(p1[0] - p0[0], p1[1] - p0[1]))
        total = cum[-1] or 1.0
        out: List[Tuple[float, float, float]] = []
        for k in range(target_n):
            target_d = (k / target_n) * total
            seg = 0
            while seg < n - 1 and cum[seg + 1] < target_d:
                seg += 1
            d0, d1 = cum[seg], cum[seg + 1]
            t = (target_d - d0) / (d1 - d0) if d1 > d0 else 0.0
            p0, p1 = ring[seg], ring[(seg + 1) % n]
            out.append((
                p0[0] + t * (p1[0] - p0[0]),
                p0[1] + t * (p1[1] - p0[1]),
                p0[2] + t * (p1[2] - p0[2]),
            ))
        return out

    @classmethod
    def _align_ring_start(
        cls,
        ref_ring: List[Tuple[float, float, float]],
        ring: List[Tuple[float, float, float]],
    ) -> List[Tuple[float, float, float]]:
        """Rotate closed ring so vertex 0 is closest to ref_ring[0] (prevents wall twist)."""
        if not ref_ring or not ring:
            return ring
        rx, ry = ref_ring[0][0], ref_ring[0][1]
        best_i = min(
            range(len(ring)),
            key=lambda i: (ring[i][0] - rx) ** 2 + (ring[i][1] - ry) ** 2,
        )
        return ring[best_i:] + ring[:best_i]

    @staticmethod
    def _arc_length_fractions(ring: List[Tuple[float, float, float]]) -> List[float]:
        """Return cumulative normalized [0, 1) arc-length fraction for each ring vertex."""
        n = len(ring)
        if n <= 1:
            return [0.0] * n
        cum = [0.0]
        for i in range(n):
            p0 = ring[i]
            p1 = ring[(i + 1) % n]
            cum.append(cum[-1] + math.hypot(p1[0] - p0[0], p1[1] - p0[1]))
        total = cum[-1] or 1.0
        return [c / total for c in cum[:-1]]

    @staticmethod
    def _eval_ring_at_fracs(
        ring: List[Tuple[float, float, float]],
        fracs: List[float],
    ) -> List[Tuple[float, float, float]]:
        """Evaluate closed 3D ring at exact fractional arc lengths (preserving original vertices)."""
        n = len(ring)
        if n == 0:
            return []
        cum = [0.0]
        for i in range(n):
            p0 = ring[i]
            p1 = ring[(i + 1) % n]
            cum.append(cum[-1] + math.hypot(p1[0] - p0[0], p1[1] - p0[1]))
        total = cum[-1] or 1.0
        out: List[Tuple[float, float, float]] = []
        for f_val in fracs:
            target_d = (f_val % 1.0) * total
            # Snap directly to existing corner vertex when within tolerance.
            snapped = False
            for idx_v in range(n):
                if abs(cum[idx_v] - target_d) <= 1e-6 * total:
                    out.append(ring[idx_v])
                    snapped = True
                    break
            if snapped:
                continue
            seg = 0
            while seg < n - 1 and cum[seg + 1] < target_d:
                seg += 1
            d0, d1 = cum[seg], cum[seg + 1]
            t = (target_d - d0) / (d1 - d0) if d1 > d0 else 0.0
            p0, p1 = ring[seg], ring[(seg + 1) % n]
            out.append((
                p0[0] + t * (p1[0] - p0[0]),
                p0[1] + t * (p1[1] - p0[1]),
                p0[2] + t * (p1[2] - p0[2]),
            ))
        return out

    @staticmethod
    def _ring_signed_area_2d(ring: List[Tuple[float, float, float]]) -> float:
        """Return signed 2D shoelace area (positive = CCW in XY)."""
        n = len(ring)
        if n < 3:
            return 0.0
        area2 = 0.0
        for i in range(n):
            x0, y0 = ring[i][0], ring[i][1]
            x1, y1 = ring[(i + 1) % n][0], ring[(i + 1) % n][1]
            area2 += x0 * y1 - x1 * y0
        return 0.5 * area2

    @staticmethod
    def _point_in_triangle_2d(
        px: float,
        py: float,
        ax: float,
        ay: float,
        bx: float,
        by: float,
        cx: float,
        cy: float,
    ) -> bool:
        """Return True if point (px, py) lies inside or on CCW triangle (a, b, c)."""
        eps = 1e-10
        d1 = (bx - ax) * (py - ay) - (by - ay) * (px - ax)
        d2 = (cx - bx) * (py - by) - (cy - by) * (px - bx)
        d3 = (ax - cx) * (py - cy) - (ay - cy) * (px - cx)
        return d1 >= -eps and d2 >= -eps and d3 >= -eps

    @classmethod
    def _triangulate_polygon_2d(
        cls,
        pts_2d: List[Tuple[float, float]],
    ) -> List[Tuple[int, int, int]]:
        """Ear-clip a simple convex or concave 2D polygon into CCW vertex-index triples (H-05)."""
        n = len(pts_2d)
        if n < 3:
            return []
        if n == 3:
            return [(0, 1, 2)]

        # Work on a CCW index list without mutating caller indices.
        area2 = sum(
            pts_2d[i][0] * pts_2d[(i + 1) % n][1] - pts_2d[(i + 1) % n][0] * pts_2d[i][1]
            for i in range(n)
        )
        indices = list(range(n))
        if area2 < 0:
            indices.reverse()

        tris: List[Tuple[int, int, int]] = []
        guard = 0
        max_iter = n * n + 10
        while len(indices) > 3 and guard < max_iter:
            guard += 1
            m = len(indices)
            clipped = False
            for pos in range(m):
                i_prev = indices[(pos - 1) % m]
                i_curr = indices[pos]
                i_next = indices[(pos + 1) % m]
                ax, ay = pts_2d[i_prev]
                bx, by = pts_2d[i_curr]
                cx, cy = pts_2d[i_next]
                cross = (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)
                if cross <= 1e-10:
                    continue
                if any(
                    cls._point_in_triangle_2d(pts_2d[idx][0], pts_2d[idx][1], ax, ay, bx, by, cx, cy)
                    for idx in indices
                    if idx not in (i_prev, i_curr, i_next)
                ):
                    continue
                tris.append((i_prev, i_curr, i_next))
                del indices[pos]
                clipped = True
                break
            if not clipped:
                # Near-collinear/degenerate polygon fallback: strip remaining vertices in order.
                for k in range(1, len(indices) - 1):
                    tris.append((indices[0], indices[k], indices[k + 1]))
                indices = []
                break
        if len(indices) == 3:
            tris.append((indices[0], indices[1], indices[2]))
        return tris

    @staticmethod
    def _audit_tin_winding(
        tin: TINSurface,
        floor_cap_triangle_indices: Optional[List[int]] = None,
        wall_triangle_count: int = 0,
        wall_triangle_indices: Optional[List[int]] = None,
        cap_outward_down: bool = False,
        expected_cap_area_m2: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Audit triangle degeneracy, cap normals/coverage, open edges, and wall winding."""
        verts = tin.vertices
        tris = tin.triangles
        degenerate = 0
        undirected_edge_counts: Dict[Tuple[int, int], int] = {}
        for tri in tris:
            a, b, c = verts[tri.i], verts[tri.j], verts[tri.k]
            ux, uy, uz = b.x - a.x, b.y - a.y, b.z - a.z
            vx, vy, vz = c.x - a.x, c.y - a.y, c.z - a.z
            nx = uy * vz - uz * vy
            ny = uz * vx - ux * vz
            nz = ux * vy - uy * vx
            if (nx * nx + ny * ny + nz * nz) <= 1e-16:
                degenerate += 1
            for u, v in ((tri.i, tri.j), (tri.j, tri.k), (tri.k, tri.i)):
                ek = (u, v) if u < v else (v, u)
                undirected_edge_counts[ek] = undirected_edge_counts.get(ek, 0) + 1

        open_edge_count = sum(1 for cnt in undirected_edge_counts.values() if cnt == 1)
        non_manifold_edge_count = sum(1 for cnt in undirected_edge_counts.values() if cnt > 2)

        floor_cap_upward_normals_ok = True
        cap_area_m2 = 0.0
        if floor_cap_triangle_indices:
            for ti in floor_cap_triangle_indices:
                tri = tris[ti]
                a, b, c = verts[tri.i], verts[tri.j], verts[tri.k]
                nz = (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x)
                cap_area_m2 += 0.5 * abs(nz)
                if cap_outward_down:
                    if nz >= 0.0:
                        floor_cap_upward_normals_ok = False
                else:
                    if nz <= 0.0:
                        floor_cap_upward_normals_ok = False

        # Consistent manifold wall winding: no directed half-edge (u -> v) used twice in wall faces.
        directed_edges = set()
        consistent_wall_winding = True
        w_indices = (
            wall_triangle_indices
            if wall_triangle_indices is not None
            else list(range(min(len(tris), wall_triangle_count) if wall_triangle_count > 0 else len(tris)))
        )
        for ti in w_indices:
            tri = tris[ti]
            for u, v in ((tri.i, tri.j), (tri.j, tri.k), (tri.k, tri.i)):
                if (u, v) in directed_edges:
                    consistent_wall_winding = False
                    break
                directed_edges.add((u, v))
            if not consistent_wall_winding:
                break

        cap_missing_area_m2 = None
        if expected_cap_area_m2 is not None and math.isfinite(float(expected_cap_area_m2)):
            cap_missing_area_m2 = round(max(0.0, float(expected_cap_area_m2) - cap_area_m2), 4)

        return {
            "degenerate_triangles": degenerate,
            "floor_cap_upward_normals_ok": floor_cap_upward_normals_ok,
            "cap_normals_consistent_ok": floor_cap_upward_normals_ok,
            "cap_expected_normal_dir": "down" if cap_outward_down else "up",
            "consistent_wall_winding": consistent_wall_winding,
            "open_edge_count": open_edge_count,
            "non_manifold_edge_count": non_manifold_edge_count,
            "cap_area_m2": round(cap_area_m2, 3),
            "expected_cap_area_m2": round(float(expected_cap_area_m2), 3) if expected_cap_area_m2 is not None else None,
            "cap_missing_area_m2": cap_missing_area_m2,
        }

    @classmethod
    def _tessellate_floor_terrain_conforming(
        cls,
        ring_3d: List[Tuple[float, float, float]],
        query_z_fn: Optional[Any] = None,
        terrain_verts_2d: Optional[List[Tuple[float, float]]] = None,
    ) -> Tuple[List[Tuple[float, float, float]], List[Tuple[int, int, int]]]:
        """Build a watertight constrained Delaunay (CDT) floor cap (GEO-7-01).

        Guarantees zero missing area on arbitrary concave (L/U/notched) polygons by
        starting from ``shapely.constrained_delaunay_triangles`` and refining interior
        triangles via watertight 1-to-3 barycentric splits for terrain/Steiner vertices.
        """
        ring_2d = [(float(p[0]), float(p[1])) for p in ring_3d]
        n_ring = len(ring_2d)
        if n_ring < 3:
            return [], cls._triangulate_polygon_2d(ring_2d)

        poly = ShapelyPolygon(ring_2d)
        if not poly.is_valid:
            poly = poly.buffer(0)
        if poly.is_empty or poly.area <= 1e-6:
            return [], cls._triangulate_polygon_2d(ring_2d)

        from shapely import constrained_delaunay_triangles
        from shapely.prepared import prep

        # Map ring XY -> original ring vertex index (exact match)
        def _xy_key(px: float, py: float) -> Tuple[int, int]:
            return (int(round(px * 1000.0)), int(round(py * 1000.0)))

        xy_to_idx: Dict[Tuple[int, int], int] = {}
        for idx, (rx, ry) in enumerate(ring_2d):
            xy_to_idx.setdefault(_xy_key(rx, ry), idx)

        extra_verts: List[Tuple[float, float, float]] = []
        all_2d: List[Tuple[float, float]] = list(ring_2d)
        floor_z_ref = float(sum(p[2] for p in ring_3d) / n_ring)

        def _get_or_add_vert(px: float, py: float, vz: Optional[float] = None) -> int:
            k = _xy_key(px, py)
            existing = xy_to_idx.get(k)
            if existing is not None:
                return existing
            if vz is None:
                tz = query_z_fn(px, py) if query_z_fn is not None else None
                vz = min(floor_z_ref, float(tz)) if tz is not None else floor_z_ref
            idx = len(all_2d)
            all_2d.append((px, py))
            extra_verts.append((px, py, vz))
            xy_to_idx[k] = idx
            return idx

        # 1. Exact constrained Delaunay triangulation of the outline (zero bridge/gap errors!)
        pp = prep(poly)
        cap_tris: List[Tuple[int, int, int]] = []
        try:
            cdt_geom = constrained_delaunay_triangles(poly)
            sub_geoms = list(getattr(cdt_geom, "geoms", [cdt_geom]))
            for sub in sub_geoms:
                if sub.is_empty or sub.geom_type != "Polygon" or sub.area <= 1e-10:
                    continue
                if not pp.covers(sub.representative_point()):
                    continue
                coords = list(sub.exterior.coords)[:-1]
                if len(coords) < 3:
                    continue
                # Match exact ring indices (snap within 1e-2m to prevent 0.5mm rounding dupes)
                tri_idxs: List[int] = []
                for cx, cy in coords[:3]:
                    cx_f, cy_f = float(cx), float(cy)
                    k = _xy_key(cx_f, cy_f)
                    idx = xy_to_idx.get(k)
                    if idx is None:
                        best_d = 1e-2
                        best_i = None
                        for ri, (rx, ry) in enumerate(ring_2d):
                            d = math.hypot(cx_f - rx, cy_f - ry)
                            if d < best_d:
                                best_d = d
                                best_i = ri
                        idx = best_i if best_i is not None else _get_or_add_vert(cx_f, cy_f)
                    tri_idxs.append(idx)
                i0, i1, i2 = tri_idxs
                if len({i0, i1, i2}) == 3:
                    cap_tris.append((i0, i1, i2))
        except Exception:
            cap_tris = []

        if not cap_tris:
            return [], cls._triangulate_polygon_2d(ring_2d)

        if query_z_fn is None:
            return extra_verts, cap_tris

        # 2. Watertight 1-to-3 refinement for strictly interior terrain vertices (preserves all edges!)
        min_x, min_y, max_x, max_y = poly.bounds
        seen_interior = set(xy_to_idx.keys())
        candidates: List[Tuple[float, float]] = []
        if terrain_verts_2d:
            for tx, ty in terrain_verts_2d:
                if min_x < tx < max_x and min_y < ty < max_y:
                    candidates.append((float(tx), float(ty)))

        def _strictly_inside_tri(px: float, py: float, a: Tuple[float, float], b: Tuple[float, float], c: Tuple[float, float]) -> bool:
            denom = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
            if abs(denom) <= 1e-12:
                return False
            w0 = ((b[1] - c[1]) * (px - c[0]) + (c[0] - b[0]) * (py - c[1])) / denom
            w1 = ((c[1] - a[1]) * (px - c[0]) + (a[0] - c[0]) * (py - c[1])) / denom
            w2 = 1.0 - w0 - w1
            return w0 > 1e-3 and w1 > 1e-3 and w2 > 1e-3

        for px, py in candidates:
            k = _xy_key(px, py)
            if k in seen_interior:
                continue
            if not pp.contains(ShapelyPoint(px, py)):
                continue
            for ti, (i0, i1, i2) in enumerate(cap_tris):
                if _strictly_inside_tri(px, py, all_2d[i0], all_2d[i1], all_2d[i2]):
                    tz = query_z_fn(px, py)
                    vz = min(floor_z_ref, float(tz)) if tz is not None else floor_z_ref
                    iv = len(all_2d)
                    all_2d.append((px, py))
                    extra_verts.append((px, py, vz))
                    xy_to_idx[k] = iv
                    seen_interior.add(k)
                    cap_tris[ti] = (i0, i1, iv)
                    cap_tris.append((i1, i2, iv))
                    cap_tris.append((i2, i0, iv))
                    break

        return extra_verts, cap_tris

    @classmethod
    def _stitch_rings_to_tin(
        cls,
        rings_3d: List[List[Tuple[float, float, float]]],
        name: str,
        surface_type: str,
        cap_base: bool = False,
        cap_floor_ring: bool = False,
        subdivide_max_segments: Optional[int] = None,
        query_z_fn: Optional[Any] = None,
        terrain_verts_2d: Optional[List[Tuple[float, float]]] = None,
        cap_outward_down: bool = False,
    ) -> TINSurface:
        """Stitch concentric closed 3D bench/lift rings into a corner-preserving TIN (H-05)."""
        if len(rings_3d) < 2:
            raise ValueError("At least two rings required to build pit/dump TIN")

        norm_rings: List[List[Tuple[float, float, float]]] = []
        for idx_r, ring in enumerate(rings_3d):
            r3d = [(float(p[0]), float(p[1]), float(p[2]) if len(p) > 2 else 0.0) for p in ring]
            if cls._ring_signed_area_2d(r3d) < 0.0:
                r3d.reverse()
            if idx_r > 0:
                r3d = cls._align_ring_start(norm_rings[-1], r3d)
            norm_rings.append(r3d)

        # Preserve exact breakpoint corners: keep direct 1:1 pairing when all rings have
        # identical vertex count; otherwise merge exact arc-length corner fractions across rings.
        counts = {len(r) for r in norm_rings}
        if len(counts) == 1:
            if subdivide_max_segments and len(norm_rings[0]) < subdivide_max_segments:
                n_orig = len(norm_rings[0])
                n_sub = max(2, int(math.ceil(subdivide_max_segments / n_orig)))
                aligned_rings = []
                for r in norm_rings:
                    sub_r: List[Tuple[float, float, float]] = []
                    for idx_v in range(n_orig):
                        p0 = r[idx_v]
                        p1 = r[(idx_v + 1) % n_orig]
                        for s_i in range(n_sub):
                            t = s_i / float(n_sub)
                            sub_r.append((
                                p0[0] + t * (p1[0] - p0[0]),
                                p0[1] + t * (p1[1] - p0[1]),
                                p0[2] + t * (p1[2] - p0[2]),
                            ))
                    aligned_rings.append(sub_r)
            else:
                aligned_rings = norm_rings
        else:
            raw_fracs: List[float] = []
            for r in norm_rings:
                raw_fracs.extend(cls._arc_length_fractions(r))
            raw_fracs.sort()
            merged_fracs: List[float] = []
            for fv in raw_fracs:
                if not merged_fracs or abs(fv - merged_fracs[-1]) > 1e-4:
                    merged_fracs.append(fv)
            if len(merged_fracs) < 3:
                merged_fracs = [i / 3.0 for i in range(3)]
            aligned_rings = [cls._eval_ring_at_fracs(r, merged_fracs) for r in norm_rings]

        n_pts = len(aligned_rings[0])
        vertices: List[Point3D] = []
        triangles: List[Triangle] = []
        for ring in aligned_rings:
            for vx, vy, vz in ring:
                vertices.append(Point3D(x=vx, y=vy, z=vz))

        for r_idx in range(len(aligned_rings) - 1):
            base0 = r_idx * n_pts
            base1 = (r_idx + 1) * n_pts
            for k in range(n_pts):
                kn = (k + 1) % n_pts
                a, b = base0 + k, base0 + kn
                c, d = base1 + k, base1 + kn
                triangles.append(Triangle(i=a, j=b, k=d))
                triangles.append(Triangle(i=a, j=d, k=c))

        # Only cap ring 0 when explicitly requested (e.g., upward dump base), NEVER a downward crest!
        # Use terrain-conforming interior Steiner Delaunay when query_z_fn is supplied (SIX-05),
        # otherwise 2D ear-clipping for concave simple polygons, guaranteeing positive upward normals.
        wall_tri_count = len(triangles)
        expected_cap_area_m2: Optional[float] = None
        if cap_base and aligned_rings:
            base_ring = aligned_rings[0]
            try:
                _bp = ShapelyPolygon([(p[0], p[1]) for p in base_ring])
                expected_cap_area_m2 = float((_bp if _bp.is_valid else _bp.buffer(0)).area)
            except Exception:
                expected_cap_area_m2 = None
            extra_v, cap_tris = cls._tessellate_floor_terrain_conforming(
                base_ring, query_z_fn=query_z_fn, terrain_verts_2d=terrain_verts_2d
            )
            extra_off = len(vertices)
            for vx, vy, vz in extra_v:
                vertices.append(Point3D(x=vx, y=vy, z=vz))

            def _map_b(idx: int) -> int:
                return idx if idx < n_pts else extra_off + (idx - n_pts)

            for i0, i1, i2 in cap_tris:
                gi0, gi1, gi2 = _map_b(i0), _map_b(i1), _map_b(i2)
                p0, p1, p2 = vertices[gi0], vertices[gi1], vertices[gi2]
                nz = (p1.x - p0.x) * (p2.y - p0.y) - (p1.y - p0.y) * (p2.x - p0.x)
                # Orient upward-dump base cap outward (-Z) when requested (GEO-7-02)
                if (cap_outward_down and nz > 0.0) or (not cap_outward_down and nz < 0.0):
                    gi1, gi2 = gi2, gi1
                triangles.append(Triangle(i=gi0, j=gi1, k=gi2))
        elif cap_floor_ring and aligned_rings:
            floor_ring = aligned_rings[-1]
            try:
                _fp = ShapelyPolygon([(p[0], p[1]) for p in floor_ring])
                expected_cap_area_m2 = float((_fp if _fp.is_valid else _fp.buffer(0)).area)
            except Exception:
                expected_cap_area_m2 = None
            base_off = (len(aligned_rings) - 1) * n_pts
            extra_v, cap_tris = cls._tessellate_floor_terrain_conforming(
                floor_ring, query_z_fn=query_z_fn, terrain_verts_2d=terrain_verts_2d
            )
            extra_off = len(vertices)
            for vx, vy, vz in extra_v:
                vertices.append(Point3D(x=vx, y=vy, z=vz))

            def _map_f(idx: int) -> int:
                return (base_off + idx) if idx < n_pts else extra_off + (idx - n_pts)

            for i0, i1, i2 in cap_tris:
                gi0, gi1, gi2 = _map_f(i0), _map_f(i1), _map_f(i2)
                p0, p1, p2 = vertices[gi0], vertices[gi1], vertices[gi2]
                nz = (p1.x - p0.x) * (p2.y - p0.y) - (p1.y - p0.y) * (p2.x - p0.x)
                if nz < 0.0:
                    gi1, gi2 = gi2, gi1
                triangles.append(Triangle(i=gi0, j=gi1, k=gi2))

        tin_out = TINSurface(
            name=name,
            vertices=vertices,
            triangles=triangles,
            surface_type=surface_type,
        )
        # Track exact pre-cap wall vs cap face tags across downstream clipping/refinement (GEO-7-02)
        tin_out._tri_is_cap = [ti >= wall_tri_count for ti in range(len(triangles))]
        tin_out._cap_outward_down = bool(cap_base and cap_outward_down)
        tin_out._expected_cap_area_m2 = expected_cap_area_m2
        return tin_out

    @staticmethod
    def _subdivide_ring_preserve_corners(
        ring: List[Tuple[float, float]],
        max_seg_len: float = 15.0,
    ) -> List[Tuple[float, float]]:
        """Subdivide long polygon edges while keeping every original corner vertex exact."""
        out: List[Tuple[float, float]] = []
        n = len(ring)
        for i in range(n):
            p0 = ring[i]
            p1 = ring[(i + 1) % n]
            seg_len = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
            n_sub = max(1, int(math.ceil(seg_len / max(1.0, max_seg_len))))
            for s in range(n_sub):
                t = s / float(n_sub)
                out.append((p0[0] + t * (p1[0] - p0[0]), p0[1] + t * (p1[1] - p0[1])))
        return out

    def carve_pit_into_surface(
        self,
        site_id: str,
        base_surface_id: str,
        pit_surface_id: str,
        outer_ring_2d: Optional[List[List[float]]] = None,
        name: str = "Excavated Mine Topography",
        outer_boundary_geom: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """Conformal CDT carve of a polygonal/MultiPolygon open-pit daylight opening out of base Topography DTM (GEO-8-04)."""
        from shapely import constrained_delaunay_triangles
        from shapely.geometry import LineString as _LS
        from shapely.prepared import prep as _prep
        from shapely.strtree import STRtree as _STRtree
        from .spatial_validation import validate_vertices_bounded

        surf_svc = SurfaceService(self.db)
        topo_tin = surf_svc.load_surface(base_surface_id)
        pit_tin = surf_svc.load_surface(pit_surface_id)
        if not topo_tin or not pit_tin:
            raise ValueError("Both base_surface_id and pit_surface_id must exist")

        if outer_boundary_geom is not None:
            outer_poly = outer_boundary_geom if outer_boundary_geom.is_valid else outer_boundary_geom.buffer(0)
            if outer_poly is None or outer_poly.is_empty or outer_poly.area <= 1e-9:
                raise ValueError("Carving boundary geometry is empty or invalid")
        elif outer_ring_2d and len(outer_ring_2d) >= 3:
            validate_vertices_bounded(outer_ring_2d, label="carve boundary vertex")
            ring = self._ensure_ccw_ring([(float(v[0]), float(v[1])) for v in outer_ring_2d])
            outer_poly = ShapelyPolygon(ring)
            if not outer_poly.is_valid:
                outer_poly = outer_poly.buffer(0)
        else:
            pit_pts = [(v.x, v.y) for v in pit_tin.vertices]
            if len(pit_pts) < 3:
                raise ValueError("Pit surface has insufficient vertices for carving")
            outer_poly = ShapelyPolygon(pit_pts).convex_hull
            if not outer_poly.is_valid:
                outer_poly = outer_poly.buffer(0)

        if outer_poly is None or outer_poly.is_empty or outer_poly.area <= 1e-9:
            raise ValueError("Carving boundary polygon is empty or invalid")

        # Preserve full Polygon (with holes) / MultiPolygon geometry instead of truncating to largest lobe
        outer_prep = _prep(outer_poly)

        # Build canonical 3D vertex emitter (1mm snap)
        out_verts: List[Point3D] = []
        v_cache: Dict[Tuple[int, int, int], int] = {}
        out_tris: List[Triangle] = []

        def _emit_v(x: float, y: float, z: float) -> int:
            key = (int(round(x * 1000.0)), int(round(y * 1000.0)), int(round(z * 1000.0)))
            idx = v_cache.get(key)
            if idx is None:
                idx = len(out_verts)
                # Store canonical snapped coordinates to match bucket key exactly (M3)
                out_verts.append(Point3D(x=key[0] / 1000.0, y=key[1] / 1000.0, z=key[2] / 1000.0))
                v_cache[key] = idx
            return idx

        def _emit_tri(i0: int, i1: int, i2: int) -> None:
            if i0 == i1 or i1 == i2 or i2 == i0:
                return
            v0, v1, v2 = out_verts[i0], out_verts[i1], out_verts[i2]
            # Check post-snap 2D winding (Low #6): prevent inverted or degenerate XY slivers
            cross2 = (v1.x - v0.x) * (v2.y - v0.y) - (v1.y - v0.y) * (v2.x - v0.x)
            if abs(cross2) <= 1e-8:
                return
            if cross2 < 0.0:
                i1, i2 = i2, i1
                v1, v2 = v2, v1
            abx, aby, abz = v1.x - v0.x, v1.y - v0.y, v1.z - v0.z
            acx, acy, acz = v2.x - v0.x, v2.y - v0.y, v2.z - v0.z
            cx = aby * acz - abz * acy
            cy = abz * acx - abx * acz
            cz = abx * acy - aby * acx
            if 0.5 * math.sqrt(cx * cx + cy * cy + cz * cz) <= 1e-8:
                return
            out_tris.append(Triangle(i=i0, j=i1, k=i2))

        def _bary_z(px: float, py: float, a: Point3D, b: Point3D, c: Point3D) -> float:
            denom = (b.y - c.y) * (a.x - c.x) + (c.x - b.x) * (a.y - c.y)
            if abs(denom) <= 1e-12:
                return (a.z + b.z + c.z) / 3.0
            w0 = ((b.y - c.y) * (px - c.x) + (c.x - b.x) * (py - c.y)) / denom
            w1 = ((c.y - a.y) * (px - c.x) + (a.x - c.x) * (py - c.y)) / denom
            w2 = 1.0 - w0 - w1
            return w0 * a.z + w1 * b.z + w2 * c.z

        def _extract_polys(geom: Any) -> List[ShapelyPolygon]:
            if geom is None or geom.is_empty:
                return []
            if geom.geom_type == "Polygon":
                return [geom] if geom.area > 1e-6 else []
            if hasattr(geom, "geoms"):
                res: List[ShapelyPolygon] = []
                for g in geom.geoms:
                    res.extend(_extract_polys(g))
                return res
            return []

        # Collect intersecting terrain triangles via STRtree and compute exact remainders
        src_verts = topo_tin.vertices
        n_src_v = len(src_verts)
        src_tris = [
            t for t in topo_tin.triangles
            if 0 <= t.i < n_src_v and 0 <= t.j < n_src_v and 0 <= t.k < n_src_v
        ]
        # Preserve exact source Z from referenced valid triangles only (Round-3 M1, Round-4 Low A)
        src_v_z: Dict[Tuple[int, int], float] = {}
        src_v_ambig: set = set()
        for t in src_tris:
            for sv in (src_verts[t.i], src_verts[t.j], src_verts[t.k]):
                sk = (int(round(sv.x * 1000.0)), int(round(sv.y * 1000.0)))
                if sk in src_v_ambig:
                    continue
                if sk in src_v_z and abs(src_v_z[sk] - sv.z) > 1e-6:
                    src_v_ambig.add(sk)
                    src_v_z.pop(sk, None)
                else:
                    src_v_z[sk] = float(sv.z)

        def _terrain_z(px: float, py: float, a: Point3D, b: Point3D, c: Point3D) -> float:
            sk = (int(round(px * 1000.0)), int(round(py * 1000.0)))
            exact = src_v_z.get(sk)
            return exact if exact is not None else _bary_z(px, py, a, b, c)
        tri_polys = [
            ShapelyPolygon([
                (src_verts[t.i].x, src_verts[t.i].y),
                (src_verts[t.j].x, src_verts[t.j].y),
                (src_verts[t.k].x, src_verts[t.k].y),
            ])
            for t in src_tris
        ]
        tri_tree = _STRtree(tri_polys) if tri_polys else None
        hit_idxs = {int(i) for i in tri_tree.query(outer_poly)} if tri_tree is not None else set()

        # Pass 1: collect remainder polygons for hit triangles and all split points on shared edges
        rem_entries: List[Tuple[int, ShapelyPolygon]] = []
        split_pts_2d: List[Tuple[float, float]] = []
        split_seen: set = set()

        def _add_split(px: float, py: float) -> Tuple[float, float]:
            kx, ky = int(round(px * 1000.0)), int(round(py * 1000.0))
            sx, sy = kx / 1000.0, ky / 1000.0
            if (kx, ky) not in split_seen:
                split_seen.add((kx, ky))
                split_pts_2d.append((sx, sy))
            return (sx, sy)

        def _snap_poly(pg: ShapelyPolygon) -> List[ShapelyPolygon]:
            ext = [_add_split(float(x), float(y)) for x, y in list(pg.exterior.coords)[:-1]]
            if len(ext) < 3:
                return []
            ext.append(ext[0])
            holes = []
            for h in pg.interiors:
                hc = [_add_split(float(x), float(y)) for x, y in list(h.coords)[:-1]]
                if len(hc) >= 3:
                    hc.append(hc[0])
                    holes.append(hc)
            sp = ShapelyPolygon(ext, holes)
            if not sp.is_valid:
                sp = sp.buffer(0)
            return _extract_polys(sp)

        for ti in hit_idxs:
            tpg = tri_polys[ti]
            if not outer_prep.intersects(tpg):
                continue
            rem = tpg.difference(outer_poly)
            for pg in _extract_polys(rem):
                # Snap remainder polygons to canonical 1 mm grid in Pass 1 (Medium #3)
                for spg in _snap_poly(pg):
                    rem_entries.append((ti, spg))

        split_tree = _STRtree([ShapelyPoint(p) for p in split_pts_2d]) if split_pts_2d else None

        def _subdivide_ring(coords: List[Tuple[float, float]]) -> List[Tuple[float, float]]:
            if split_tree is None or len(coords) < 2:
                return coords
            snapped = [_add_split(float(p[0]), float(p[1])) for p in coords[:-1]]
            dedup: List[Tuple[float, float]] = []
            for p in snapped:
                if not dedup or p != dedup[-1]:
                    dedup.append(p)
            if len(dedup) >= 2 and dedup[0] == dedup[-1]:
                dedup.pop()
            if len(dedup) < 3:
                return []
            out_r: List[Tuple[float, float]] = []
            n = len(dedup)
            for idx_e in range(n):
                p0 = dedup[idx_e]
                p1 = dedup[(idx_e + 1) % n]
                out_r.append(p0)
                # Canonicalize edge direction before t_min filtering (symmetric across neighbors!)
                reversed_dir = p0 > p1
                a_p, b_p = (p1, p0) if reversed_dir else (p0, p1)
                x0, y0 = a_p
                x1, y1 = b_p
                dx, dy = x1 - x0, y1 - y0
                elen = math.hypot(dx, dy)
                if elen <= 1e-6:
                    continue
                seg = _LS([(x0, y0), (x1, y1)])
                t_min = min(0.25, 1e-4 / elen)
                mids: List[Tuple[float, float, float, float]] = []
                for ci in split_tree.query(seg.buffer(1.5e-3)):
                    px, py = split_pts_2d[int(ci)]
                    if (px, py) == a_p or (px, py) == b_p:
                        continue
                    t_p = ((px - x0) * dx + (py - y0) * dy) / (elen * elen)
                    if t_min < t_p < 1.0 - t_min:
                        d_perp = seg.distance(ShapelyPoint(px, py))
                        if d_perp <= 5e-4:
                            mids.append((t_p, d_perp, px, py))
                mids.sort(key=lambda sp: sp[0])
                kept: List[Tuple[float, float, float, float]] = []
                for sp in mids:
                    if not kept or sp[0] - kept[-1][0] > t_min:
                        kept.append(sp)
                    elif sp[1] < kept[-1][1]:
                        kept[-1] = sp
                interior_pts = [(px, py) for _, _, px, py in kept]
                if reversed_dir:
                    interior_pts.reverse()
                out_r.extend(interior_pts)
            out_r.append(out_r[0])
            return out_r

        # Pass 2: emit untouched triangles (splitting edges touching rim vertices!) + CDT clipped triangles
        hit_processed = set()
        for ti, pg in rem_entries:
            hit_processed.add(ti)
            tri = src_tris[ti]
            a, b, c = src_verts[tri.i], src_verts[tri.j], src_verts[tri.k]
            sub_ext = _subdivide_ring([(float(p[0]), float(p[1])) for p in pg.exterior.coords])
            if len(sub_ext) < 4:
                continue
            sub_holes = [
                hc for h in pg.interiors
                if len(hc := _subdivide_ring([(float(p[0]), float(p[1])) for p in h.coords])) >= 4
            ]
            sub_pg = ShapelyPolygon(sub_ext, sub_holes)
            if not sub_pg.is_valid:
                sub_pg = sub_pg.buffer(0)
            for spg in _extract_polys(sub_pg):
                sp_prep = _prep(spg)
                cdt = constrained_delaunay_triangles(spg)
                for ctri in _extract_polys(cdt):
                    if not sp_prep.covers(ctri.representative_point()):
                        continue
                    cs = list(ctri.exterior.coords)[:-1]
                    if len(cs) != 3:
                        continue
                    p0, p1, p2 = (float(cs[0][0]), float(cs[0][1])), (float(cs[1][0]), float(cs[1][1])), (float(cs[2][0]), float(cs[2][1]))
                    cross = (p1[0] - p0[0]) * (p2[1] - p0[1]) - (p1[1] - p0[1]) * (p2[0] - p0[0])
                    if abs(cross) <= 1e-8:
                        continue
                    if cross < 0.0:
                        p1, p2 = p2, p1
                    _emit_tri(
                        _emit_v(p0[0], p0[1], _terrain_z(p0[0], p0[1], a, b, c)),
                        _emit_v(p1[0], p1[1], _terrain_z(p1[0], p1[1], a, b, c)),
                        _emit_v(p2[0], p2[1], _terrain_z(p2[0], p2[1], a, b, c)),
                    )

        for ti, tri in enumerate(src_tris):
            if ti in hit_processed:
                continue
            tpg = tri_polys[ti]
            if ti in hit_idxs and outer_prep.intersects(tpg):
                # Fully consumed inside pit footprint
                continue
            a, b, c = src_verts[tri.i], src_verts[tri.j], src_verts[tri.k]
            # Preserve exact edge conformity if an untouched triangle shares an edge with a subdivided neighbor
            sub_ext = _subdivide_ring([(a.x, a.y), (b.x, b.y), (c.x, c.y), (a.x, a.y)])
            if len(sub_ext) <= 4:
                # Snap fast path to canonical 1 mm grid & preserve exact source ridge Z (Round-3 M1)
                sa = _add_split(a.x, a.y)
                sb = _add_split(b.x, b.y)
                sc = _add_split(c.x, c.y)
                _emit_tri(
                    _emit_v(sa[0], sa[1], _terrain_z(sa[0], sa[1], a, b, c)),
                    _emit_v(sb[0], sb[1], _terrain_z(sb[0], sb[1], a, b, c)),
                    _emit_v(sc[0], sc[1], _terrain_z(sc[0], sc[1], a, b, c)),
                )
            else:
                sub_pg = ShapelyPolygon(sub_ext)
                if not sub_pg.is_valid:
                    sub_pg = sub_pg.buffer(0)
                for spg in _extract_polys(sub_pg):
                    sp_prep = _prep(spg)
                    for ctri in _extract_polys(constrained_delaunay_triangles(spg)):
                        if not sp_prep.covers(ctri.representative_point()):
                            continue
                        cs = list(ctri.exterior.coords)[:-1]
                        if len(cs) != 3:
                            continue
                        p0, p1, p2 = (float(cs[0][0]), float(cs[0][1])), (float(cs[1][0]), float(cs[1][1])), (float(cs[2][0]), float(cs[2][1]))
                        cross = (p1[0] - p0[0]) * (p2[1] - p0[1]) - (p1[1] - p0[1]) * (p2[0] - p0[0])
                        if abs(cross) <= 1e-8:
                            continue
                        if cross < 0.0:
                            p1, p2 = p2, p1
                        _emit_tri(
                            _emit_v(p0[0], p0[1], _terrain_z(p0[0], p0[1], a, b, c)),
                            _emit_v(p1[0], p1[1], _terrain_z(p1[0], p1[1], a, b, c)),
                            _emit_v(p2[0], p2[1], _terrain_z(p2[0], p2[1], a, b, c)),
                        )

        if len(out_verts) < 3 or not out_tris:
            raise ValueError("Insufficient geometry outside pit boundary to build carved surface")

        carved_tin = TINSurface(
            name=name,
            vertices=out_verts,
            triangles=out_tris,
            surface_type=SurfaceType.TERRAIN.value,
        )
        carved_id = surf_svc.save_surface(
            carved_tin,
            site_id,
            source_type="pit_carved",
            source_reference=pit_surface_id,
        )
        self.db.commit()
        return {
            "surface_id": carved_id,
            "name": carved_tin.name,
            "vertex_count": len(carved_tin.vertices),
            "triangle_count": len(carved_tin.triangles),
            "cutout_area_ha": round(float(outer_poly.area) / 10000.0, 2),
            "cutout_area_m2": round(float(outer_poly.area), 2),
        }

    @staticmethod
    def _sector_offset_ring(
        coords_2d: List[Tuple[float, float]],
        cx: float,
        cy: float,
        sign: float,
        bench_height_m: float,
        default_batter: float,
        default_berm: float,
        is_berm: bool,
        extra_berm: float,
        slope_domains: List[Dict[str, Any]],
    ) -> List[Tuple[float, float]]:
        """Offset a CCW polygon ring outward/inward using sector-specific batter angles and berms."""
        n = len(coords_2d)
        out: List[Tuple[float, float]] = []
        for i in range(n):
            p_prev = coords_2d[(i - 1) % n]
            p_curr = coords_2d[i]
            p_next = coords_2d[(i + 1) % n]

            # Outward edge normals (CCW ring => right-hand normal (dy, -dx))
            e1x, e1y = p_curr[0] - p_prev[0], p_curr[1] - p_prev[1]
            e2x, e2y = p_next[0] - p_curr[0], p_next[1] - p_curr[1]
            l1 = math.hypot(e1x, e1y) or 1.0
            l2 = math.hypot(e2x, e2y) or 1.0
            n1 = (e1y / l1, -e1x / l1)
            n2 = (e2y / l2, -e2x / l2)
            nx = n1[0] + n2[0]
            ny = n1[1] + n2[1]
            nl = math.hypot(nx, ny)
            if nl < 1e-6:
                dx_c, dy_c = p_curr[0] - cx, p_curr[1] - cy
                cl = math.hypot(dx_c, dy_c) or 1.0
                nx, ny = dx_c / cl, dy_c / cl
            else:
                nx, ny = nx / nl, ny / nl
                # Miter scale clamped to avoid extreme sharp-corner spikes
                miter = max(0.75, min(1.85, 2.0 / max(0.6, 1.0 + n1[0] * n2[0] + n1[1] * n2[1])))
                nx *= miter
                ny *= miter

            # Compass azimuth from centroid (0=North, 90=East, 180=South, 270=West)
            az = (math.degrees(math.atan2(p_curr[0] - cx, p_curr[1] - cy)) + 360.0) % 360.0
            batter = default_batter
            berm = default_berm
            for dom in slope_domains:
                a0 = float(dom.get("azimuth_start_deg", 0.0)) % 360.0
                a1 = float(dom.get("azimuth_end_deg", 360.0)) % 360.0
                in_sec = (a0 <= az <= a1) if a0 <= a1 else (az >= a0 or az <= a1)
                if in_sec or float(dom.get("azimuth_end_deg", 0.0)) - float(dom.get("azimuth_start_deg", 0.0)) >= 360.0:
                    batter = float(dom.get("batter_angle_deg", default_batter))
                    berm = float(dom.get("berm_width_m", default_berm))
                    break

            if is_berm:
                step = berm + extra_berm
            else:
                ang = math.radians(max(15.0, min(89.5, batter)))
                step = bench_height_m / math.tan(ang)

            out.append((p_curr[0] + sign * step * nx, p_curr[1] + sign * step * ny))
        return out

    @staticmethod
    def _integrate_tin_prismoidal_volume(
        design_tin: TINSurface,
        terrain_tin: TINSurface,
        surf_svc: SurfaceService,
    ) -> Dict[str, Any]:
        """Exact triangle-pair prismoidal volume between design TIN and terrain TIN (GEO-9-03).

        Intersects each valid 2D design triangle T_i against overlapping terrain triangles G_j,
        splits any sub-triangle along the exact analytical Δz = 0 contour line, and integrates
        V = (A / 3) * (|dz0| + |dz1| + |dz2|) into cut_bcm (design below terrain) and fill_bcm
        (design above terrain).
        """
        from shapely.ops import unary_union as _uu
        from shapely.strtree import STRtree as _STRtree

        def _extract_pgs(geom: Any) -> List[ShapelyPolygon]:
            if geom is None or geom.is_empty:
                return []
            if geom.geom_type == "Polygon":
                return [geom] if geom.area > 1e-10 else []
            if hasattr(geom, "geoms"):
                out: List[ShapelyPolygon] = []
                for g in geom.geoms:
                    out.extend(_extract_pgs(g))
                return out
            return []

        def _plane_z(px: float, py: float, a: Point3D, b: Point3D, c: Point3D) -> float:
            denom = (b.y - c.y) * (a.x - c.x) + (c.x - b.x) * (a.y - c.y)
            if abs(denom) <= 1e-12:
                return (a.z + b.z + c.z) / 3.0
            w0 = ((b.y - c.y) * (px - c.x) + (c.x - b.x) * (py - c.y)) / denom
            w1 = ((c.y - a.y) * (px - c.x) + (a.x - c.x) * (py - c.y)) / denom
            w2 = 1.0 - w0 - w1
            return w0 * a.z + w1 * b.z + w2 * c.z

        def _split_tri_by_zero(
            pts_dz: List[Tuple[float, float, float]]
        ) -> Tuple[List[List[Tuple[float, float, float]]], List[List[Tuple[float, float, float]]]]:
            """Clip triangle (x, y, dz) into positive (dz >= 0) and negative (dz <= 0) convex polygons."""
            def _clip(keep_pos: bool) -> List[Tuple[float, float, float]]:
                out_p: List[Tuple[float, float, float]] = []
                n = len(pts_dz)
                for idx in range(n):
                    p0 = pts_dz[idx]
                    p1 = pts_dz[(idx + 1) % n]
                    in0 = (p0[2] >= 0.0) if keep_pos else (p0[2] <= 0.0)
                    in1 = (p1[2] >= 0.0) if keep_pos else (p1[2] <= 0.0)
                    if in0 and in1:
                        out_p.append(p1)
                    elif in0 and not in1:
                        denom = p0[2] - p1[2]
                        if abs(denom) > 1e-15:
                            t = p0[2] / denom
                            out_p.append((p0[0] + t * (p1[0] - p0[0]), p0[1] + t * (p1[1] - p0[1]), 0.0))
                    elif (not in0) and in1:
                        denom = p0[2] - p1[2]
                        if abs(denom) > 1e-15:
                            t = p0[2] / denom
                            out_p.append((p0[0] + t * (p1[0] - p0[0]), p0[1] + t * (p1[1] - p0[1]), 0.0))
                        out_p.append(p1)
                return out_p

            pos_poly = _clip(True)
            neg_poly = _clip(False)

            def _fan(poly_pts: List[Tuple[float, float, float]]) -> List[List[Tuple[float, float, float]]]:
                if len(poly_pts) < 3:
                    return []
                return [[poly_pts[0], poly_pts[k], poly_pts[k + 1]] for k in range(1, len(poly_pts) - 1)]

            return _fan(pos_poly), _fan(neg_poly)

        g_polys: List[ShapelyPolygon] = []
        g_data: List[Tuple[Point3D, Point3D, Point3D]] = []
        n_gv = len(terrain_tin.vertices)
        for gt in terrain_tin.triangles:
            if not (0 <= gt.i < n_gv and 0 <= gt.j < n_gv and 0 <= gt.k < n_gv):
                continue
            ga, gb, gc = terrain_tin.vertices[gt.i], terrain_tin.vertices[gt.j], terrain_tin.vertices[gt.k]
            pg = ShapelyPolygon([(ga.x, ga.y), (gb.x, gb.y), (gc.x, gc.y)])
            if pg.area > 1e-10:
                g_polys.append(pg)
                g_data.append((ga, gb, gc))

        if not g_polys:
            return {
                "cut_bcm": 0.0,
                "fill_bcm": 0.0,
                "net_bcm": 0.0,
                "covered_area_m2": 0.0,
                "design_plan_area_m2": 0.0,
                "footprint_coverage_ratio": 0.0,
                "has_overlapping_design_faces": False,
            }

        g_tree = _STRtree(g_polys)
        n_dv = len(design_tin.vertices)
        d_polys: List[ShapelyPolygon] = []
        covered_polys: List[ShapelyPolygon] = []
        raw_design_area_sum = 0.0
        cut_bcm = 0.0
        fill_bcm = 0.0

        for dt in design_tin.triangles:
            if not (0 <= dt.i < n_dv and 0 <= dt.j < n_dv and 0 <= dt.k < n_dv):
                continue
            da, db, dc = design_tin.vertices[dt.i], design_tin.vertices[dt.j], design_tin.vertices[dt.k]
            dpg = ShapelyPolygon([(da.x, da.y), (db.x, db.y), (dc.x, dc.y)])
            if dpg.area <= 1e-10:
                continue
            d_polys.append(dpg)
            raw_design_area_sum += float(dpg.area)
            for gi_raw in g_tree.query(dpg):
                gi = int(gi_raw)
                gpg = g_polys[gi]
                if not dpg.intersects(gpg):
                    continue
                inter = dpg.intersection(gpg)
                ga, gb, gc = g_data[gi]
                for ipg in _extract_pgs(inter):
                    coords = list(ipg.exterior.coords)[:-1]
                    if len(coords) < 3:
                        continue
                    # Record intersection once so coplanar dz==0 and folded faces never double-count area
                    covered_polys.append(ipg)
                    # Convex polygon fan (T_i and G_j are convex -> intersection is convex)
                    p0 = (float(coords[0][0]), float(coords[0][1]))
                    for idx_c in range(1, len(coords) - 1):
                        p1 = (float(coords[idx_c][0]), float(coords[idx_c][1]))
                        p2 = (float(coords[idx_c + 1][0]), float(coords[idx_c + 1][1]))
                        pts_dz = [
                            (px, py, _plane_z(px, py, ga, gb, gc) - _plane_z(px, py, da, db, dc))
                            for px, py in (p0, p1, p2)
                        ]
                        sub_pos, sub_neg = _split_tri_by_zero(pts_dz)
                        for tri_p in sub_pos:
                            if max(p[2] for p in tri_p) <= 1e-12:
                                continue
                            area2 = abs(
                                (tri_p[1][0] - tri_p[0][0]) * (tri_p[2][1] - tri_p[0][1])
                                - (tri_p[1][1] - tri_p[0][1]) * (tri_p[2][0] - tri_p[0][0])
                            )
                            if area2 > 1e-12:
                                area_t = 0.5 * area2
                                cut_bcm += (area_t / 3.0) * (abs(tri_p[0][2]) + abs(tri_p[1][2]) + abs(tri_p[2][2]))
                        for tri_n in sub_neg:
                            if min(p[2] for p in tri_n) >= -1e-12:
                                continue
                            area2 = abs(
                                (tri_n[1][0] - tri_n[0][0]) * (tri_n[2][1] - tri_n[0][1])
                                - (tri_n[1][1] - tri_n[0][1]) * (tri_n[2][0] - tri_n[0][0])
                            )
                            if area2 > 1e-12:
                                area_t = 0.5 * area2
                                fill_bcm += (area_t / 3.0) * (abs(tri_n[0][2]) + abs(tri_n[1][2]) + abs(tri_n[2][2]))

        covered_area_m2 = float(_uu(covered_polys).area) if covered_polys else 0.0
        design_plan_area_m2 = float(_uu(d_polys).area) if d_polys else 0.0
        cov_ratio = (covered_area_m2 / design_plan_area_m2) if design_plan_area_m2 > 1e-9 else 0.0
        if 1.0 < cov_ratio <= 1.0 + 1e-6:
            cov_ratio = 1.0
        return {
            "cut_bcm": round(cut_bcm, 3),
            "fill_bcm": round(fill_bcm, 3),
            "net_bcm": round(cut_bcm - fill_bcm, 3),
            "covered_area_m2": round(covered_area_m2, 3),
            "design_plan_area_m2": round(design_plan_area_m2, 3),
            "footprint_coverage_ratio": round(max(0.0, cov_ratio), 6),
            "has_overlapping_design_faces": bool(raw_design_area_sum > design_plan_area_m2 + 1e-2),
        }

    def project_pit_benches(
        self,
        site_id: str,
        base_vertices: List[List[float]],
        direction: str = "down",
        num_benches: int = 3,
        bench_height_m: float = 10.0,
        batter_angle_deg: float = 70.0,
        berm_width_m: float = 6.0,
        ramp_width_m: float = 0.0,
        name_prefix: str = "Pit",
        ramp_gradient_pct: float = 10.0,
        ramp_clockwise: bool = True,
        clip_to_surface_id: Optional[str] = None,
        carve_into_surface_id: Optional[str] = None,
        slope_domains: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """Project multi-bench pit crest/toe CADStrings, optional helical haul ramp, and PIT_DESIGN TIN.

        Defaults to ``direction='down'`` (excavate down from crest) and enforces
        monotonic per-vertex terrain clamping + triangle-footprint clipping in
        both directions whenever ``clip_to_surface_id`` is provided.
        """
        if len(base_vertices) < 3:
            raise ValueError("Base polygon requires at least 3 vertices")
        from .spatial_validation import validate_vertices_bounded
        validate_vertices_bounded(base_vertices, label="pit base vertex")
        dir_norm = (direction or "").strip().lower()
        if dir_norm not in {"up", "down"}:
            raise ValueError(f"Invalid projection direction '{direction}'. Must be 'down' or 'up'.")

        raw_ring_3d = [
            (float(v[0]), float(v[1]), float(v[2]) if len(v) > 2 else 0.0)
            for v in base_vertices
        ]
        ring_2d = self._ensure_ccw_ring([(p[0], p[1]) for p in raw_ring_3d])
        mean_raw_z = float(sum(p[2] for p in raw_ring_3d) / len(raw_ring_3d))
        poly = ShapelyPolygon(ring_2d)

        angle_rad = math.radians(max(15.0, min(89.5, batter_angle_deg)))
        dx_face = bench_height_m / math.tan(angle_rad)
        sign = 1.0 if dir_norm == "up" else -1.0
        z_sign = sign

        surf_svc = SurfaceService(self.db)
        clip_tin = surf_svc.load_surface(clip_to_surface_id) if clip_to_surface_id else None
        if clip_to_surface_id and clip_tin is None:
            raise ValueError(f"Clip terrain surface '{clip_to_surface_id}' not found")

        # Per-vertex terrain sampling for the base ring (never average away slope).
        outside_terrain_vertices = 0
        base_mismatch_max = 0.0
        base_3d: List[Tuple[float, float, float]] = []
        base_covered = 0
        for x, y in ring_2d:
            # Find nearest original vertex Z for this (x, y) after CCW ordering.
            nearest_raw = min(raw_ring_3d, key=lambda p: (p[0] - x) ** 2 + (p[1] - y) ** 2)
            vz = float(nearest_raw[2])
            if clip_tin is not None:
                tz = surf_svc.query_elevation(clip_tin, x, y)
                if tz is None:
                    outside_terrain_vertices += 1
                    base_3d.append((float(x), float(y), vz))
                else:
                    base_covered += 1
                    ftz = float(tz)
                    base_mismatch_max = max(base_mismatch_max, abs(vz - ftz))
                    # Downward excavation drapes base crest onto terrain (or below if sub-surface);
                    # upward pushback/toe cannot start floating above terrain.
                    z_eff = min(vz, ftz) if (dir_norm == "up" or vz < ftz - 1e-3) else ftz
                    base_3d.append((float(x), float(y), z_eff))
            else:
                base_3d.append((float(x), float(y), vz))

        if clip_tin is not None and base_covered == 0:
            raise ValueError(
                "Base polygon lies completely outside the selected terrain surface coverage."
            )

        base_z = float(sum(p[2] for p in base_3d) / len(base_3d))

        rings_3d: List[List[Tuple[float, float, float]]] = [base_3d]
        created_strings: List[CADString] = []
        # Store (top_area, mid_area, bot_area, bench_dh) per completed bench for exact prismoidal volume (GEO-R1).
        bench_frustums: List[Tuple[float, float, float, float]] = []
        all_ring_areas: List[float] = [poly.area]

        def _clamp_ring_to_terrain(
            coords_2d: List[Tuple[float, float]], target_z: float
        ) -> Tuple[List[Tuple[float, float, float]], bool, int]:
            """Clamp every vertex monotonically at/below local terrain (never +0.5 above)."""
            nonlocal outside_terrain_vertices
            out: List[Tuple[float, float, float]] = []
            covered = 0
            daylighted = 0
            for x, y in coords_2d:
                z = float(target_z)
                if clip_tin is not None:
                    tz = surf_svc.query_elevation(clip_tin, x, y)
                    if tz is not None:
                        covered += 1
                        ftz = float(tz)
                        if z >= ftz - 1e-6:
                            z = ftz
                            daylighted += 1
                    else:
                        outside_terrain_vertices += 1
                        # For out-of-coverage vertices in upward mode cap to base_z
                        # (will be trimmed by triangle-level footprint clip).
                        if dir_norm == "up":
                            z = min(z, base_z)
                out.append((float(x), float(y), z))
            all_daylighted = (clip_tin is not None and covered > 0 and daylighted == covered)
            return out, all_daylighted, covered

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
        actual_benches_projected = 0
        pinched_out = False
        daylight_reached = False
        cx_cent = poly.centroid.x
        cy_cent = poly.centroid.y
        domains = [d for d in (slope_domains or []) if isinstance(d, dict)]

        for b in range(1, num_benches + 1):
            if domains:
                ext_src = list(cur_poly.exterior.coords)[:-1]
                ext_face = self._sector_offset_ring(
                    ext_src, cx_cent, cy_cent, sign, bench_height_m,
                    batter_angle_deg, berm_width_m, False, 0.0, domains,
                )
                ext_mid = self._sector_offset_ring(
                    ext_src, cx_cent, cy_cent, sign, 0.5 * bench_height_m,
                    batter_angle_deg, berm_width_m, False, 0.0, domains,
                )
                mid_poly = ShapelyPolygon(ext_mid)
                if not mid_poly.is_valid:
                    mid_poly = mid_poly.buffer(0)
                next_poly = ShapelyPolygon(ext_face)
                if not next_poly.is_valid:
                    next_poly = next_poly.buffer(0)
            else:
                face_offset = sign * dx_face
                mid_poly = cur_poly.buffer(0.5 * face_offset, join_style=2, mitre_limit=5.0)
                next_poly = cur_poly.buffer(face_offset, join_style=2, mitre_limit=5.0)
            if next_poly.is_empty:
                pinched_out = True
                break
            next_poly = self._largest_polygon(next_poly)
            if next_poly is None:
                pinched_out = True
                break
            mid_area = float(mid_poly.area) if (mid_poly is not None and not mid_poly.is_empty) else 0.25 * (cur_poly.area + next_poly.area + 2.0 * math.sqrt(max(0.0, cur_poly.area * next_poly.area)))

            prev_ring_mean_z = float(sum(p[2] for p in rings_3d[-1]) / len(rings_3d[-1]))
            target_z = prev_ring_mean_z + z_sign * bench_height_m
            ext_face = list(next_poly.exterior.coords)[:-1]
            face_3d, all_daylighted, _ = _clamp_ring_to_terrain(ext_face, target_z)
            face_mean_z = float(sum(p[2] for p in face_3d) / len(face_3d))
            dh_actual = abs(face_mean_z - prev_ring_mean_z)
            cur_z = face_mean_z

            rings_3d.append(face_3d)
            bench_frustums.append((float(cur_poly.area), mid_area, float(next_poly.area), dh_actual))
            all_ring_areas.append(next_poly.area)
            actual_benches_projected += 1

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

            # In upward mode, once the entire covered ring daylights at terrain, stop.
            if dir_norm == "up" and all_daylighted:
                daylight_reached = True
                break

            extra_ramp = ramp_width_m * 0.45 if (ramp_width_m > 0 and b % 2 == 1) else 0.0
            berm_step = berm_width_m + extra_ramp
            if (berm_step > 0 or domains) and b < num_benches:
                if domains:
                    ext_b = self._sector_offset_ring(
                        ext_face, cx_cent, cy_cent, sign, bench_height_m,
                        batter_angle_deg, berm_width_m, True, extra_ramp, domains,
                    )
                    berm_poly = ShapelyPolygon(ext_b)
                    if not berm_poly.is_valid:
                        berm_poly = berm_poly.buffer(0)
                else:
                    berm_poly = next_poly.buffer(sign * berm_step, join_style=2, mitre_limit=5.0)
                if berm_poly.is_empty:
                    # Berm collapsed inward — stop cleanly at pinch-out instead of skipping berm!
                    pinched_out = True
                    break
                berm_poly = self._largest_polygon(berm_poly)
                if berm_poly is None:
                    pinched_out = True
                    break
                ext_berm = list(berm_poly.exterior.coords)[:-1]
                berm_3d, berm_daylighted, _ = _clamp_ring_to_terrain(ext_berm, cur_z)
                rings_3d.append(berm_3d)
                all_ring_areas.append(berm_poly.area)
                st_berm = CADString(
                    site_id=site_id,
                    name=f"{name_prefix}_B{b+1}_{'Toe' if z_sign > 0 else 'Crest'}",
                    layer=f"{name_prefix.upper()}_DESIGN",
                    string_type=StringType.BENCH_TOE.value if z_sign > 0 else StringType.BENCH_CREST.value,
                    vertex_data=[list(p) for p in berm_3d],
                    is_closed=True,
                    elevation=float(sum(p[2] for p in berm_3d) / len(berm_3d)),
                    color="#7dd3fc",
                )
                self.db.add(st_berm)
                created_strings.append(st_berm)
                cur_poly = berm_poly
                if dir_norm == "up" and berm_daylighted:
                    daylight_reached = True
                    break
                continue
            cur_poly = next_poly

        # 3D Helical Haul Ramp parameterized from post-clamp rings & gated on compliance (GEO-07)
        ramp_length_m = 0.0
        measured_overall_grade_pct = 0.0
        ramp_audit: Optional[Dict[str, Any]] = None
        if ramp_width_m > 0 and len(rings_3d) >= 2:
            ring_mean_zs = [
                float(sum(p[2] for p in r) / len(r)) for r in rings_3d
            ]
            ramp_start_z = ring_mean_zs[0]
            ramp_end_z = ring_mean_zs[-1]
            total_dz = abs(ramp_end_z - ramp_start_z)
            grad = max(2.0, min(20.0, float(ramp_gradient_pct))) / 100.0
            req_horiz = total_dz / grad if grad > 0 else total_dz * 10.0
            n_ring_pts = max(36, max(1, actual_benches_projected) * 12)
            mid_rings = [self._resample_ring([(p[0], p[1]) for p in r], n_ring_pts) for r in rings_3d]
            avg_perim = sum(
                sum(
                    math.hypot(mr[(i + 1) % n_ring_pts][0] - mr[i][0], mr[(i + 1) % n_ring_pts][1] - mr[i][1])
                    for i in range(n_ring_pts)
                )
                for mr in mid_rings
            ) / max(1, len(mid_rings))
            turns = req_horiz / max(1.0, avg_perim) if total_dz > 1e-6 else 0.0
            n_ramp_pts = max(24, int(math.ceil(max(0.25, turns) * n_ring_pts)))
            dir_sgn = -1.0 if ramp_clockwise else 1.0

            raw_xy: List[Tuple[float, float, float, float]] = []  # (x, y, cum_s, interp_z)
            raw_s = 0.0
            for k in range(n_ramp_pts):
                frac = k / max(1, n_ramp_pts - 1)
                # Interpolate smoothly between start and end ring to prevent sharp
                # artificial kinks where batter faces meet flat catch berms.
                ang_f = (frac * turns * n_ring_pts * dir_sgn) % n_ring_pts
                a0 = int(math.floor(ang_f)) % n_ring_pts
                a1 = (a0 + 1) % n_ring_pts
                at = ang_f - math.floor(ang_f)
                x0 = mid_rings[0][a0][0] * (1.0 - at) + mid_rings[0][a1][0] * at
                y0 = mid_rings[0][a0][1] * (1.0 - at) + mid_rings[0][a1][1] * at
                x1 = mid_rings[-1][a0][0] * (1.0 - at) + mid_rings[-1][a1][0] * at
                y1 = mid_rings[-1][a0][1] * (1.0 - at) + mid_rings[-1][a1][1] * at
                rx = x0 + frac * (x1 - x0)
                ry = y0 + frac * (y1 - y0)
                iz = ramp_start_z + frac * (ramp_end_z - ramp_start_z)
                if raw_xy:
                    raw_s += math.hypot(rx - raw_xy[-1][0], ry - raw_xy[-1][1])
                raw_xy.append((rx, ry, raw_s, iz))

            total_s = max(1e-6, raw_s)
            ramp_pts: List[List[float]] = []
            cum_len = 0.0
            max_seg_grade = 0.0
            ramp_max_above_terrain = 0.0
            ramp_max_above_terrain_pre_clamp = 0.0
            ramp_outside_pts = 0
            for rx, ry, s_val, _iz in raw_xy:
                s_frac = s_val / total_s
                raw_rz = ramp_start_z + (ramp_end_z - ramp_start_z) * s_frac
                rz = raw_rz
                if clip_tin is not None:
                    tz = surf_svc.query_elevation(clip_tin, rx, ry)
                    if tz is not None:
                        # GEO-R8: Record pre-clamp overhang BEFORE clamping (avoid tautology).
                        ramp_max_above_terrain_pre_clamp = max(
                            ramp_max_above_terrain_pre_clamp, max(0.0, raw_rz - float(tz))
                        )
                        rz = min(raw_rz, float(tz))
                        ramp_max_above_terrain = max(ramp_max_above_terrain, max(0.0, rz - float(tz)))
                    else:
                        ramp_outside_pts += 1
                if ramp_pts:
                    seg_h = math.hypot(rx - ramp_pts[-1][0], ry - ramp_pts[-1][1])
                    seg_dz = abs(rz - ramp_pts[-1][2])
                    cum_len += seg_h
                    if seg_h > 0.25:
                        max_seg_grade = max(max_seg_grade, (seg_dz / seg_h) * 100.0)
                ramp_pts.append([round(rx, 2), round(ry, 2), round(rz, 2)])

            # Minimum horizontal turning radius via 3-point circumradius.
            min_turn_radius_m = float("inf")
            for idx_r in range(1, len(ramp_pts) - 1):
                ax, ay = ramp_pts[idx_r - 1][0], ramp_pts[idx_r - 1][1]
                bx, by = ramp_pts[idx_r][0], ramp_pts[idx_r][1]
                cx_r, cy_r = ramp_pts[idx_r + 1][0], ramp_pts[idx_r + 1][1]
                ab = math.hypot(bx - ax, by - ay)
                bc = math.hypot(cx_r - bx, cy_r - by)
                ac = math.hypot(cx_r - ax, cy_r - ay)
                area2 = abs((bx - ax) * (cy_r - ay) - (by - ay) * (cx_r - ax))
                if area2 > 1e-6:
                    r_circ = (ab * bc * ac) / (2.0 * area2)
                    min_turn_radius_m = min(min_turn_radius_m, r_circ)
            if not math.isfinite(min_turn_radius_m):
                min_turn_radius_m = 0.0

            post_clamp_dz = abs(ramp_pts[-1][2] - ramp_pts[0][2]) if len(ramp_pts) >= 2 else 0.0
            ramp_length_m = round(cum_len, 2)
            measured_overall_grade_pct = round((post_clamp_dz / max(1e-6, cum_len)) * 100.0, 2)
            target_pct = grad * 100.0
            min_req_turn_radius = max(5.0, float(ramp_width_m) * 0.75)
            grade_compliant = (
                post_clamp_dz > 0.1
                and max_seg_grade <= target_pct * 1.15
                and max_seg_grade <= 30.0
                and abs(measured_overall_grade_pct - target_pct) <= max(1.5, target_pct * 0.20)
            )
            turn_radius_compliant = min_turn_radius_m >= min_req_turn_radius
            # GEO-R8: Evaluate terrain clearance on PRE-CLAMP elevation (not post-clamp tautology!).
            terrain_clearance_compliant = (
                clip_tin is None or (ramp_max_above_terrain_pre_clamp <= 1e-2 and ramp_outside_pts == 0)
            )
            emitted = grade_compliant and turn_radius_compliant and terrain_clearance_compliant
            reasons: List[str] = []
            if not grade_compliant:
                reasons.append(
                    f"measured overall grade {measured_overall_grade_pct:.2f}% "
                    f"(max seg {max_seg_grade:.2f}%) vs target {target_pct:.2f}%"
                )
            if not turn_radius_compliant:
                reasons.append(
                    f"min turn radius {min_turn_radius_m:.2f}m < required {min_req_turn_radius:.2f}m"
                )
            if not terrain_clearance_compliant:
                reasons.append(
                    f"ramp exceeds terrain ({ramp_max_above_terrain_pre_clamp:.2f}m pre-clamp above, {ramp_outside_pts} outside TIN)"
                )

            ramp_audit = {
                "measured_horizontal_length_m": ramp_length_m,
                "required_horizontal_length_m": round(req_horiz, 2),
                "target_grade_pct": round(target_pct, 2),
                "measured_overall_grade_pct": measured_overall_grade_pct,
                "max_segment_grade_pct": round(max_seg_grade, 2),
                "min_turn_radius_m": round(min_turn_radius_m, 2),
                "required_min_turn_radius_m": round(min_req_turn_radius, 2),
                "grade_compliant": grade_compliant,
                "turn_radius_compliant": turn_radius_compliant,
                "terrain_clearance_compliant": terrain_clearance_compliant,
                "max_z_above_terrain_pre_clamp_m": round(ramp_max_above_terrain_pre_clamp, 4),
                "max_z_above_terrain_post_clamp_m": round(ramp_max_above_terrain, 4),
                "turns": round(turns, 2),
                "emitted": emitted,
            }
            if emitted:
                ramp_str = CADString(
                    site_id=site_id,
                    name=f"{name_prefix}_HaulRamp_{measured_overall_grade_pct:.1f}pct",
                    layer=f"{name_prefix.upper()}_DESIGN",
                    string_type=StringType.HAUL_ROAD.value,
                    vertex_data=ramp_pts,
                    is_closed=False,
                    elevation=ramp_start_z,
                    color="#f59e0b",
                )
                self.db.add(ramp_str)
                created_strings.append(ramp_str)
            else:
                ramp_audit["rejection_reason"] = (
                    "Ramp geometry non-compliant: " + "; ".join(reasons) + "."
                )

        # Pinched narrow polygon before first bench: return structured 0-bench result cleanly (Geology Low).
        if actual_benches_projected == 0 or len(rings_3d) < 2:
            return {
                "surface_id": None,
                "surface_name": f"{name_prefix}_PinchedOut",
                "carved_surface_id": None,
                "strings_created": len(created_strings),
                "direction": dir_norm,
                "requested_benches": num_benches,
                "benches_projected": 0,
                "pinched_out": True,
                "triangle_count": 0,
                "string_ids": [s.string_id for s in created_strings],
                "overall_slope_angle_deg": batter_angle_deg,
                "ramp_audit": None,
                "geometry_audit": {
                    "direction": dir_norm,
                    "requested_benches": num_benches,
                    "benches_projected": 0,
                    "pinched_out": True,
                    "daylight_reached": daylight_reached,
                    "vertices_above_terrain": 0,
                    "interior_samples_above_terrain": 0,
                    "max_z_above_terrain_m": 0.0,
                    "worst_clearance_point": None,
                },
                "pit_depth_m": 0.0,
                "top_area_ha": 0.0,
                "base_area_ha": 0.0,
                "excavation_volume_bcm": 0.0,
                "ramp_length_m": 0.0,
                "ramp_gradient_pct": 0.0,
                "slope_domains_applied": len(domains),
                "warnings": ["Polygon pinched out before projecting a full bench; no pit shell generated."],
            }

        # H-05 / SIX-05: Never cap the top/crest ring on downward excavation shells!
        # Pass terrain query function so floor/base caps tessellate conformingly on concave terrains.
        _clip_query_fn = (
            (lambda qx, qy: surf_svc.query_elevation(clip_tin, qx, qy))
            if clip_tin is not None
            else None
        )
        _terrain_verts_2d = (
            [(float(v.x), float(v.y)) for v in clip_tin.vertices]
            if clip_tin is not None
            else None
        )
        tin = self._stitch_rings_to_tin(
            rings_3d,
            name=f"{name_prefix}_PitShell_{actual_benches_projected}B",
            surface_type=SurfaceType.PIT_DESIGN.value,
            cap_base=(dir_norm == "up"),
            cap_floor_ring=(dir_norm == "down"),
            subdivide_max_segments=48 if clip_tin is not None else None,
            query_z_fn=_clip_query_fn,
            terrain_verts_2d=_terrain_verts_2d,
            cap_outward_down=(dir_norm == "up"),
        )

        # Clamp any subdivided interior edge vertices strictly onto/below terrain so
        # no subdivided edge midpoint can float above a concave/funnel terrain (H-05).
        if clip_tin is not None:
            for idx_v, v in enumerate(tin.vertices):
                tz = surf_svc.query_elevation(clip_tin, v.x, v.y)
                if tz is not None and v.z > float(tz):
                    tin.vertices[idx_v] = Point3D(x=v.x, y=v.y, z=float(tz))

        # Conformal 2D terrain footprint clip & vertex+interior clearance audit (GEO-8-04, GEO-9-03).
        triangles_dropped_outside = 0
        triangles_clipped_to_terrain = 0
        vertices_above_terrain = 0
        interior_samples_above_terrain = 0
        max_z_above_terrain_m = 0.0
        worst_clearance_point: Optional[List[float]] = None
        terrain_footprint: Optional[Any] = None
        if clip_tin is not None and tin.triangles:
            from shapely import constrained_delaunay_triangles as _cdt_clip
            from shapely.geometry import LineString as _LS_clip
            from shapely.ops import unary_union as _uu_clip
            from shapely.prepared import prep as _prep_clip
            from shapely.strtree import STRtree as _STRtree_clip
            from .surface_service import Triangle as _TinTri

            def _extract_clip_polys(geom: Any) -> List[ShapelyPolygon]:
                if geom is None or geom.is_empty:
                    return []
                if geom.geom_type == "Polygon":
                    return [geom] if geom.area > 1e-8 else []
                if hasattr(geom, "geoms"):
                    out_p: List[ShapelyPolygon] = []
                    for g in geom.geoms:
                        out_p.extend(_extract_clip_polys(g))
                    return out_p
                return []

            n_cv = len(clip_tin.vertices)
            valid_clip_tris = []
            for ct in clip_tin.triangles:
                if 0 <= ct.i < n_cv and 0 <= ct.j < n_cv and 0 <= ct.k < n_cv:
                    ca, cb, cc = clip_tin.vertices[ct.i], clip_tin.vertices[ct.j], clip_tin.vertices[ct.k]
                    cpg = ShapelyPolygon([(ca.x, ca.y), (cb.x, cb.y), (cc.x, cc.y)])
                    if cpg.area > 1e-9:
                        valid_clip_tris.append(cpg)
            if valid_clip_tris:
                terrain_footprint = _uu_clip(valid_clip_tris).buffer(0)
                fp_prep = _prep_clip(terrain_footprint)
            else:
                fp_prep = None

            orig_tags = list(getattr(tin, "_tri_is_cap", [False] * len(tin.triangles)))
            # Identify if any triangle extends outside exact terrain footprint
            needs_clip = False
            if terrain_footprint is not None and not terrain_footprint.is_empty:
                for tri in tin.triangles:
                    pa, pb, pc = tin.vertices[tri.i], tin.vertices[tri.j], tin.vertices[tri.k]
                    tpg = ShapelyPolygon([(pa.x, pa.y), (pb.x, pb.y), (pc.x, pc.y)])
                    if tpg.area > 1e-9 and not fp_prep.covers(tpg):
                        needs_clip = True
                        break
                    elif tpg.area <= 1e-9 and not all(
                        surf_svc.query_elevation(clip_tin, p.x, p.y) is not None for p in (pa, pb, pc)
                    ):
                        needs_clip = True
                        break

            if needs_clip and terrain_footprint is not None and not terrain_footprint.is_empty:
                cap_was_clipped = False
                # Pass 1: Clip each triangle against exact terrain footprint & register post-buffer(0) split pts
                split_pts_2d: List[Tuple[float, float]] = []
                split_seen: set = set()

                def _reg_sp(px: float, py: float) -> Tuple[float, float]:
                    kx, ky = int(round(px * 1000.0)), int(round(py * 1000.0))
                    sx, sy = kx / 1000.0, ky / 1000.0
                    if (kx, ky) not in split_seen:
                        split_seen.add((kx, ky))
                        split_pts_2d.append((sx, sy))
                    return (sx, sy)

                def _snap_and_reg(pg: ShapelyPolygon) -> List[ShapelyPolygon]:
                    def _qp(x: float, y: float) -> Tuple[float, float]:
                        return (int(round(x * 1000.0)) / 1000.0, int(round(y * 1000.0)) / 1000.0)

                    ext = [_qp(float(x), float(y)) for x, y in list(pg.exterior.coords)[:-1]]
                    if len(ext) < 3:
                        return []
                    ext.append(ext[0])
                    holes = []
                    for h in pg.interiors:
                        hc = [_qp(float(x), float(y)) for x, y in list(h.coords)[:-1]]
                        if len(hc) >= 3:
                            hc.append(hc[0])
                            holes.append(hc)
                    sp = ShapelyPolygon(ext, holes)
                    if not sp.is_valid:
                        sp = sp.buffer(0)
                    vps = _extract_clip_polys(sp)
                    for vp in vps:
                        for x, y in list(vp.exterior.coords)[:-1]:
                            _reg_sp(float(x), float(y))
                        for h in vp.interiors:
                            for x, y in list(h.coords)[:-1]:
                                _reg_sp(float(x), float(y))
                    return vps

                # Store (piece_poly, a, b, c, is_cap, orig_nz)
                clipped_entries: List[Tuple[ShapelyPolygon, Point3D, Point3D, Point3D, bool, float]] = []
                for ti, tri in enumerate(tin.triangles):
                    pa, pb, pc = tin.vertices[tri.i], tin.vertices[tri.j], tin.vertices[tri.k]
                    is_cap = orig_tags[ti] if ti < len(orig_tags) else False
                    orig_nz = (pb.x - pa.x) * (pc.y - pa.y) - (pb.y - pa.y) * (pc.x - pa.x)
                    tpg = ShapelyPolygon([(pa.x, pa.y), (pb.x, pb.y), (pc.x, pc.y)])
                    if tpg.area <= 1e-9:
                        if all(surf_svc.query_elevation(clip_tin, p.x, p.y) is not None for p in (pa, pb, pc)):
                            clipped_entries.append((tpg, pa, pb, pc, is_cap, orig_nz))
                        else:
                            triangles_dropped_outside += 1
                            if is_cap:
                                cap_was_clipped = True
                        continue
                    if fp_prep.covers(tpg):
                        for spg in _snap_and_reg(tpg):
                            clipped_entries.append((spg, pa, pb, pc, is_cap, orig_nz))
                    elif not fp_prep.intersects(tpg):
                        triangles_dropped_outside += 1
                        if is_cap:
                            cap_was_clipped = True
                    else:
                        inter = tpg.intersection(terrain_footprint)
                        pieces = _extract_clip_polys(inter)
                        if not pieces:
                            triangles_dropped_outside += 1
                            if is_cap:
                                cap_was_clipped = True
                        else:
                            triangles_clipped_to_terrain += 1
                            if is_cap:
                                cap_was_clipped = True
                            for pc_pg in pieces:
                                for spg in _snap_and_reg(pc_pg):
                                    clipped_entries.append((spg, pa, pb, pc, is_cap, orig_nz))

                if not clipped_entries:
                    raise ValueError(
                        "Projected pit surface lies outside terrain coverage after clipping; "
                        "no valid terrain-bounded triangles remain."
                    )

                split_tree = _STRtree_clip([ShapelyPoint(p) for p in split_pts_2d]) if split_pts_2d else None

                def _sub_ring(coords: List[Tuple[float, float]]) -> List[Tuple[float, float]]:
                    if split_tree is None or len(coords) < 2:
                        return coords
                    dedup: List[Tuple[float, float]] = []
                    for p in coords[:-1]:
                        sp_pt = _reg_sp(float(p[0]), float(p[1]))
                        if not dedup or sp_pt != dedup[-1]:
                            dedup.append(sp_pt)
                    if len(dedup) >= 2 and dedup[0] == dedup[-1]:
                        dedup.pop()
                    if len(dedup) < 3:
                        return []
                    out_r: List[Tuple[float, float]] = []
                    n_d = len(dedup)
                    for ie in range(n_d):
                        p0, p1 = dedup[ie], dedup[(ie + 1) % n_d]
                        out_r.append(p0)
                        rev = p0 > p1
                        a_p, b_p = (p1, p0) if rev else (p0, p1)
                        dx_e, dy_e = b_p[0] - a_p[0], b_p[1] - a_p[1]
                        elen = math.hypot(dx_e, dy_e)
                        if elen <= 1e-6:
                            continue
                        seg = _LS_clip([a_p, b_p])
                        t_min = min(0.25, 1e-4 / elen)
                        mids: List[Tuple[float, float, float, float]] = []
                        for ci in split_tree.query(seg.buffer(1.5e-3)):
                            qx, qy = split_pts_2d[int(ci)]
                            if (qx, qy) == a_p or (qx, qy) == b_p:
                                continue
                            tp = ((qx - a_p[0]) * dx_e + (qy - a_p[1]) * dy_e) / (elen * elen)
                            if t_min < tp < 1.0 - t_min:
                                dp = seg.distance(ShapelyPoint(qx, qy))
                                if dp <= 5e-4:
                                    mids.append((tp, dp, qx, qy))
                        mids.sort(key=lambda sp_m: sp_m[0])
                        kept_m: List[Tuple[float, float, float, float]] = []
                        for sp_m in mids:
                            if not kept_m or sp_m[0] - kept_m[-1][0] > t_min:
                                kept_m.append(sp_m)
                            elif sp_m[1] < kept_m[-1][1]:
                                kept_m[-1] = sp_m
                        inter_p = [(qx, qy) for _, _, qx, qy in kept_m]
                        if rev:
                            inter_p.reverse()
                        out_r.extend(inter_p)
                    out_r.append(out_r[0])
                    return out_r

                def _design_z(px: float, py: float, a: Point3D, b: Point3D, c: Point3D) -> float:
                    denom = (b.y - c.y) * (a.x - c.x) + (c.x - b.x) * (a.y - c.y)
                    if abs(denom) <= 1e-12:
                        return (a.z + b.z + c.z) / 3.0
                    w0 = ((b.y - c.y) * (px - c.x) + (c.x - b.x) * (py - c.y)) / denom
                    w1 = ((c.y - a.y) * (px - c.x) + (a.x - c.x) * (py - c.y)) / denom
                    w2 = 1.0 - w0 - w1
                    return w0 * a.z + w1 * b.z + w2 * c.z

                def _boundary_snap_tz(px: float, py: float) -> Optional[float]:
                    tz_d = surf_svc.query_elevation(clip_tin, px, py)
                    if tz_d is not None:
                        return float(tz_d)
                    # tiny 1mm boundary snap for vertices right on footprint edge
                    for ox, oy in ((1e-3, 0.0), (-1e-3, 0.0), (0.0, 1e-3), (0.0, -1e-3)):
                        tz_s = surf_svc.query_elevation(clip_tin, px + ox, py + oy)
                        if tz_s is not None:
                            return float(tz_s)
                    return None

                new_verts: List[Point3D] = []
                new_v_map: Dict[Tuple[int, int, int], int] = {}
                new_tris: List[_TinTri] = []
                new_tags: List[bool] = []
                cap_down = bool(getattr(tin, "_cap_outward_down", dir_norm == "up"))

                def _emit_cv(x: float, y: float, z: float) -> int:
                    tz_s = _boundary_snap_tz(x, y)
                    if tz_s is not None and z > tz_s:
                        z = tz_s
                    key = (int(round(x * 1000.0)), int(round(y * 1000.0)), int(round(z * 1000.0)))
                    idx = new_v_map.get(key)
                    if idx is None:
                        idx = len(new_verts)
                        new_verts.append(Point3D(x=key[0] / 1000.0, y=key[1] / 1000.0, z=key[2] / 1000.0))
                        new_v_map[key] = idx
                    return idx

                pit_clip_warnings: List[str] = []
                for pg, pa, pb, pc, is_cap, orig_nz in clipped_entries:
                    if pg.area <= 1e-9:
                        # Preserve valid vertical/near-vertical wall triangles kept in Pass 1
                        ids_v = [
                            _emit_cv(pa.x, pa.y, pa.z),
                            _emit_cv(pb.x, pb.y, pb.z),
                            _emit_cv(pc.x, pc.y, pc.z),
                        ]
                        if len(set(ids_v)) == 3:
                            new_tris.append(_TinTri(i=ids_v[0], j=ids_v[1], k=ids_v[2]))
                            new_tags.append(is_cap)
                        continue
                    sub_ext = _sub_ring([(float(c[0]), float(c[1])) for c in pg.exterior.coords])
                    if len(sub_ext) < 4:
                        continue
                    sub_holes = [
                        hc for h in pg.interiors
                        if len(hc := _sub_ring([(float(c[0]), float(c[1])) for c in h.coords])) >= 4
                    ]
                    spg = ShapelyPolygon(sub_ext, sub_holes)
                    if not spg.is_valid:
                        spg = spg.buffer(0)
                    for vpg in _extract_clip_polys(spg):
                        vp_prep = _prep_clip(vpg)
                        for ctri in _extract_clip_polys(_cdt_clip(vpg)):
                            if not vp_prep.covers(ctri.representative_point()):
                                continue
                            pts = list(ctri.exterior.coords)[:-1]
                            if len(pts) != 3:
                                continue
                            ids = [
                                _emit_cv(float(px), float(py), _design_z(float(px), float(py), pa, pb, pc))
                                for px, py in pts
                            ]
                            if len(set(ids)) < 3:
                                continue
                            q0, q1, q2 = new_verts[ids[0]], new_verts[ids[1]], new_verts[ids[2]]
                            nz_new = (q1.x - q0.x) * (q2.y - q0.y) - (q1.y - q0.y) * (q2.x - q0.x)
                            if is_cap:
                                if (cap_down and nz_new > 0.0) or ((not cap_down) and nz_new < 0.0):
                                    ids[1], ids[2] = ids[2], ids[1]
                            elif orig_nz * nz_new < 0.0:
                                ids[1], ids[2] = ids[2], ids[1]
                            new_tris.append(_TinTri(i=ids[0], j=ids[1], k=ids[2]))
                            new_tags.append(is_cap)

                if not new_tris:
                    raise ValueError(
                        "Projected pit surface lies outside terrain coverage after conformal clipping; "
                        "no valid terrain-bounded triangles remain."
                    )
                tin.vertices = new_verts
                tin.triangles = new_tris
                tin._tri_is_cap = new_tags
                # Non-tautological exact expected cap area: (cap_ring_poly ∩ terrain_footprint).area
                cap_ring_src = rings_3d[0] if dir_norm == "up" else rings_3d[-1]
                if cap_was_clipped:
                    if getattr(tin, "_expected_cap_area_m2", None) is not None:
                        tin._expected_cap_area_m2_pre_clip = tin._expected_cap_area_m2
                    try:
                        cap_pg = ShapelyPolygon([(p[0], p[1]) for p in cap_ring_src])
                        if not cap_pg.is_valid:
                            cap_pg = cap_pg.buffer(0)
                        tin._expected_cap_area_m2 = float(cap_pg.intersection(terrain_footprint).area)
                    except Exception as _cap_exc:
                        tin._expected_cap_area_m2 = None
                        pit_clip_warnings.append(
                            f"Failed to compute clipped expected cap area: {_cap_exc}"
                        )
                    tin._cap_coverage_basis = "clipped_to_terrain_footprint"
                if hasattr(tin, "_compute_bounds"):
                    tin._compute_bounds()

            # SIX-05: Shared-edge 1-to-4 midpoint subdivision & clamp pass on any triangle
            # whose interior penetrates terrain (fixes both edge-midpoint and centroid bridging).
            _bary_samples = (
                (1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0),
                (0.5, 0.5, 0.0),
                (0.0, 0.5, 0.5),
                (0.5, 0.0, 0.5),
                (0.5, 0.25, 0.25),
                (0.25, 0.5, 0.25),
                (0.25, 0.25, 0.5),
            )
            from .surface_service import Triangle as _RefTri

            for _pass in range(4):
                # Identify penetrating triangles and edges first so adjacent triangles stay crack-free.
                split_edges: Dict[Tuple[int, int], int] = {}
                pen_flags: List[bool] = []
                for tri in tin.triangles:
                    a, b, c = tin.vertices[tri.i], tin.vertices[tri.j], tin.vertices[tri.k]
                    is_pen = False
                    for w0, w1, w2 in _bary_samples:
                        sx = w0 * a.x + w1 * b.x + w2 * c.x
                        sy = w0 * a.y + w1 * b.y + w2 * c.y
                        sz = w0 * a.z + w1 * b.z + w2 * c.z
                        tz = surf_svc.query_elevation(clip_tin, sx, sy)
                        if tz is not None and sz - float(tz) > 5e-4:
                            is_pen = True
                            break
                    pen_flags.append(is_pen)

                if not any(pen_flags):
                    break

                def _get_mid(u: int, v: int) -> int:
                    key = (u, v) if u < v else (v, u)
                    if key in split_edges:
                        return split_edges[key]
                    pu, pv = tin.vertices[u], tin.vertices[v]
                    mx, my, mz = 0.5 * (pu.x + pv.x), 0.5 * (pu.y + pv.y), 0.5 * (pu.z + pv.z)
                    tz_m = surf_svc.query_elevation(clip_tin, mx, my)
                    if tz_m is not None and mz > float(tz_m):
                        mz = float(tz_m)
                    idx_m = len(tin.vertices)
                    tin.vertices.append(Point3D(x=mx, y=my, z=mz))
                    split_edges[key] = idx_m
                    return idx_m

                if len(tin.triangles) < 6000:
                    for is_pen, tri in zip(pen_flags, tin.triangles):
                        if is_pen:
                            _get_mid(tri.i, tri.j)
                            _get_mid(tri.j, tri.k)
                            _get_mid(tri.k, tri.i)

                orig_ref_tags = list(getattr(tin, "_tri_is_cap", [False] * len(tin.triangles)))
                refined_tris = []
                refined_tags = []
                for ti, tri in enumerate(tin.triangles):
                    is_cap = orig_ref_tags[ti] if ti < len(orig_ref_tags) else False
                    i0, i1, i2 = tri.i, tri.j, tri.k
                    e01 = split_edges.get((i0, i1) if i0 < i1 else (i1, i0))
                    e12 = split_edges.get((i1, i2) if i1 < i2 else (i2, i1))
                    e20 = split_edges.get((i2, i0) if i2 < i0 else (i0, i2))
                    cnt = int(e01 is not None) + int(e12 is not None) + int(e20 is not None)
                    if cnt == 3:
                        refined_tris.extend([
                            _RefTri(i=i0, j=e01, k=e20),
                            _RefTri(i=e01, j=i1, k=e12),
                            _RefTri(i=e20, j=e12, k=i2),
                            _RefTri(i=e01, j=e12, k=e20),
                        ])
                        refined_tags.extend([is_cap] * 4)
                    elif cnt == 2:
                        # Rotate so missing edge is (a, b)
                        if e01 is None:
                            a, b, c, mbc, mca = i0, i1, i2, e12, e20
                        elif e12 is None:
                            a, b, c, mbc, mca = i1, i2, i0, e20, e01
                        else:
                            a, b, c, mbc, mca = i2, i0, i1, e01, e12
                        refined_tris.extend([
                            _RefTri(i=a, j=b, k=mbc),
                            _RefTri(i=a, j=mbc, k=mca),
                            _RefTri(i=mca, j=mbc, k=c),
                        ])
                        refined_tags.extend([is_cap] * 3)
                    elif cnt == 1:
                        if e01 is not None:
                            a, b, c, m = i0, i1, i2, e01
                        elif e12 is not None:
                            a, b, c, m = i1, i2, i0, e12
                        else:
                            a, b, c, m = i2, i0, i1, e20
                        refined_tris.extend([
                            _RefTri(i=a, j=m, k=c),
                            _RefTri(i=m, j=b, k=c),
                        ])
                        refined_tags.extend([is_cap] * 2)
                    else:
                        refined_tris.append(tri)
                        refined_tags.append(is_cap)
                tin.triangles = refined_tris
                tin._tri_is_cap = refined_tags
                if not split_edges:
                    break
            # Final strict clearance clamp: if any triangle still bridges a sharp ridge/apex
            # below tolerance after subdivision, depress its highest vertex by the tiny residual.
            for _clamp_pass in range(2):
                vert_drop: Dict[int, float] = {}
                for tri in tin.triangles:
                    a, b, c = tin.vertices[tri.i], tin.vertices[tri.j], tin.vertices[tri.k]
                    for w0, w1, w2 in _bary_samples:
                        sx = w0 * a.x + w1 * b.x + w2 * c.x
                        sy = w0 * a.y + w1 * b.y + w2 * c.y
                        sz = w0 * a.z + w1 * b.z + w2 * c.z
                        tz = surf_svc.query_elevation(clip_tin, sx, sy)
                        if tz is not None:
                            diff = sz - float(tz)
                            if diff > 5e-4:
                                for vi in (tri.i, tri.j, tri.k):
                                    vert_drop[vi] = max(vert_drop.get(vi, 0.0), diff + 1e-4)
                if not vert_drop:
                    break
                for vi, drop_m in vert_drop.items():
                    pv = tin.vertices[vi]
                    tin.vertices[vi] = Point3D(x=pv.x, y=pv.y, z=pv.z - drop_m)
            if hasattr(tin, "_compute_bounds"):
                tin._compute_bounds()

            for v in tin.vertices:
                tz = surf_svc.query_elevation(clip_tin, v.x, v.y)
                if tz is not None:
                    diff = v.z - float(tz)
                    if diff > 1e-3:
                        vertices_above_terrain += 1
                        if diff > max_z_above_terrain_m:
                            max_z_above_terrain_m = diff
                            worst_clearance_point = [round(v.x, 3), round(v.y, 3), round(v.z, 3), round(float(tz), 3)]

            # SIX-05: Audit triangle interiors (centroid + edge midpoints + quarter-barycentric points)!
            for tri in tin.triangles:
                a, b, c = tin.vertices[tri.i], tin.vertices[tri.j], tin.vertices[tri.k]
                for w0, w1, w2 in _bary_samples:
                    sx = w0 * a.x + w1 * b.x + w2 * c.x
                    sy = w0 * a.y + w1 * b.y + w2 * c.y
                    sz = w0 * a.z + w1 * b.z + w2 * c.z
                    tz = surf_svc.query_elevation(clip_tin, sx, sy)
                    if tz is not None:
                        diff = sz - float(tz)
                        if diff > 1e-3:
                            interior_samples_above_terrain += 1
                            if diff > max_z_above_terrain_m:
                                max_z_above_terrain_m = diff
                                worst_clearance_point = [round(sx, 3), round(sy, 3), round(sz, 3), round(float(tz), 3)]

        surf_id = surf_svc.save_surface(tin, site_id, source_type="pit_design")
        self.db.commit()

        pit_warnings: List[str] = list(locals().get("pit_clip_warnings", []))
        carved_surface_id = None
        if carve_into_surface_id and rings_3d:
            # H-06 / GEO-8-04: Always carve using the CREST (daylight) ring clipped to terrain_footprint
            # preserving MultiPolygon lobes and interior holes (no truncation to _largest_polygon).
            crest_ring = rings_3d[0] if dir_norm == "down" else rings_3d[-1]
            carve_ring_2d = [[p[0], p[1]] for p in crest_ring]
            carve_geom = None
            if terrain_footprint is not None and not terrain_footprint.is_empty:
                try:
                    cpg = ShapelyPolygon([(p[0], p[1]) for p in crest_ring])
                    if not cpg.is_valid:
                        cpg = cpg.buffer(0)
                    clipped_c = cpg.intersection(terrain_footprint)
                    if clipped_c is not None and not clipped_c.is_empty and clipped_c.area > 1e-9:
                        carve_geom = clipped_c
                except Exception as _carve_exc:
                    pit_warnings.append(
                        f"Crest carve footprint clipping failed ({_carve_exc}); falling back to unclipped crest ring."
                    )
            carve_res = self.carve_pit_into_surface(
                site_id=site_id,
                base_surface_id=carve_into_surface_id,
                pit_surface_id=surf_id,
                outer_ring_2d=None if carve_geom is not None else carve_ring_2d,
                outer_boundary_geom=carve_geom,
                name=f"Excavated Topography ({name_prefix})",
            )
            carved_surface_id = carve_res["surface_id"]

        # Geotechnical & volumetric summary: exact triangle-pair prismoidal integration when terrain-clipped (GEO-9-03).
        top_area_m2 = max(all_ring_areas) if all_ring_areas else 0.0
        base_area_m2 = min(all_ring_areas) if all_ring_areas else 0.0
        all_zs = [v.z for v in tin.vertices] if tin.vertices else [base_z]
        min_z = float(min(all_zs))
        max_z = float(max(all_zs))
        pit_depth_m = abs(max_z - min_z)
        prism_vol: Optional[Dict[str, Any]] = None
        if clip_tin is not None:
            prism_vol = self._integrate_tin_prismoidal_volume(tin, clip_tin, surf_svc)
            excav_bcm = float(prism_vol["cut_bcm"])
            if prism_vol["footprint_coverage_ratio"] < 0.99:
                pit_warnings.append(
                    f"Partial terrain coverage ({prism_vol['footprint_coverage_ratio'] * 100:.1f}%) "
                    "for clipped prismoidal volume integration."
                )
        else:
            excav_bcm = sum(
                (dh / 6.0) * (a0 + 4.0 * amid + a1)
                for a0, amid, a1, dh in bench_frustums
            )
        horiz_step = dx_face + berm_width_m
        osa_deg = (
            math.degrees(math.atan2(bench_height_m, max(0.1, horiz_step)))
            if actual_benches_projected > 1
            else batter_angle_deg
        )

        tri_is_cap = list(getattr(tin, "_tri_is_cap", []))
        if len(tri_is_cap) == len(tin.triangles):
            wall_indices = [ti for ti, is_c in enumerate(tri_is_cap) if not is_c]
            cap_indices = [ti for ti, is_c in enumerate(tri_is_cap) if is_c]
        else:
            wall_indices = list(range(len(tin.triangles)))
            cap_indices = []
        winding_audit = self._audit_tin_winding(
            tin,
            floor_cap_triangle_indices=cap_indices,
            wall_triangle_count=len(wall_indices),
            wall_triangle_indices=wall_indices,
            cap_outward_down=bool(getattr(tin, "_cap_outward_down", dir_norm == "up")),
            expected_cap_area_m2=getattr(tin, "_expected_cap_area_m2", None),
        )
        winding_audit["cap_coverage_basis"] = getattr(tin, "_cap_coverage_basis", "full_cap")
        if getattr(tin, "_expected_cap_area_m2_pre_clip", None) is not None:
            winding_audit["expected_cap_area_m2_pre_clip"] = round(float(tin._expected_cap_area_m2_pre_clip), 3)

        geometry_audit = {
            "direction": dir_norm,
            "requested_benches": num_benches,
            "benches_projected": actual_benches_projected,
            "pinched_out": pinched_out,
            "daylight_reached": daylight_reached,
            "vertices_above_terrain": vertices_above_terrain,
            "interior_samples_above_terrain": interior_samples_above_terrain,
            "max_z_above_terrain_m": round(max_z_above_terrain_m, 4),
            "worst_clearance_point": worst_clearance_point,
            "outside_terrain_vertices": outside_terrain_vertices,
            "triangles_dropped_outside_terrain": triangles_dropped_outside,
            "triangles_clipped_to_terrain": triangles_clipped_to_terrain,
            "base_terrain_mismatch_m": round(base_mismatch_max, 3),
            "raw_base_mean_z": round(mean_raw_z, 3),
            "min_z": round(min_z, 3),
            "max_z": round(max_z, 3),
            **winding_audit,
            "volume_basis": (
                "exact_tin_prismoidal_clipped" if clip_tin is not None else "unclipped_frustum"
            ),
            **(
                {
                    "cut_bcm": prism_vol["cut_bcm"],
                    "fill_bcm": prism_vol["fill_bcm"],
                    "net_bcm": prism_vol["net_bcm"],
                    "footprint_coverage_ratio": prism_vol["footprint_coverage_ratio"],
                }
                if prism_vol is not None
                else {}
            ),
        }

        return {
            "surface_id": surf_id,
            "surface_name": tin.name,
            "carved_surface_id": carved_surface_id,
            "strings_created": len(created_strings),
            "direction": dir_norm,
            "requested_benches": num_benches,
            "benches_projected": actual_benches_projected,
            "pinched_out": pinched_out,
            "triangle_count": tin.triangle_count,
            "string_ids": [s.string_id for s in created_strings],
            "overall_slope_angle_deg": round(osa_deg, 1),
            "ramp_audit": ramp_audit,
            "geometry_audit": geometry_audit,
            "pit_depth_m": round(pit_depth_m, 1),
            "top_area_ha": round(top_area_m2 / 10000.0, 2),
            "base_area_ha": round(base_area_m2 / 10000.0, 2),
            "excavation_volume_bcm": round(excav_bcm, 1),
            "ramp_length_m": round(ramp_length_m, 1),
            "ramp_gradient_pct": measured_overall_grade_pct if ramp_width_m > 0 else 0.0,
            "slope_domains_applied": len(domains),
            **({"warnings": pit_warnings} if pit_warnings else {}),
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
        from .spatial_validation import validate_vertices_bounded
        validate_vertices_bounded(boundary_vertices, label="slice boundary vertex")
        bench_h = max(0.5, float(top_rl) - float(bottom_rl))
        mid_rl = 0.5 * (float(top_rl) + float(bottom_rl))

        pts_2d = [(float(v[0]), float(v[1])) for v in boundary_vertices]
        boundary_poly = ShapelyPolygon(pts_2d)
        if not boundary_poly.is_valid:
            boundary_poly = boundary_poly.buffer(0)
        boundary_poly = self._largest_polygon(boundary_poly)
        if boundary_poly is None or boundary_poly.is_empty:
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

                    # Interrogate overlapping blocks using exact polygon containment (M7)
                    from shapely.prepared import prep as _prep_blk
                    wp_prep = _prep_blk(world_poly)
                    q_accum: Dict[str, List[Tuple[float, float]]] = {}
                    dens_samples: List[float] = []
                    for blk in bm_blocks:
                        if (
                            wminx <= blk.centroid_x <= wmaxx
                            and wminy <= blk.centroid_y <= wmaxy
                            and wp_prep.covers(ShapelyPoint(blk.centroid_x, blk.centroid_y))
                        ):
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
        """Project upward waste dump lifts and calculate loose/bank capacity (prismoidal, top-capped)."""
        if len(toe_vertices) < 3:
            raise ValueError("Dump footprint requires at least 3 vertices")
        from .spatial_validation import (
            validate_coord_finite_bounded,
            validate_finite_positive,
            validate_vertices_bounded,
        )
        validate_vertices_bounded(toe_vertices, label="dump toe vertex")
        if not isinstance(num_lifts, int) or isinstance(num_lifts, bool) or num_lifts < 1:
            raise ValueError(f"num_lifts must be an integer >= 1, got {num_lifts!r}")
        lift_height_m = validate_finite_positive(lift_height_m, label="lift_height_m")
        swell_factor = validate_finite_positive(swell_factor, label="swell_factor")
        batter_angle_deg = validate_coord_finite_bounded(batter_angle_deg, label="batter_angle_deg", max_abs=90.0)
        berm_width_m = validate_coord_finite_bounded(berm_width_m, label="berm_width_m")
        if berm_width_m < 0.0:
            raise ValueError(f"berm_width_m cannot be negative, got {berm_width_m}")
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
            top_poly = self._largest_polygon(top_poly)
            if top_poly is None:
                break
            mid_poly = cur_poly.buffer(-0.5 * dx_face, join_style=2, mitre_limit=5.0)
            mid_lg = self._largest_polygon(mid_poly) if not mid_poly.is_empty else None
            a0 = float(cur_poly.area)
            a1 = float(top_poly.area)
            amid = float(mid_lg.area) if mid_lg is not None else 0.25 * (a0 + a1 + 2.0 * math.sqrt(max(0.0, a0 * a1)))
            loose_m3 = (lift_height_m / 6.0) * (a0 + 4.0 * amid + a1)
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
            if berm_width_m > 1e-6:
                berm_poly = top_poly.buffer(-berm_width_m, join_style=2, mitre_limit=5.0)
                if berm_poly.is_empty:
                    break
                berm_poly = self._largest_polygon(berm_poly)
                if berm_poly is None:
                    break
                cur_poly = berm_poly
                if l < num_lifts:
                    ext_b = list(berm_poly.exterior.coords)[:-1]
                    rings_3d.append([(float(x), float(y), cur_z) for x, y in ext_b])
            else:
                cur_poly = top_poly

        if len(rings_3d) < 2 or not lifts_summary:
            return {
                "surface_id": None,
                "lifts": [],
                "pinched_out": True,
                "total_loose_m3": 0.0,
                "total_bank_m3": 0.0,
                "warnings": ["Dump footprint pinched out before completing a single lift."],
            }

        tin = self._stitch_rings_to_tin(
            rings_3d,
            name=f"{name_prefix}_DumpShell_{len(lifts_summary)}L",
            surface_type=SurfaceType.DUMP_DESIGN.value,
            cap_floor_ring=True,
        )
        surf_id = SurfaceService(self.db).save_surface(tin, site_id, source_type="dump_design")
        self.db.commit()
        return {
            "surface_id": surf_id,
            "lifts": lifts_summary,
            "pinched_out": len(lifts_summary) < num_lifts,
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
        from .spatial_validation import validate_vertices_bounded
        validate_vertices_bounded([start, end], label="section endpoint")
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
        surfs_db = q_surfs.limit(20).all()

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
                z = surf_svc.query_elevation(tin, px, py)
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
                is_coal = False
                if isinstance(a.slice_states, list) and a.slice_states:
                    is_coal = bool(a.slice_states[0].get("is_coal", False))
                area_rects.append(
                    {
                        "area_id": a.area_id,
                        "name": a.name,
                        "is_coal": is_coal,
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

    # =========================================================================
    # GEO-MODEL -> MINING MODEL & CUT/FILL SURFACE VOLUMES
    # =========================================================================

    def compute_cut_fill_volume(
        self,
        site_id: str,
        base_surface_id: str,
        design_surface_id: str,
        boundary_vertices: Optional[List[List[float]]] = None,
        grid_spacing_m: float = 35.0,
    ) -> Dict[str, Any]:
        """Compute Cut, Fill, Net BCM, and Max Depth between two TIN surfaces (e.g., Topo vs Pit Shell)."""
        from shapely.geometry import Point as ShapelyPoint
        from shapely.prepared import prep

        surf_svc = SurfaceService(self.db)
        base_tin = surf_svc.load_surface(base_surface_id)
        des_tin = surf_svc.load_surface(design_surface_id)
        if not base_tin or not des_tin:
            raise ValueError("Both base_surface_id and design_surface_id must exist")

        b_mn, b_mx = base_tin.get_extent()
        d_mn, d_mx = des_tin.get_extent()
        min_x = max(b_mn.x, d_mn.x)
        max_x = min(b_mx.x, d_mx.x)
        min_y = max(b_mn.y, d_mn.y)
        max_y = min(b_mx.y, d_mx.y)

        pp = None
        poly = None
        if boundary_vertices is not None:
            if isinstance(boundary_vertices, list):
                from .spatial_validation import validate_vertices_bounded
                if len(boundary_vertices) >= 1 and isinstance(boundary_vertices[0], (list, tuple)):
                    validate_vertices_bounded(boundary_vertices, label="cut/fill boundary vertex")
            poly, pp = SurfaceService._normalize_boundary(boundary_vertices)
            if poly is None or poly.is_empty or poly.area <= 1e-9:
                return {
                    "base_surface": base_tin.name,
                    "design_surface": des_tin.name,
                    "cut_volume_bcm": 0.0,
                    "fill_volume_bcm": 0.0,
                    "net_volume_bcm": 0.0,
                    "plan_area_m2": 0.0,
                    "plan_area_ha": 0.0,
                    "max_cut_depth_m": 0.0,
                    "max_fill_height_m": 0.0,
                    "sample_cells": 0,
                }
            bx0, by0, bx1, by1 = poly.bounds
            min_x = max(min_x, bx0)
            max_x = min(max_x, bx1)
            min_y = max(min_y, by0)
            max_y = min(max_y, by1)

        if max_x <= min_x or max_y <= min_y:
            return {
                "base_surface": base_tin.name,
                "design_surface": des_tin.name,
                "cut_volume_bcm": 0.0,
                "fill_volume_bcm": 0.0,
                "net_volume_bcm": 0.0,
                "plan_area_m2": 0.0,
                "plan_area_ha": 0.0,
                "max_cut_depth_m": 0.0,
                "max_fill_height_m": 0.0,
                "sample_cells": 0,
            }

        # Integrate full footprint including exact clipped boundary edge cells (GEO-7-03, GEO-9-02).
        from shapely.geometry import box as _sh_box
        from .spatial_validation import validate_grid_cell_budget

        step = max(5.0, float(grid_spacing_m))
        validate_grid_cell_budget(min_x, max_x, min_y, max_y, step)
        x_bounds: List[Tuple[float, float]] = []
        xc = min_x
        while xc < max_x - 1e-9:
            xn = min(max_x, xc + step)
            x_bounds.append((xc, xn))
            xc = xn
        y_bounds: List[Tuple[float, float]] = []
        yc = min_y
        while yc < max_y - 1e-9:
            yn = min(max_y, yc + step)
            y_bounds.append((yc, yn))
            yc = yn

        cut_vol = fill_vol = max_cut = max_fill = area_m2 = 0.0
        cells = 0
        for x0, x1 in x_bounds:
            for y0, y1 in y_bounds:
                pieces: List[Tuple[float, float, float]] = []
                if poly is not None:
                    cell_box = _sh_box(x0, y0, x1, y1)
                    if pp is not None and not pp.intersects(cell_box):
                        continue
                    if pp is not None and pp.covers(cell_box):
                        pieces.append(((x1 - x0) * (y1 - y0), 0.5 * (x0 + x1), 0.5 * (y0 + y1)))
                    else:
                        clipped = poly.intersection(cell_box)
                        if clipped.is_empty or clipped.area <= 1e-9:
                            continue
                        sub_geoms = (
                            [clipped]
                            if clipped.geom_type == "Polygon"
                            else [g for g in getattr(clipped, "geoms", []) if g.geom_type == "Polygon"]
                        )
                        for sg in sub_geoms:
                            if sg.area <= 1e-9:
                                continue
                            cent = sg.centroid
                            pt_s = cent if sg.covers(cent) else sg.representative_point()
                            pieces.append((float(sg.area), float(pt_s.x), float(pt_s.y)))
                else:
                    pieces.append(((x1 - x0) * (y1 - y0), 0.5 * (x0 + x1), 0.5 * (y0 + y1)))
                for cell_area, px, py in pieces:
                    zb = surf_svc.query_elevation(base_tin, px, py)
                    zd = surf_svc.query_elevation(des_tin, px, py)
                    if zb is None or zd is None:
                        continue
                    cells += 1
                    area_m2 += cell_area
                    dz = float(zb) - float(zd)
                    if dz > 0:
                        cut_vol += dz * cell_area
                        max_cut = max(max_cut, dz)
                    elif dz < 0:
                        fill_vol += (-dz) * cell_area
                        max_fill = max(max_fill, -dz)
        return {
            "base_surface": base_tin.name,
            "design_surface": des_tin.name,
            "cut_volume_bcm": round(cut_vol, 1),
            "fill_volume_bcm": round(fill_vol, 1),
            "net_volume_bcm": round(cut_vol - fill_vol, 1),
            "plan_area_m2": round(area_m2, 1),
            "plan_area_ha": round(area_m2 / 10000.0, 2),
            "max_cut_depth_m": round(max_cut, 2),
            "max_fill_height_m": round(max_fill, 2),
            "sample_cells": cells,
        }

    def generate_mining_model_from_geomodel(
        self,
        site_id: str,
        boundary_vertices: List[List[float]],
        azimuth_deg: float = 0.0,
        strip_width_m: float = 200.0,
        block_length_m: float = 300.0,
        seam_names: Optional[List[str]] = None,
        top_surface_id: Optional[str] = None,
        bench_height_m: float = 25.0,
        min_coal_thickness_m: float = 0.6,
        roof_loss_m: float = 0.05,
        floor_loss_m: float = 0.05,
        roof_dilution_m: float = 0.05,
        floor_dilution_m: float = 0.05,
        ob_density: float = 2.30,
        coal_density: float = 1.38,
        dilution_density: float = 2.35,
        dilution_ash: float = 75.0,
        name_prefix: str = "S",
        replace_existing: bool = False,
        auto_precedence: bool = True,
    ) -> Dict[str, Any]:
        """
        Geo-Model -> Mining Model workflow:
        Clips a pit/panel polygon into oriented strips x blocks, queries Topography + stratigraphic
        seam surfaces (or borehole IDW if seam TINs not built yet), applies mining loss & dilution,
        and generates multi-bench Waste + Coal ActivityArea blocks ready for OR-Tools scheduling.
        """
        import numpy as np
        from ..routers.precedence_router import AutoPrecedenceRequest, auto_generate_precedence
        from ..services.seam_modeling_service import SeamModelingService

        if len(boundary_vertices) < 3:
            raise ValueError("Boundary polygon requires at least 3 vertices")

        pts_2d = [(float(v[0]), float(v[1])) for v in boundary_vertices]
        boundary_poly = ShapelyPolygon(pts_2d)
        if not boundary_poly.is_valid:
            boundary_poly = boundary_poly.buffer(0)
        boundary_poly = self._largest_polygon(boundary_poly)
        if boundary_poly is None or boundary_poly.is_empty:
            raise ValueError("Invalid boundary polygon")

        if replace_existing:
            self.db.query(ActivityArea).filter(ActivityArea.site_id == site_id).delete()
            self.db.flush()

        surf_svc = SurfaceService(self.db)
        topo_tin = None
        if top_surface_id:
            topo_tin = surf_svc.load_surface(top_surface_id)
        else:
            trow = (
                self.db.query(Surface)
                .filter(Surface.site_id == site_id, Surface.surface_type == SurfaceType.TERRAIN.value)
                .order_by(Surface.created_at.desc())
                .first()
            )
            if trow:
                topo_tin = surf_svc.load_surface(trow.surface_id)

        # Resolve coal seams & modeled Roof/Floor TINs
        available_seams = SeamModelingService(self.db).list_seams(site_id)
        target_seams = seam_names or [s["seam_name"] for s in available_seams if s.get("hole_count", 0) >= 3][:4]

        seam_pairs: List[Tuple[str, Any, Any]] = []
        for sname in target_seams:
            r_row = (
                self.db.query(Surface)
                .filter(
                    Surface.site_id == site_id,
                    Surface.surface_type == SurfaceType.SEAM_ROOF.value,
                    Surface.seam_name == sname,
                )
                .order_by(Surface.created_at.desc())
                .first()
            )
            f_row = (
                self.db.query(Surface)
                .filter(
                    Surface.site_id == site_id,
                    Surface.surface_type == SurfaceType.SEAM_FLOOR.value,
                    Surface.seam_name == sname,
                )
                .order_by(Surface.created_at.desc())
                .first()
            )
            if r_row and f_row:
                rtin = surf_svc.load_surface(r_row.surface_id)
                ftin = surf_svc.load_surface(f_row.surface_id)
                if rtin and ftin:
                    seam_pairs.append((sname, rtin, ftin))

        # Order seams top-down by mean roof elevation
        def _mean_z(tin) -> float:
            return sum(v.z for v in tin.vertices) / max(1, len(tin.vertices)) if tin and tin.vertices else 0.0

        seam_pairs.sort(key=lambda item: _mean_z(item[1]), reverse=True)

        # Fallback borehole IDW cache per seam + collar elevation
        collars = self.db.query(BoreholeCollar).filter(BoreholeCollar.site_id == site_id).all()
        col_map = {c.collar_id: c for c in collars}
        bh_pts = [(c.easting, c.northing, c.elevation) for c in collars]
        seam_qual_pts: Dict[str, List[Tuple[float, float, float, float]]] = {}
        if collars:
            ivs_q = (
                self.db.query(BoreholeInterval)
                .filter(BoreholeInterval.collar_id.in_(list(col_map.keys())), BoreholeInterval.seam_name.isnot(None))
                .all()
            )
            for iv in ivs_q:
                col = col_map.get(iv.collar_id)
                if not col or not iv.seam_name:
                    continue
                qv = iv.quality_vector or {}
                ash_v = float(qv.get("Ash_ADB", qv.get("Ash", 9.0)))
                cv_v = float(qv.get("CV_ARB", qv.get("CV", 21.5)))
                seam_qual_pts.setdefault(iv.seam_name, []).append((col.easting, col.northing, ash_v, cv_v))

        def _idw_xy(pts_list, px: float, py: float, idx_val: int, default_v: float) -> float:
            if not pts_list:
                return default_v
            num = den = 0.0
            for pt in pts_list:
                d2 = (pt[0] - px) ** 2 + (pt[1] - py) ** 2
                if d2 < 1.0:
                    return float(pt[idx_val])
                w = 1.0 / d2
                num += w * float(pt[idx_val])
                den += w
            return num / den if den > 0 else default_v

        # Resolve Activities & MaterialTypes
        act_ob = (
            self.db.query(Activity)
            .filter(Activity.site_id == site_id, Activity.name.ilike("%Overburden%"))
            .first()
        ) or self.db.query(Activity).filter(Activity.site_id == site_id).first()
        if not act_ob:
            act_ob = Activity(site_id=site_id, name="Overburden Stripping", moves_material=True, required_haulage=True)
            self.db.add(act_ob)
            self.db.flush()

        act_coal = (
            self.db.query(Activity)
            .filter(Activity.site_id == site_id, Activity.name.ilike("%Coal%"))
            .first()
        )
        if not act_coal:
            act_coal = Activity(site_id=site_id, name="Coal Coaling", moves_material=True, required_haulage=True)
            self.db.add(act_coal)
            self.db.flush()

        mat_waste = (
            self.db.query(MaterialType)
            .filter(MaterialType.site_id == site_id, MaterialType.reporting_group == "Waste")
            .first()
        )
        if not mat_waste:
            mat_waste = MaterialType(site_id=site_id, name="Overburden Sandstone", category="Waste", reporting_group="Waste", default_density=ob_density)
            self.db.add(mat_waste)
            self.db.flush()

        mat_coal = (
            self.db.query(MaterialType)
            .filter(MaterialType.site_id == site_id, MaterialType.reporting_group == "Coal")
            .first()
        )
        if not mat_coal:
            mat_coal = MaterialType(site_id=site_id, name="ROM Thermal Coal", category="ROM", reporting_group="Coal", default_density=coal_density)
            self.db.add(mat_coal)
            self.db.flush()

        # Rotate boundary to strip axis and slice into oriented strip x panel polygons
        theta = math.radians(azimuth_deg)
        cos_t, sin_t = math.cos(-theta), math.sin(-theta)
        c_lat, s_lat = math.cos(theta), math.sin(theta)
        centroid = boundary_poly.centroid
        cx0, cy0 = centroid.x, centroid.y

        def _rot_to_local(x: float, y: float) -> Tuple[float, float]:
            dx, dy = x - cx0, y - cy0
            return (dx * cos_t - dy * sin_t, dx * sin_t + dy * cos_t)

        def _rot_to_world(lx: float, ly: float) -> Tuple[float, float]:
            return (cx0 + lx * c_lat - ly * s_lat, cy0 + lx * s_lat + ly * c_lat)

        local_poly = ShapelyPolygon([_rot_to_local(x, y) for x, y in boundary_poly.exterior.coords])
        min_lx, min_ly, max_lx, max_ly = local_poly.bounds

        n_strips = max(1, min(20, int(math.ceil((max_lx - min_lx) / strip_width_m))))
        n_panels = max(1, min(20, int(math.ceil((max_ly - min_ly) / block_length_m))))

        created_areas: List[ActivityArea] = []
        tot_waste_bcm = tot_waste_t = tot_coal_t = ash_num = cv_num = 0.0
        coal_blocks = waste_blocks = 0
        loss_tot_m = max(0.0, roof_loss_m + floor_loss_m)
        dil_tot_m = max(0.0, roof_dilution_m + floor_dilution_m)

        for s_idx in range(n_strips):
            x_a = min_lx + s_idx * strip_width_m
            x_b = x_a + strip_width_m
            for p_idx in range(n_panels):
                y_a = min_ly + p_idx * block_length_m
                y_b = y_a + block_length_m
                cell_box = shapely_box(x_a, y_a, x_b, y_b)
                clipped = local_poly.intersection(cell_box)
                if clipped.is_empty or clipped.area < 25.0:
                    continue
                clipped = self._largest_polygon(clipped)
                if clipped is None or clipped.area < 25.0:
                    continue

                w_coords = [_rot_to_world(lx, ly) for lx, ly in list(clipped.exterior.coords)[:-1]]
                wx_c, wy_c = _rot_to_world(clipped.centroid.x, clipped.centroid.y)
                area_m2 = float(clipped.area)
                wxs = [p[0] for p in w_coords]
                wys = [p[1] for p in w_coords]
                size_x = max(10.0, max(wxs) - min(wxs))
                size_y = max(10.0, max(wys) - min(wys))

                topo_z = None
                if topo_tin is not None:
                    topo_z = surf_svc.query_elevation(topo_tin, wx_c, wy_c)
                if topo_z is None:
                    topo_z = _idw_xy(bh_pts, wx_c, wy_c, 2, 1100.0)
                cur_top_z = float(topo_z)
                base_prio = max(5, 40 - s_idx * 4 - p_idx)

                # Extract seams from Geo-Model inside this clipped strip-panel
                horizons: List[Tuple[str, float, float, float, float]] = []
                for sname, rtin, ftin in seam_pairs:
                    rz = surf_svc.query_elevation(rtin, wx_c, wy_c)
                    fz = surf_svc.query_elevation(ftin, wx_c, wy_c)
                    if rz is None or fz is None:
                        continue
                    thk = float(rz) - float(fz)
                    if thk < min_coal_thickness_m:
                        continue
                    ash_v = _idw_xy(seam_qual_pts.get(sname, []), wx_c, wy_c, 2, 8.5)
                    cv_v = _idw_xy(seam_qual_pts.get(sname, []), wx_c, wy_c, 3, 21.8)
                    horizons.append((sname, float(rz), float(fz), ash_v, cv_v))

                # Walk down from Topography through OB benches, coal seams, and interburden
                if not horizons:
                    bh = min(bench_height_m, 20.0)
                    wbcm = area_m2 * bh
                    wt = wbcm * ob_density
                    tot_waste_bcm += wbcm
                    tot_waste_t += wt
                    waste_blocks += 1
                    ar = ActivityArea(
                        site_id=site_id,
                        name=f"{name_prefix}{s_idx+1}-P{p_idx+1}-OB1",
                        activity_id=act_ob.activity_id,
                        elevation_rl=round(cur_top_z, 2),
                        bench_level=f"RL{round(cur_top_z):.0f}",
                        priority=base_prio,
                        geometry={
                            "polygon": [[round(x, 2), round(y, 2)] for x, y in w_coords],
                            "position": [round(wx_c, 2), round(cur_top_z, 2), round(wy_c, 2)],
                            "size": [round(size_x, 2), round(bh, 2), round(size_y, 2)],
                            "bottom_rl": round(cur_top_z - bh, 2),
                            "area_m2": round(area_m2, 1),
                            "volume_bcm": round(wbcm, 1),
                        },
                        slice_count=1,
                        slice_states=[{
                            "slice_index": 0,
                            "tonnes": round(wt, 1),
                            "volume_bcm": round(wbcm, 1),
                            "material": mat_waste.name,
                            "material_type_id": mat_waste.material_type_id,
                            "is_coal": False,
                            "quality_vector": {"Ash": 78.0, "CV": 1.6},
                        }],
                    )
                    self.db.add(ar)
                    created_areas.append(ar)
                    continue

                waste_idx = 0
                for sname, s_roof, s_floor, ash_raw, cv_raw in horizons:
                    gap = max(0.0, cur_top_z - s_roof)
                    if gap >= 1.0:
                        # Split thick overburden into bench lifts (<= bench_height_m)
                        n_lifts = max(1, min(4, int(math.ceil(gap / max(5.0, bench_height_m)))))
                        lift_h = gap / n_lifts
                        for l_i in range(n_lifts):
                            waste_idx += 1
                            z_hi = cur_top_z - l_i * lift_h
                            z_lo = z_hi - lift_h
                            wbcm = area_m2 * lift_h
                            wt = wbcm * ob_density
                            tot_waste_bcm += wbcm
                            tot_waste_t += wt
                            waste_blocks += 1
                            ar_w = ActivityArea(
                                site_id=site_id,
                                name=f"{name_prefix}{s_idx+1}-P{p_idx+1}-OB{waste_idx}",
                                activity_id=act_ob.activity_id,
                                elevation_rl=round(z_hi, 2),
                                bench_level=f"OB-{waste_idx}",
                                priority=base_prio + 5 - l_i,
                                geometry={
                                    "polygon": [[round(x, 2), round(y, 2)] for x, y in w_coords],
                                    "position": [round(wx_c, 2), round(z_hi, 2), round(wy_c, 2)],
                                    "size": [round(size_x, 2), round(lift_h, 2), round(size_y, 2)],
                                    "bottom_rl": round(z_lo, 2),
                                    "area_m2": round(area_m2, 1),
                                    "volume_bcm": round(wbcm, 1),
                                },
                                slice_count=1,
                                slice_states=[{
                                    "slice_index": 0,
                                    "tonnes": round(wt, 1),
                                    "volume_bcm": round(wbcm, 1),
                                    "material": mat_waste.name,
                                    "material_type_id": mat_waste.material_type_id,
                                    "is_coal": False,
                                    "quality_vector": {"Ash": 78.0, "CV": 1.6},
                                }],
                            )
                            self.db.add(ar_w)
                            created_areas.append(ar_w)

                    # Coal Seam Block with Mining Loss & Dilution
                    raw_thk = max(min_coal_thickness_m, s_roof - s_floor)
                    rec_thk = max(0.2, raw_thk - loss_tot_m)
                    rec_t = area_m2 * rec_thk * coal_density
                    dil_t = area_m2 * dil_tot_m * dilution_density
                    rom_t = rec_t + dil_t
                    rom_ash = (rec_t * ash_raw + dil_t * dilution_ash) / max(1.0, rom_t)
                    rom_cv = (rec_t * cv_raw + dil_t * 1.5) / max(1.0, rom_t)

                    tot_coal_t += rom_t
                    ash_num += rom_t * rom_ash
                    cv_num += rom_t * rom_cv
                    coal_blocks += 1

                    short_seam = "".join(w[0] for w in sname.split())[:4] if len(sname) > 6 else sname.replace(" ", "")
                    ar_c = ActivityArea(
                        site_id=site_id,
                        name=f"{name_prefix}{s_idx+1}-P{p_idx+1}-{short_seam}",
                        activity_id=act_coal.activity_id,
                        elevation_rl=round(s_roof, 2),
                        bench_level=sname,
                        priority=base_prio + 2,
                        geometry={
                            "polygon": [[round(x, 2), round(y, 2)] for x, y in w_coords],
                            "position": [round(wx_c, 2), round(s_roof, 2), round(wy_c, 2)],
                            "size": [round(size_x, 2), round(raw_thk, 2), round(size_y, 2)],
                            "bottom_rl": round(s_floor, 2),
                            "area_m2": round(area_m2, 1),
                            "volume_bcm": round(area_m2 * raw_thk, 1),
                        },
                        slice_count=1,
                        slice_states=[{
                            "slice_index": 0,
                            "tonnes": round(rom_t, 1),
                            "volume_bcm": round(area_m2 * rec_thk, 1),
                            "material": f"{sname} Coal",
                            "material_type_id": mat_coal.material_type_id,
                            "is_coal": True,
                            "quality_vector": {
                                "Ash": round(rom_ash, 2),
                                "CV": round(rom_cv, 2),
                                "Ash_ADB": round(rom_ash, 2),
                                "CV_ARB": round(rom_cv, 2),
                            },
                        }],
                    )
                    self.db.add(ar_c)
                    created_areas.append(ar_c)
                    cur_top_z = s_floor

        self.db.flush()
        prec_created = 0
        if auto_precedence and created_areas:
            prec_res = auto_generate_precedence(
                AutoPrecedenceRequest(site_id=site_id, advance_azimuth_deg=(azimuth_deg + 90.0) % 360.0),
                db=self.db,
            )
            prec_created = int(prec_res.get("rules_created", 0)) if isinstance(prec_res, dict) else 0

        self.db.commit()
        return {
            "site_id": site_id,
            "blocks_created": len(created_areas),
            "coal_blocks": coal_blocks,
            "waste_blocks": waste_blocks,
            "total_waste_bcm": round(tot_waste_bcm, 1),
            "total_waste_tonnes": round(tot_waste_t, 1),
            "total_coal_tonnes": round(tot_coal_t, 1),
            "avg_strip_ratio": round(tot_waste_bcm / max(1.0, tot_coal_t), 3) if tot_coal_t > 0 else 0.0,
            "avg_ash_pct": round(ash_num / max(1.0, tot_coal_t), 2),
            "avg_cv_mj_kg": round(cv_num / max(1.0, tot_coal_t), 2),
            "precedence_rules_created": prec_created,
            "areas": [{"area_id": a.area_id, "name": a.name} for a in created_areas],
        }

    # =========================================================================
    # PUSHBACK PHASING, DRILL & BLAST PATTERNS & HAUL RAMP AUDIT
    # =========================================================================

    def generate_pushback_phases(
        self,
        site_id: str,
        ultimate_vertices: List[List[float]],
        num_phases: int = 3,
        starter_scale_pct: float = 45.0,
        bench_height_m: float = 15.0,
        batter_angle_deg: float = 65.0,
        berm_width_m: float = 8.0,
        top_surface_id: Optional[str] = None,
        name_prefix: str = "Phase",
    ) -> Dict[str, Any]:
        """Generate nested starter-to-ultimate open-cast pushbacks with incremental coal/waste & SR."""
        from ..services.seam_modeling_service import SeamModelingService

        if len(ultimate_vertices) < 3:
            raise ValueError("Ultimate boundary polygon requires at least 3 vertices")

        ring_2d = self._ensure_ccw_ring([(float(v[0]), float(v[1])) for v in ultimate_vertices])
        ult_poly = ShapelyPolygon(ring_2d)
        if not ult_poly.is_valid:
            ult_poly = ult_poly.buffer(0)
        ult_poly = self._largest_polygon(ult_poly)
        if ult_poly is None or ult_poly.is_empty:
            raise ValueError("Ultimate boundary polygon is empty or invalid")
        base_z = float(sum(float(v[2]) if len(v) > 2 else 995.0 for v in ultimate_vertices) / len(ultimate_vertices))
        cx, cy = ult_poly.centroid.x, ult_poly.centroid.y

        k = max(2, min(8, int(num_phases)))
        s0 = max(20.0, min(85.0, float(starter_scale_pct))) / 100.0
        lin_scales = [math.sqrt(s0 + (1.0 - s0) * (i / (k - 1))) for i in range(k)]
        colors = ["#38bdf8", "#0ea5e9", "#f59e0b", "#10b981", "#a78bfa", "#fb7185", "#2dd4bf", "#facc15"]

        seam_svc = SeamModelingService(self.db)
        prev_cum_coal = 0.0
        prev_cum_waste = 0.0
        prev_area_ha = 0.0
        phases: List[Dict[str, Any]] = []

        # Remove old pushbacks with the same layer prefix so reruns stay clean
        layer_name = "PUSHBACK_PHASES"
        self.db.query(CADString).filter(
            CADString.site_id == site_id,
            CADString.layer == layer_name,
            CADString.name.like(f"{name_prefix}_%"),
        ).delete(synchronize_session=False)

        for idx, sc in enumerate(lin_scales, start=1):
            phase_ring = [
                (cx + (vx - cx) * sc, cy + (vy - cy) * sc, base_z)
                for vx, vy in ring_2d
            ]
            p_poly = ShapelyPolygon([(p[0], p[1]) for p in phase_ring])
            if not p_poly.is_valid:
                p_poly = p_poly.buffer(0)
            p_poly = p_poly.intersection(ult_poly)
            p_poly = self._largest_polygon(p_poly)
            if p_poly is None:
                continue
            ext = list(p_poly.exterior.coords)[:-1]
            verts_3d = [[round(float(x), 2), round(float(y), 2), round(base_z, 2)] for x, y in ext]

            cs = CADString(
                site_id=site_id,
                name=f"{name_prefix}_{idx}",
                layer=layer_name,
                string_type=StringType.PIT_BOUNDARY.value,
                vertex_data=verts_3d,
                is_closed=True,
                elevation=base_z,
                color=colors[(idx - 1) % len(colors)],
            )
            self.db.add(cs)
            self.db.flush()

            area_ha = round(float(p_poly.area) / 10000.0, 2)
            # Prefer real stratigraphic grid integration; fallback cleanly to bench geometry if not built
            try:
                res = seam_svc.evaluate_polygon_reserves(site_id, verts_3d)
                cum_coal = float(res["rom_tonnes"])
                cum_waste = float(res["waste_bcm"])
                meas_t = float(res["measured_tonnes"])
                ind_t = float(res["indicated_tonnes"])
            except ValueError:
                est_depth = max(bench_height_m, 3.0 * bench_height_m)
                cum_waste = float(p_poly.area) * est_depth * 0.78
                cum_coal = float(p_poly.area) * est_depth * 0.22 * 1.38
                meas_t = cum_coal * 0.7
                ind_t = cum_coal * 0.3

            inc_coal = max(0.0, cum_coal - prev_cum_coal)
            inc_waste = max(0.0, cum_waste - prev_cum_waste)
            inc_sr = round(inc_waste / max(1.0, inc_coal), 2) if inc_coal > 0 else 0.0
            cum_sr = round(cum_waste / max(1.0, cum_coal), 2) if cum_coal > 0 else 0.0

            prev_cum_coal = cum_coal
            prev_cum_waste = cum_waste
            inc_area_ha = max(0.0, round(area_ha - prev_area_ha, 2))
            prev_area_ha = area_ha

            phases.append({
                "phase_index": idx,
                "name": cs.name,
                "string_id": cs.string_id,
                "color": cs.color,
                "scale_pct": round(sc * sc * 100.0, 1),
                "area_ha": area_ha,
                "incremental_area_ha": inc_area_ha,
                "incremental_coal_tonnes": round(inc_coal, 1),
                "incremental_waste_bcm": round(inc_waste, 1),
                "incremental_sr_bcm_t": inc_sr,
                "cumulative_coal_tonnes": round(cum_coal, 1),
                "cumulative_waste_bcm": round(cum_waste, 1),
                "cumulative_sr_bcm_t": cum_sr,
                "measured_tonnes": round(meas_t, 1),
                "indicated_tonnes": round(ind_t, 1),
                "vertices": verts_3d,
            })

        self.db.commit()
        return {
            "site_id": site_id,
            "phases_created": len(phases),
            "ultimate_area_ha": phases[-1]["area_ha"] if phases else 0.0,
            "ultimate_coal_tonnes": phases[-1]["cumulative_coal_tonnes"] if phases else 0.0,
            "ultimate_waste_bcm": phases[-1]["cumulative_waste_bcm"] if phases else 0.0,
            "ultimate_strip_ratio": phases[-1]["cumulative_sr_bcm_t"] if phases else 0.0,
            "phases": phases,
        }

    def design_blast_pattern(
        self,
        site_id: str,
        boundary_vertices: List[List[float]],
        bench_height_m: float = 12.0,
        burden_m: float = 4.5,
        spacing_m: float = 5.5,
        pattern_type: str = "staggered",
        azimuth_deg: float = 0.0,
        hole_diameter_mm: float = 165.0,
        subdrill_m: float = 1.0,
        stemming_m: float = 3.5,
        explosive_density_g_cc: float = 0.85,
        explosive_cost_per_kg: float = 1.45,
        drilling_cost_per_m: float = 14.0,
        rock_factor_a: float = 8.0,
        explosive_rws: float = 100.0,
        tie_in_pattern: str = "v_cut",
        row_delay_ms: float = 42.0,
        hole_delay_ms: float = 17.0,
        monitor_distance_m: float = 300.0,
    ) -> Dict[str, Any]:
        """Lay out rectangular or staggered drill & blast holes inside a bench polygon with powder factor & costs."""
        from shapely.geometry import Point as ShapelyPoint
        from shapely.prepared import prep

        if len(boundary_vertices) < 3:
            raise ValueError("Blast block boundary requires at least 3 vertices")

        pts_2d = [(float(v[0]), float(v[1])) for v in boundary_vertices]
        collar_z = float(sum(float(v[2]) if len(v) > 2 else 1020.0 for v in boundary_vertices) / len(boundary_vertices))
        poly = ShapelyPolygon(pts_2d)
        if not poly.is_valid:
            poly = poly.buffer(0)
        poly = self._largest_polygon(poly)
        if poly is None or poly.is_empty:
            raise ValueError("Blast boundary polygon is empty or invalid")
        # Keep slight collar inset if feasible so holes stay cleanly inside bench crest
        inset = self._largest_polygon(poly.buffer(-0.35 * min(burden_m, spacing_m)))
        target_poly = inset if (inset is not None and not inset.is_empty and inset.area > poly.area * 0.25) else poly

        cx, cy = target_poly.centroid.x, target_poly.centroid.y
        rad = math.radians(azimuth_deg)
        ca, sa = math.cos(rad), math.sin(rad)

        def to_local(x: float, y: float) -> Tuple[float, float]:
            dx, dy = x - cx, y - cy
            return (dx * ca + dy * sa, -dx * sa + dy * ca)

        def to_world(u: float, v: float) -> Tuple[float, float]:
            return (cx + u * ca - v * sa, cy + u * sa + v * ca)

        local_pts = [to_local(x, y) for x, y in target_poly.exterior.coords]
        umin = min(p[0] for p in local_pts)
        umax = max(p[0] for p in local_pts)
        vmin = min(p[1] for p in local_pts)
        vmax = max(p[1] for p in local_pts)

        # Keep true engineering design burden & spacing for blasting physics calculations
        design_burden = max(1.5, float(burden_m))
        design_spacing = max(1.5, float(spacing_m))
        eff_burden = design_burden
        eff_spacing = design_spacing
        nx_est = int((umax - umin) / eff_spacing) + 1
        ny_est = int((vmax - vmin) / eff_burden) + 1
        if nx_est * ny_est > 900:
            scale_up = math.sqrt((nx_est * ny_est) / 900.0)
            eff_burden *= scale_up
            eff_spacing *= scale_up

        pp = prep(target_poly)
        hole_depth = float(bench_height_m) + float(subdrill_m)
        charge_len = max(0.5, hole_depth - float(stemming_m))
        hole_radius_m = (float(hole_diameter_mm) / 1000.0) / 2.0
        # kg/m = pi * r^2 * density(g/cc) * 1000 kg/m3
        kg_per_m = math.pi * (hole_radius_m ** 2) * float(explosive_density_g_cc) * 1000.0
        charge_per_hole_kg = charge_len * kg_per_m

        holes: List[Dict[str, Any]] = []
        row_idx = 0
        v_cur = vmin + 0.5 * eff_burden
        is_stag = (pattern_type or "staggered").lower() == "staggered"
        row_holes: List[Tuple[int, int, float, float]] = []
        while v_cur <= vmax:
            row_idx += 1
            u_offset = (0.5 * eff_spacing) if (is_stag and row_idx % 2 == 0) else 0.0
            u_cur = umin + 0.5 * eff_spacing + u_offset
            col_idx = 0
            while u_cur <= umax:
                col_idx += 1
                wx, wy = to_world(u_cur, v_cur)
                if pp.covers(ShapelyPoint(wx, wy)):
                    row_holes.append((row_idx, col_idx, wx, wy))
                u_cur += eff_spacing
            v_cur += eff_burden

        max_col = max((rh[1] for rh in row_holes), default=1)
        mid_col = (1.0 + max_col) * 0.5
        tie_mode = (tie_in_pattern or "v_cut").lower().strip()
        r_del = max(5.0, float(row_delay_ms))
        h_del = max(1.0, float(hole_delay_ms))

        for r_i, c_i, wx, wy in row_holes:
            if tie_mode == "row_by_row":
                t_ms = (r_i - 1) * r_del
            elif tie_mode == "echelon":
                t_ms = (r_i - 1) * r_del + (c_i - 1) * h_del
            else:
                # V-Cut initiating from center collar of row 1
                t_ms = (r_i - 1) * r_del + abs(c_i - mid_col) * h_del
            holes.append({
                "hole_id": f"R{r_i:02d}-H{c_i:03d}",
                "row": r_i,
                "col": c_i,
                "x": round(wx, 2),
                "y": round(wy, 2),
                "collar_z": round(collar_z, 2),
                "toe_z": round(collar_z - hole_depth, 2),
                "depth_m": round(hole_depth, 2),
                "charge_kg": round(charge_per_hole_kg, 1),
                "fire_time_ms": round(t_ms, 1),
            })

        block_area_m2 = float(poly.area)
        blast_bcm = block_area_m2 * float(bench_height_m)
        # Compute engineering drill/charge metrics from actual designed burden x spacing (not downsampled visual stride)
        true_total_holes = max(len(holes), int(round(block_area_m2 / (design_burden * design_spacing))))
        total_drill_m = true_total_holes * hole_depth
        total_exp_kg = true_total_holes * charge_per_hole_kg
        powder_factor = total_exp_kg / max(1.0, blast_bcm)
        specific_drill = total_drill_m / max(1.0, blast_bcm)
        drill_cost = total_drill_m * float(drilling_cost_per_m)
        exp_cost = total_exp_kg * float(explosive_cost_per_kg)
        total_cost = drill_cost + exp_cost

        # Cunningham (1987) Kuz-Ram Fragmentation Model using designed burden x spacing
        v_per_hole = max(1.0, design_burden * design_spacing * float(bench_height_m))
        qe = max(1.0, charge_per_hole_kg)
        rws = max(50.0, float(explosive_rws))
        rock_a = max(0.8, min(22.0, float(rock_factor_a)))
        x50_cm = rock_a * ((v_per_hole / qe) ** 0.8) * (qe ** (1.0 / 6.0)) * ((115.0 / rws) ** (19.0 / 30.0))
        x50_mm = max(15.0, x50_cm * 10.0)

        # Uniformity index n
        geom_term = max(0.35, 2.2 - 14.0 * (design_burden / max(50.0, float(hole_diameter_mm))))
        stag_mult = 1.1 if is_stag else 1.0
        n_idx = geom_term * math.sqrt((1.0 + design_spacing / max(0.5, design_burden)) * 0.5) * (charge_len / max(0.5, hole_depth)) * stag_mult
        n_idx = max(0.65, min(2.2, n_idx))

        xc_mm = x50_mm / (0.693147 ** (1.0 / n_idx))
        x20_mm = xc_mm * ((-math.log(0.80)) ** (1.0 / n_idx))
        x80_mm = xc_mm * ((-math.log(0.20)) ** (1.0 / n_idx))

        sieve_sizes_mm = [10, 25, 50, 75, 100, 150, 200, 300, 400, 500, 650, 800, 1000, 1250]
        psd_curve = []
        for s_mm in sieve_sizes_mm:
            pct_pass = (1.0 - math.exp(-((s_mm / max(1.0, xc_mm)) ** n_idx))) * 100.0
            psd_curve.append({"size_mm": s_mm, "pct_passing": round(pct_pass, 2)})

        pct_fines_50 = (1.0 - math.exp(-((50.0 / max(1.0, xc_mm)) ** n_idx))) * 100.0
        pct_oversize_800 = math.exp(-((800.0 / max(1.0, xc_mm)) ** n_idx)) * 100.0

        # Detonation Timing: compute 8ms Max Instantaneous Charge (MIC) & USBM PPV from the TRUE
        # designed burden x spacing grid (never from downsampled visual holes when nx*ny > 900!).
        if nx_est * ny_est > 900 and nx_est * ny_est <= 250000:
            phys_times: List[float] = []
            r_p = 0
            v_p = vmin + 0.5 * design_burden
            phys_rc: List[Tuple[int, int]] = []
            while v_p <= vmax:
                r_p += 1
                u_off = (0.5 * design_spacing) if (is_stag and r_p % 2 == 0) else 0.0
                u_p = umin + 0.5 * design_spacing + u_off
                c_p = 0
                while u_p <= umax:
                    c_p += 1
                    wx_p, wy_p = to_world(u_p, v_p)
                    if pp.covers(ShapelyPoint(wx_p, wy_p)):
                        phys_rc.append((r_p, c_p))
                    u_p += design_spacing
                v_p += design_burden
            max_col_p = max((rc[1] for rc in phys_rc), default=1)
            mid_col_p = (1.0 + max_col_p) * 0.5
            for r_i, c_i in phys_rc:
                if tie_mode == "row_by_row":
                    phys_times.append((r_i - 1) * r_del)
                elif tie_mode == "echelon":
                    phys_times.append((r_i - 1) * r_del + (c_i - 1) * h_del)
                else:
                    phys_times.append((r_i - 1) * r_del + abs(c_i - mid_col_p) * h_del)
            times_sorted = sorted(phys_times) if phys_times else sorted(h["fire_time_ms"] for h in holes)
        else:
            times_sorted = sorted(h["fire_time_ms"] for h in holes)
        max_win_holes = 1
        j_ptr = 0
        for i_ptr, t_val in enumerate(times_sorted):
            while j_ptr < len(times_sorted) and times_sorted[j_ptr] <= t_val + 8.0:
                j_ptr += 1
            max_win_holes = max(max_win_holes, j_ptr - i_ptr)
        mic_kg_8ms = max_win_holes * charge_per_hole_kg
        dist_m = max(30.0, float(monitor_distance_m))
        scaled_dist = dist_m / math.sqrt(max(1.0, mic_kg_8ms))
        # USBM Empirical Peak Particle Velocity: V = K * (D / sqrt(W))^-1.6  (K=1140 mm/s nominal hard/sedimentary overburden)
        ppv_mm_s = 1140.0 * (scaled_dist ** -1.6)
        max_fire_ms = max(times_sorted, default=0.0)

        return {
            "site_id": site_id,
            "pattern_type": "staggered" if is_stag else "rectangular",
            "burden_m": round(design_burden, 2),
            "spacing_m": round(design_spacing, 2),
            "bench_height_m": float(bench_height_m),
            "subdrill_m": float(subdrill_m),
            "stemming_m": float(stemming_m),
            "hole_diameter_mm": float(hole_diameter_mm),
            "total_holes": true_total_holes,
            "total_drill_metres": round(total_drill_m, 1),
            "block_area_ha": round(block_area_m2 / 10000.0, 2),
            "blasted_volume_bcm": round(blast_bcm, 1),
            "total_explosive_kg": round(total_exp_kg, 1),
            "powder_factor_kg_bcm": round(powder_factor, 3),
            "specific_drilling_m_bcm": round(specific_drill, 4),
            "drilling_cost": round(drill_cost, 2),
            "explosive_cost": round(exp_cost, 2),
            "total_blast_cost": round(total_cost, 2),
            "unit_cost_per_bcm": round(total_cost / max(1.0, blast_bcm), 3),
            "kuz_ram": {
                "rock_factor_a": rock_a,
                "explosive_rws": rws,
                "uniformity_index_n": round(n_idx, 2),
                "characteristic_size_xc_mm": round(xc_mm, 1),
                "x20_mm": round(x20_mm, 1),
                "x50_mm": round(x50_mm, 1),
                "x80_mm": round(x80_mm, 1),
                "pct_fines_under_50mm": round(pct_fines_50, 1),
                "pct_oversize_over_800mm": round(pct_oversize_800, 1),
                "psd_curve": psd_curve,
            },
            "timing_and_vibration": {
                "tie_in_pattern": tie_mode,
                "row_delay_ms": r_del,
                "hole_delay_ms": h_del,
                "max_fire_time_ms": round(max_fire_ms, 1),
                "max_simultaneous_holes_8ms": max_win_holes,
                "mic_kg_8ms": round(mic_kg_8ms, 1),
                "monitor_distance_m": dist_m,
                "scaled_distance": round(scaled_dist, 2),
                "ppv_mm_s": round(ppv_mm_s, 2),
                "ppv_limit_mm_s": 10.0,
                "ppv_compliant": ppv_mm_s <= 10.0,
            },
            "boundary_vertices": [[round(float(x), 2), round(float(y), 2)] for x, y in poly.exterior.coords],
            "bounds": [round(float(x), 2) for x in poly.bounds],
            "holes": holes[::max(1, len(holes) // 450)],
        }

    def audit_haul_ramp(
        self,
        site_id: str,
        string_id: str,
        max_grade_pct: float = 10.0,
        min_turn_radius_m: float = 25.0,
    ) -> Dict[str, Any]:
        """Audit a ramp/haul-road CAD string for segment gradients (%) and horizontal corner turning radii."""
        cs = (
            self.db.query(CADString)
            .filter(CADString.site_id == site_id, CADString.string_id == string_id)
            .first()
        )
        if not cs:
            raise ValueError("Haul ramp CAD string not found")
        verts = cs.vertices
        if len(verts) < 2:
            raise ValueError("Haul ramp string requires at least 2 vertices")

        segments = []
        cum_len = 0.0
        max_abs_grade = 0.0
        grade_violations = 0
        min_radius_obs = None
        radius_violations = 0

        for i in range(len(verts) - 1):
            p1 = verts[i]
            p2 = verts[i + 1]
            dx, dy, dz = float(p2[0]) - float(p1[0]), float(p2[1]) - float(p1[1]), float(p2[2]) - float(p1[2])
            hd = math.hypot(dx, dy)
            d3 = math.hypot(hd, dz)
            cum_len += d3
            grade = (dz / hd * 100.0) if hd > 0.05 else 0.0
            max_abs_grade = max(max_abs_grade, abs(grade))
            g_fail = abs(grade) > float(max_grade_pct)
            if g_fail:
                grade_violations += 1

            turn_radius = None
            r_fail = False
            if 0 < i < len(verts) - 1:
                p0 = verts[i - 1]
                ax, ay = float(p1[0]) - float(p0[0]), float(p1[1]) - float(p0[1])
                bx, by = dx, dy
                la = math.hypot(ax, ay)
                lb = hd
                if la > 0.5 and lb > 0.5:
                    dot = max(-0.9999, min(0.9999, (ax * bx + ay * by) / (la * lb)))
                    theta = math.acos(dot)  # deflection angle
                    if theta > 0.08:
                        # Effective inscribed curve radius based on half-chord & deflection
                        turn_radius = round(min(la, lb) * 0.5 / math.tan(theta / 2.0), 1)
                        min_radius_obs = turn_radius if min_radius_obs is None else min(min_radius_obs, turn_radius)
                        if turn_radius < float(min_turn_radius_m):
                            r_fail = True
                            radius_violations += 1

            segments.append({
                "segment_index": i,
                "length_3d_m": round(d3, 2),
                "cum_chainage_m": round(cum_len, 2),
                "grade_pct": round(grade, 2),
                "turn_radius_m": turn_radius,
                "grade_ok": not g_fail,
                "radius_ok": not r_fail,
            })

        return {
            "string_id": cs.string_id,
            "name": cs.name,
            "total_length_3d_m": round(cum_len, 2),
            "elevation_change_m": round(float(verts[-1][2]) - float(verts[0][2]), 2),
            "max_abs_grade_pct": round(max_abs_grade, 2),
            "max_allowed_grade_pct": float(max_grade_pct),
            "min_turn_radius_m": min_radius_obs,
            "min_allowed_turn_radius_m": float(min_turn_radius_m),
            "grade_violations": grade_violations,
            "radius_violations": radius_violations,
            "compliant": (grade_violations == 0 and radius_violations == 0),
            "segments": segments,
        }
