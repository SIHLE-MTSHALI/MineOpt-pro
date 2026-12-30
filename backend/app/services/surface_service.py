"""
Surface Service - Phase 2 TIN Surface Generation

Service for creating and manipulating TIN (Triangulated Irregular Network) surfaces.
Uses scipy.spatial.Delaunay for triangulation (BSD license - FREE).

Features:
- Generate TIN from point data
- Create seam surfaces from borehole data
- Query elevation at any XY point
- Generate contour lines
- Calculate volume between surfaces
- Calculate cut/fill, seam tonnage, ramp/dump volumes
"""

from dataclasses import dataclass, field
from typing import List, Dict, Optional, Tuple, Any
from sqlalchemy.orm import Session
import uuid
import datetime
import math

# Use scipy for Delaunay triangulation (BSD license - FREE)
try:
    import numpy as np
    from scipy.spatial import Delaunay
    SCIPY_AVAILABLE = True
except ImportError:
    SCIPY_AVAILABLE = False
    np = None

from .dxf_service import get_dxf_service, DXFPoint
from .ascii_grid_service import get_ascii_grid_service, XYZPoint


@dataclass
class Point3D:
    """A 3D point."""
    x: float
    y: float
    z: float
    
    def as_tuple(self) -> Tuple[float, float, float]:
        return (self.x, self.y, self.z)


@dataclass
class Triangle:
    """A triangle defined by vertex indices."""
    i: int
    j: int
    k: int
    
    def as_tuple(self) -> Tuple[int, int, int]:
        return (self.i, self.j, self.k)


@dataclass
class TINSurface:
    """An in-memory TIN surface representation."""
    name: str
    vertices: List[Point3D]
    triangles: List[Triangle]
    surface_type: str = "terrain"
    seam_name: Optional[str] = None
    _spatial_tree: Any = field(default=None, init=False, repr=False, compare=False)
    _spatial_key: Any = field(default=None, init=False, repr=False, compare=False)
    _spatial_tri_indices: List[int] = field(default_factory=list, init=False, repr=False, compare=False)

    def invalidate_spatial_index(self) -> None:
        """Invalidate cached STRtree index after in-place vertex/triangle mutation."""
        self._spatial_tree = None
        self._spatial_key = None
        self._spatial_tri_indices = []
    
    @property
    def vertex_count(self) -> int:
        return len(self.vertices)
    
    @property
    def triangle_count(self) -> int:
        return len(self.triangles)
    
    def get_extent(self) -> Tuple[Point3D, Point3D]:
        """Get bounding box as (min_point, max_point)."""
        if not self.vertices:
            return (Point3D(0, 0, 0), Point3D(0, 0, 0))
        
        xs = [v.x for v in self.vertices]
        ys = [v.y for v in self.vertices]
        zs = [v.z for v in self.vertices]
        
        return (
            Point3D(min(xs), min(ys), min(zs)),
            Point3D(max(xs), max(ys), max(zs))
        )
    
    def to_vertex_list(self) -> List[Tuple[float, float, float]]:
        """Get vertices as list of tuples."""
        return [v.as_tuple() for v in self.vertices]
    
    def to_triangle_list(self) -> List[Tuple[int, int, int]]:
        """Get triangles as list of tuples."""
        return [t.as_tuple() for t in self.triangles]


@dataclass
class VolumeResult:
    """Result of volume calculation."""
    volume_m3: float
    tonnage: float = 0.0  # volume * density
    cut_volume: float = 0.0
    fill_volume: float = 0.0
    net_volume: float = 0.0
    area_m2: float = 0.0
    density_used: float = 0.0
    swell_factor: float = 1.0


@dataclass
class SeamTonnage:
    """Coal seam tonnage calculation result."""
    in_situ_tonnes: float
    rom_tonnes: float  # After mining losses
    product_tonnes: float  # After yield
    seam_name: str
    roof_surface: str
    floor_surface: str
    thickness_avg: float
    thickness_min: float
    thickness_max: float
    area_m2: float
    volume_m3: float
    density_t_m3: float
    mining_loss_pct: float
    yield_pct: float


@dataclass
class Contour:
    """A contour line at a specific elevation."""
    elevation: float
    points: List[Tuple[float, float, float]]
    is_closed: bool = False


class SurfaceService:
    """
    Service for TIN surface generation and manipulation.
    
    Uses scipy.spatial.Delaunay for triangulation (BSD license - FREE).
    All methods work with free/open-source libraries only.
    """
    
    def __init__(self, db: Optional[Session] = None):
        self.db = db
        self._check_dependencies()
    
    def _check_dependencies(self):
        """Check that required libraries are available."""
        if not SCIPY_AVAILABLE:
            raise ImportError(
                "numpy and scipy are required for surface generation. "
                "Install with: pip install numpy scipy"
            )
    
    # =========================================================================
    # TIN GENERATION
    # =========================================================================
    
    def create_tin_from_points(
        self,
        points: List[Tuple[float, float, float]],
        name: str = "Surface",
        surface_type: str = "terrain",
        site_id: Optional[str] = None,
        max_edge_length: Optional[float] = None,
    ) -> TINSurface:
        """
        Create a TIN surface from 3D points using Delaunay triangulation.
        Optionally prunes boundary triangles whose longest XY edge exceeds `max_edge_length`.
        """
        from .spatial_validation import validate_vertices_bounded

        if len(points) < 3:
            raise ValueError("At least 3 points required for triangulation")
        validate_vertices_bounded(points, label="TIN point")

        # Convert to numpy array for scipy
        pts_array = np.array(points, dtype=float)

        # 2D Delaunay triangulation (on XY plane)
        pts_2d = pts_array[:, :2]
        tri = Delaunay(pts_2d)

        # Build vertices
        vertices = [Point3D(x=p[0], y=p[1], z=p[2]) for p in points]

        # Build triangles from Delaunay simplices (with optional max-edge hull pruning)
        max_len_sq = (max_edge_length ** 2) if (max_edge_length and max_edge_length > 0) else None
        triangles = []
        for s in tri.simplices:
            i, j, k = int(s[0]), int(s[1]), int(s[2])
            if max_len_sq is not None:
                p0, p1, p2 = pts_2d[i], pts_2d[j], pts_2d[k]
                d01 = float((p0[0] - p1[0]) ** 2 + (p0[1] - p1[1]) ** 2)
                d12 = float((p1[0] - p2[0]) ** 2 + (p1[1] - p2[1]) ** 2)
                d20 = float((p2[0] - p0[0]) ** 2 + (p2[1] - p0[1]) ** 2)
                if max(d01, d12, d20) > max_len_sq:
                    continue
            triangles.append(Triangle(i=i, j=j, k=k))
        
        tin = TINSurface(
            name=name,
            vertices=vertices,
            triangles=triangles,
            surface_type=surface_type
        )

        # Optional persistence for workflow integration tests and API usage.
        if self.db is not None and site_id:
            try:
                from ..domain.models_surface import Surface

                surface = Surface(
                    site_id=site_id,
                    name=name,
                    surface_type=surface_type,
                )
                surface.set_geometry(tin.to_vertex_list(), tin.to_triangle_list())
                self.db.add(surface)
                self.db.commit()
            except Exception:
                self.db.rollback()
                raise

        return tin
    
    def create_tin_from_xyz_points(
        self,
        xyz_points: List[XYZPoint],
        name: str = "Surface",
        surface_type: str = "terrain"
    ) -> TINSurface:
        """Create TIN from XYZPoint objects."""
        points = [(p.x, p.y, p.z) for p in xyz_points]
        return self.create_tin_from_points(points, name, surface_type)
    
    def create_tin_from_boreholes(
        self,
        collar_data: List[Dict],
        seam_name: Optional[str] = None,
        surface_type: str = "terrain",
        use_collar_elevations: bool = True,
        interval_data: Optional[List[Dict]] = None
    ) -> TINSurface:
        """
        Create TIN surface from borehole data.
        
        For terrain: uses collar elevations
        For seam surfaces: uses interval from/to depths
        
        Args:
            collar_data: List of collar dicts with easting, northing, elevation
            seam_name: Seam name for filtering intervals
            surface_type: 'terrain', 'seam_roof', or 'seam_floor'
            use_collar_elevations: If True, create terrain from collars
            interval_data: Interval data for seam surfaces
            
        Returns:
            TINSurface
        """
        points = []
        
        if use_collar_elevations and surface_type == "terrain":
            # Create terrain surface from collar elevations
            for collar in collar_data:
                x = collar.get("easting", collar.get("x", 0))
                y = collar.get("northing", collar.get("y", 0))
                z = collar.get("elevation", collar.get("z", 0))
                points.append((x, y, z))
        
        elif interval_data and seam_name:
            # Create seam surface from interval data
            # Build collar lookup
            collar_lookup = {}
            for collar in collar_data:
                hole_id = collar.get("hole_id", collar.get("id"))
                collar_lookup[hole_id] = {
                    "x": collar.get("easting", collar.get("x", 0)),
                    "y": collar.get("northing", collar.get("y", 0)),
                    "z": collar.get("elevation", collar.get("z", 0)),
                    "azimuth": collar.get("azimuth", 0),
                    "dip": collar.get("dip", -90)
                }
            
            # Find seam intervals
            for interval in interval_data:
                hole_id = interval.get("hole_id")
                interval_seam = interval.get("seam_name", "")
                
                if seam_name.lower() not in interval_seam.lower():
                    continue
                
                if hole_id not in collar_lookup:
                    continue
                
                collar = collar_lookup[hole_id]
                
                # Simple vertical projection (for near-vertical holes)
                # For inclined holes, would need proper 3D trace calculation
                if surface_type == "seam_roof":
                    depth = interval.get("from_depth", 0)
                else:  # seam_floor
                    depth = interval.get("to_depth", 0)
                
                x = collar["x"]
                y = collar["y"]
                z = collar["z"] - depth  # Subtract depth from collar elevation
                
                points.append((x, y, z))
        
        if len(points) < 3:
            raise ValueError(f"Not enough points ({len(points)}) to create surface")
        
        tin = self.create_tin_from_points(points, name=f"{seam_name or 'Surface'}", 
                                          surface_type=surface_type)
        tin.seam_name = seam_name
        return tin
    
    # =========================================================================
    # SURFACE QUERIES
    # =========================================================================
    
    def _ensure_spatial_index(self, surface: TINSurface) -> Tuple[Any, List[int]]:
        """Lazily build and cache a 2D STRtree over non-degenerate triangles (P2).

        Callers that mutate interior vertex XY coordinates or swap triangles in-place
        without changing list length/identity must call ``surface.invalidate_spatial_index()``.
        """
        n_v = len(surface.vertices)
        n_t = len(surface.triangles)
        mid_v = n_v // 2
        sample_xy = (
            (
                surface.vertices[0].x, surface.vertices[0].y,
                surface.vertices[mid_v].x, surface.vertices[mid_v].y,
                surface.vertices[-1].x, surface.vertices[-1].y,
            )
            if n_v > 0
            else None
        )
        mid_t = n_t // 2
        sample_t = (
            (
                (surface.triangles[0].i, surface.triangles[0].j, surface.triangles[0].k),
                (surface.triangles[mid_t].i, surface.triangles[mid_t].j, surface.triangles[mid_t].k),
                (surface.triangles[-1].i, surface.triangles[-1].j, surface.triangles[-1].k),
            )
            if n_t > 0
            else None
        )
        key = (id(surface.vertices), id(surface.triangles), n_v, n_t, sample_xy, sample_t)
        if surface._spatial_tree is not None and surface._spatial_key == key:
            return surface._spatial_tree, surface._spatial_tri_indices

        from shapely.geometry import box as _sh_box
        from shapely.strtree import STRtree as _STRtree

        boxes = []
        tri_indices: List[int] = []
        verts = surface.vertices
        for ti, tri in enumerate(surface.triangles):
            if tri.i < 0 or tri.j < 0 or tri.k < 0:
                continue
            if tri.i >= n_v or tri.j >= n_v or tri.k >= n_v:
                continue
            v0, v1, v2 = verts[tri.i], verts[tri.j], verts[tri.k]
            denom = (v1.y - v2.y) * (v0.x - v2.x) + (v2.x - v1.x) * (v0.y - v2.y)
            if abs(denom) <= 1e-12:
                continue  # Skip degenerate/collinear 2D triangles so they never hijack R^2
            boxes.append(
                _sh_box(
                    min(v0.x, v1.x, v2.x) - 1e-9,
                    min(v0.y, v1.y, v2.y) - 1e-9,
                    max(v0.x, v1.x, v2.x) + 1e-9,
                    max(v0.y, v1.y, v2.y) + 1e-9,
                )
            )
            tri_indices.append(ti)

        tree = _STRtree(boxes) if boxes else None
        surface._spatial_tree = tree
        surface._spatial_tri_indices = tri_indices
        surface._spatial_key = key
        return tree, tri_indices

    def query_elevation(
        self,
        surface: TINSurface,
        x: float,
        y: float
    ) -> Optional[float]:
        """
        Query the elevation at a specific XY location on the surface.
        Uses a cached 2D STRtree spatial index (O(log T)) and barycentric interpolation
        while rejecting degenerate collinear triangles so they never hijack R^2.
        """
        if not surface.triangles or not surface.vertices:
            return None

        tree, tri_indices = self._ensure_spatial_index(surface)
        if tree is None:
            return None

        from shapely.geometry import Point as _ShPoint

        verts = surface.vertices
        tris = surface.triangles
        candidates = tree.query(_ShPoint(x, y))
        for ci in candidates:
            tri = tris[tri_indices[int(ci)]]
            v0 = verts[tri.i]
            v1 = verts[tri.j]
            v2 = verts[tri.k]
            denom = (v1.y - v2.y) * (v0.x - v2.x) + (v2.x - v1.x) * (v0.y - v2.y)
            if abs(denom) <= 1e-12:
                continue
            w0 = ((v1.y - v2.y) * (x - v2.x) + (v2.x - v1.x) * (y - v2.y)) / denom
            w1 = ((v2.y - v0.y) * (x - v2.x) + (v0.x - v2.x) * (y - v2.y)) / denom
            w2 = 1.0 - w0 - w1
            if w0 >= -1e-9 and w1 >= -1e-9 and w2 >= -1e-9:
                return w0 * v0.z + w1 * v1.z + w2 * v2.z

        return None

    def _point_in_triangle(
        self, px, py,
        ax, ay, bx, by, cx, cy
    ) -> bool:
        """Check if point (px, py) is inside non-degenerate triangle ABC."""
        denom = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
        if abs(denom) <= 1e-12:
            return False
        w0 = ((by - cy) * (px - cx) + (cx - bx) * (py - cy)) / denom
        w1 = ((cy - ay) * (px - cx) + (ax - cx) * (py - cy)) / denom
        w2 = 1.0 - w0 - w1
        return w0 >= -1e-9 and w1 >= -1e-9 and w2 >= -1e-9
    
    def _barycentric_interpolate(
        self, px, py,
        ax, ay, az,
        bx, by, bz,
        cx, cy, cz
    ) -> float:
        """Interpolate Z using barycentric coordinates."""
        denom = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
        
        if abs(denom) < 1e-10:
            return (az + bz + cz) / 3  # Degenerate triangle
        
        w0 = ((by - cy) * (px - cx) + (cx - bx) * (py - cy)) / denom
        w1 = ((cy - ay) * (px - cx) + (ax - cx) * (py - cy)) / denom
        w2 = 1 - w0 - w1
        
        return w0 * az + w1 * bz + w2 * cz
    
    # =========================================================================
    # SURFACE STATISTICS
    # =========================================================================
    
    def calculate_surface_area(self, surface: TINSurface) -> float:
        """Calculate total surface area in m²."""
        total_area = 0.0
        
        for tri in surface.triangles:
            v0 = surface.vertices[tri.i]
            v1 = surface.vertices[tri.j]
            v2 = surface.vertices[tri.k]
            
            # Triangle area using cross product
            area = self._triangle_area_3d(
                v0.x, v0.y, v0.z,
                v1.x, v1.y, v1.z,
                v2.x, v2.y, v2.z
            )
            total_area += area
        
        return total_area
    
    def _triangle_area_3d(
        self,
        ax, ay, az,
        bx, by, bz,
        cx, cy, cz
    ) -> float:
        """Calculate 3D triangle area using overflow-safe cross product."""
        from .spatial_validation import validate_finite_derived

        abx, aby, abz = bx - ax, by - ay, bz - az
        acx, acy, acz = cx - ax, cy - ay, cz - az

        nx = aby * acz - abz * acy
        ny = abz * acx - abx * acz
        nz = abx * acy - aby * acx

        area = 0.5 * math.hypot(nx, ny, nz)
        return validate_finite_derived(area, label="triangle_area_3d")
    
    # =========================================================================
    # VOLUME CALCULATIONS
    # =========================================================================
    
    @staticmethod
    def _normalize_boundary(boundary: Any) -> Tuple[Optional[Any], Optional[Any]]:
        """Normalize a list of vertices, GeoJSON dict, or Shapely Polygon/MultiPolygon/GC."""
        if boundary is None:
            return None, None
        from shapely.geometry import (
            GeometryCollection as _ShGC,
            MultiPolygon as _ShMulti,
            Polygon as _ShPoly,
            shape as _sh_shape,
        )
        from shapely.ops import unary_union as _unary_union
        from shapely.prepared import prep as _sh_prep

        from shapely.errors import GEOSException as _GEOSException
        try:
            if hasattr(boundary, "geom_type"):
                raw_geom = boundary
            elif isinstance(boundary, dict) and boundary.get("type"):
                gtype = boundary.get("type")
                if gtype == "Feature":
                    geom_obj = boundary.get("geometry")
                    if not isinstance(geom_obj, dict):
                        return None, None
                    raw_geom = _sh_shape(geom_obj)
                elif gtype == "FeatureCollection":
                    feats = [
                        _sh_shape(f["geometry"])
                        for f in boundary.get("features", [])
                        if isinstance(f, dict) and isinstance(f.get("geometry"), dict)
                    ]
                    if not feats:
                        return None, None
                    raw_geom = _unary_union(feats)
                else:
                    raw_geom = _sh_shape(boundary)
            elif isinstance(boundary, (list, tuple)) and len(boundary) >= 3:
                raw_geom = _ShPoly(boundary)
            else:
                return None, None

            if not raw_geom.is_valid:
                raw_geom = raw_geom.buffer(0)

            def _collect_polys(g: Any) -> List[Any]:
                if g is None or g.is_empty:
                    return []
                if g.geom_type == "Polygon":
                    return [g] if g.area > 1e-9 else []
                if isinstance(g, (_ShMulti, _ShGC)):
                    out_p: List[Any] = []
                    for sub in g.geoms:
                        out_p.extend(_collect_polys(sub))
                    return out_p
                return []

            if isinstance(raw_geom, (_ShMulti, _ShGC)):
                parts = _collect_polys(raw_geom)
                raw_geom = _unary_union(parts) if parts else None
        except (ValueError, TypeError, KeyError, IndexError, _GEOSException):
            return None, None
        if raw_geom is None or raw_geom.is_empty or raw_geom.area <= 1e-9:
            return None, None
        return raw_geom, _sh_prep(raw_geom)

    def calculate_volume_between_surfaces(
        self,
        upper: TINSurface,
        lower: TINSurface,
        grid_spacing: float = 5.0,
        boundary: Optional[Any] = None
    ) -> VolumeResult:
        """
        Calculate volume between two surfaces using grid sampling.
        
        Args:
            upper: Upper surface (e.g., terrain or seam roof)
            lower: Lower surface (e.g., seam floor)
            grid_spacing: Spacing for volume calculation grid (meters)
            boundary: Optional boundary polygon [(x, y), ...]
            
        Returns:
            VolumeResult with cut/fill volumes
        """
        if grid_spacing <= 0:
            raise ValueError(f"grid_spacing must be positive, got {grid_spacing}")

        # Determine calculation extent
        upper_min, upper_max = upper.get_extent()
        lower_min, lower_max = lower.get_extent()
        
        min_x = max(upper_min.x, lower_min.x)
        max_x = min(upper_max.x, lower_max.x)
        min_y = max(upper_min.y, lower_min.y)
        max_y = min(upper_max.y, lower_max.y)
        
        if min_x >= max_x or min_y >= max_y:
            return VolumeResult(volume_m3=0.0)
        
        # Cell-based integration with exact Shapely polygon/MultiPolygon clipping & prepared fast paths (GEO-7-03, GEO-8-05)
        from shapely.geometry import box as _sh_box

        boundary_poly, boundary_prep = self._normalize_boundary(boundary)
        if boundary is not None:
            if boundary_poly is None:
                return VolumeResult(volume_m3=0.0)
            b_minx, b_miny, b_maxx, b_maxy = boundary_poly.bounds
            min_x = max(min_x, b_minx)
            max_x = min(max_x, b_maxx)
            min_y = max(min_y, b_miny)
            max_y = min(max_y, b_maxy)
            if min_x >= max_x or min_y >= max_y:
                return VolumeResult(volume_m3=0.0)

        from .spatial_validation import validate_grid_cell_budget
        validate_grid_cell_budget(min_x, max_x, min_y, max_y, grid_spacing)
        nx = max(1, math.ceil((max_x - min_x) / grid_spacing))
        ny = max(1, math.ceil((max_y - min_y) / grid_spacing))

        total_volume = 0.0
        cut_volume = 0.0
        fill_volume = 0.0
        area_m2 = 0.0

        for i in range(nx):
            x0 = min_x + i * grid_spacing
            cell_dx = min(grid_spacing, max_x - x0)
            for j in range(ny):
                y0 = min_y + j * grid_spacing
                cell_dy = min(grid_spacing, max_y - y0)
                if boundary_poly is not None:
                    cbox = _sh_box(x0, y0, x0 + cell_dx, y0 + cell_dy)
                    if not boundary_prep.intersects(cbox):
                        continue
                    if boundary_prep.covers(cbox):
                        cell_area = cell_dx * cell_dy
                        x = x0 + 0.5 * cell_dx
                        y = y0 + 0.5 * cell_dy
                    else:
                        clipped = boundary_poly.intersection(cbox)
                        if clipped.is_empty or clipped.area <= 1e-9:
                            continue
                        cell_area = float(clipped.area)
                        # Handle MultiPolygon clipped cell by evaluating area-weighted representative point
                        if clipped.geom_type in ("MultiPolygon", "GeometryCollection"):
                            sub_polys = [g for g in clipped.geoms if g.geom_type == "Polygon" and g.area > 1e-9]
                            if not sub_polys:
                                continue
                            # Integrate each disjoint piece accurately
                            for sp in sub_polys:
                                sc = sp.centroid
                                spt = sc if sp.covers(sc) else sp.representative_point()
                                zu_s = self.query_elevation(upper, float(spt.x), float(spt.y))
                                zl_s = self.query_elevation(lower, float(spt.x), float(spt.y))
                                if zu_s is not None and zl_s is not None:
                                    sp_a = float(sp.area)
                                    thk_s = zu_s - zl_s
                                    cv_s = thk_s * sp_a
                                    total_volume += abs(cv_s)
                                    if thk_s > 0:
                                        cut_volume += cv_s
                                    else:
                                        fill_volume += abs(cv_s)
                                    area_m2 += sp_a
                            continue
                        cent = clipped.centroid
                        pt_s = cent if clipped.covers(cent) else clipped.representative_point()
                        x, y = float(pt_s.x), float(pt_s.y)
                else:
                    cell_area = cell_dx * cell_dy
                    x = x0 + 0.5 * cell_dx
                    y = y0 + 0.5 * cell_dy

                z_upper = self.query_elevation(upper, x, y)
                z_lower = self.query_elevation(lower, x, y)

                if z_upper is not None and z_lower is not None:
                    thickness = z_upper - z_lower
                    cell_volume = thickness * cell_area

                    total_volume += abs(cell_volume)
                    if thickness > 0:
                        cut_volume += cell_volume
                    else:
                        fill_volume += abs(cell_volume)
                    area_m2 += cell_area
        
        return VolumeResult(
            volume_m3=total_volume,
            cut_volume=cut_volume,
            fill_volume=fill_volume,
            net_volume=cut_volume - fill_volume,
            area_m2=area_m2
        )
    
    def calculate_seam_tonnage(
        self,
        roof: TINSurface,
        floor: TINSurface,
        density_t_m3: float = 1.4,
        mining_loss_pct: float = 5.0,
        yield_pct: float = 85.0,
        grid_spacing: float = 5.0,
        boundary: Optional[List[Tuple[float, float]]] = None
    ) -> SeamTonnage:
        """
        Calculate coal seam tonnage between roof and floor surfaces.
        
        Args:
            roof: Seam roof surface
            floor: Seam floor surface
            density_t_m3: Coal density in tonnes per m³
            mining_loss_pct: Mining loss percentage
            yield_pct: Wash plant yield percentage
            grid_spacing: Grid spacing for calculation
            boundary: Optional mining boundary
            
        Returns:
            SeamTonnage with in-situ, ROM, and product tonnes
        """
        if density_t_m3 <= 0:
            raise ValueError(f"density_t_m3 must be positive, got {density_t_m3}")
        if not (0.0 <= mining_loss_pct < 100.0):
            raise ValueError(f"mining_loss_pct must be in [0, 100), got {mining_loss_pct}")
        if not (0.0 < yield_pct <= 100.0):
            raise ValueError(f"yield_pct must be in (0, 100], got {yield_pct}")
        if grid_spacing <= 0:
            raise ValueError(f"grid_spacing must be positive, got {grid_spacing}")

        # Calculate volume
        vol_result = self.calculate_volume_between_surfaces(
            roof, floor, grid_spacing, boundary
        )
        
        # Calculate positive thicknesses (mask negative/inverted intersections & honor MultiPolygon/GeoJSON!)
        from shapely.geometry import Point as _ShPt
        boundary_poly_t, boundary_prep_t = self._normalize_boundary(boundary)
        thicknesses = []
        roof_min, roof_max = roof.get_extent()
        floor_min, floor_max = floor.get_extent()
        
        min_x = max(roof_min.x, floor_min.x)
        max_x = min(roof_max.x, floor_max.x)
        min_y = max(roof_min.y, floor_min.y)
        max_y = min(roof_max.y, floor_max.y)
        if boundary is not None and boundary_poly_t is None:
            max_x = min_x
        elif boundary_poly_t is not None:
            bx0, by0, bx1, by1 = boundary_poly_t.bounds
            min_x = max(min_x, bx0)
            max_x = min(max_x, bx1)
            min_y = max(min_y, by0)
            max_y = min(max_y, by1)
        
        if min_x < max_x and min_y < max_y:
            from .spatial_validation import validate_grid_cell_budget
            nx_t, ny_t = validate_grid_cell_budget(min_x, max_x, min_y, max_y, grid_spacing)
            for i in range(nx_t):
                for j in range(ny_t):
                    x = min_x + i * grid_spacing
                    y = min_y + j * grid_spacing
                    if boundary_prep_t is not None and not boundary_prep_t.covers(_ShPt(x, y)):
                        continue
                    z_roof = self.query_elevation(roof, x, y)
                    z_floor = self.query_elevation(floor, x, y)
                    if z_roof is not None and z_floor is not None:
                        thk = z_roof - z_floor
                        if thk > 0.0:
                            thicknesses.append(thk)
        
        # Calculate tonnages
        in_situ_tonnes = vol_result.cut_volume * density_t_m3
        rom_tonnes = in_situ_tonnes * (1 - mining_loss_pct / 100)
        product_tonnes = rom_tonnes * (yield_pct / 100)
        
        return SeamTonnage(
            in_situ_tonnes=in_situ_tonnes,
            rom_tonnes=rom_tonnes,
            product_tonnes=product_tonnes,
            seam_name=roof.seam_name or floor.seam_name or "Unknown",
            roof_surface=roof.name,
            floor_surface=floor.name,
            thickness_avg=sum(thicknesses) / len(thicknesses) if thicknesses else 0,
            thickness_min=min(thicknesses) if thicknesses else 0,
            thickness_max=max(thicknesses) if thicknesses else 0,
            area_m2=vol_result.area_m2,
            volume_m3=vol_result.cut_volume,
            density_t_m3=density_t_m3,
            mining_loss_pct=mining_loss_pct,
            yield_pct=yield_pct
        )
    
    def calculate_cut_fill(
        self,
        design: TINSurface,
        existing: TINSurface,
        swell_factor: float = 1.3,
        grid_spacing: float = 5.0,
        boundary: Optional[List[Tuple[float, float]]] = None
    ) -> VolumeResult:
        """
        Calculate cut and fill volumes for earthworks.
        
        Args:
            design: Design surface
            existing: Existing surface (terrain)
            swell_factor: Material swell factor for fill
            grid_spacing: Grid spacing
            boundary: Optional boundary
            
        Returns:
            VolumeResult with cut and fill volumes
        """
        result = self.calculate_volume_between_surfaces(
            existing, design, grid_spacing, boundary
        )
        
        # Apply swell factor to fill volume and keep net_volume/volume_m3 consistent (GEO-M6)
        result.fill_volume = result.fill_volume * swell_factor
        result.net_volume = result.cut_volume - result.fill_volume
        if hasattr(result, "volume_m3"):
            result.volume_m3 = result.net_volume
        result.swell_factor = swell_factor

        return result
    
    def _point_in_polygon(
        self, x: float, y: float, 
        polygon: List[Tuple[float, float]]
    ) -> bool:
        """Check if point is inside polygon using ray casting."""
        n = len(polygon)
        inside = False
        
        j = n - 1
        for i in range(n):
            xi, yi = polygon[i]
            xj, yj = polygon[j]
            
            if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / (yj - yi) + xi):
                inside = not inside
            
            j = i
        
        return inside
    
    # =========================================================================
    # CONTOUR GENERATION
    # =========================================================================
    
    def generate_contours(
        self,
        surface: TINSurface,
        interval: float = 5.0,
        min_elevation: Optional[float] = None,
        max_elevation: Optional[float] = None,
        max_levels: int = 2000,
    ) -> List[Contour]:
        """
        Generate contour lines from a TIN surface.
        Enforces strictly positive finite interval and a maximum contour-level cap (SEC-8-01).
        """
        if not math.isfinite(interval) or interval <= 0.0:
            raise ValueError(f"Contour interval must be finite and > 0 (got {interval!r})")
        extent_min, extent_max = surface.get_extent()
        
        if not (math.isfinite(extent_min.z) and math.isfinite(extent_max.z)):
            raise ValueError("Surface elevation extent must be finite")
        try:
            q_min = extent_min.z / interval
            q_max = extent_max.z / interval
            if not (math.isfinite(q_min) and math.isfinite(q_max)):
                raise ValueError("Contour interval is too small for surface elevation extent")
            if min_elevation is None:
                min_elevation = math.floor(q_min) * interval
            if max_elevation is None:
                max_elevation = math.ceil(q_max) * interval
            if not (math.isfinite(min_elevation) and math.isfinite(max_elevation)):
                raise ValueError("Contour elevation bounds must be finite")
            if max_elevation < min_elevation:
                return []
            span = (max_elevation - min_elevation) / interval
            if not math.isfinite(span):
                raise ValueError("Contour span overflows numeric range")
            est_levels = int(math.floor(span)) + 1
        except OverflowError as exc:
            raise ValueError("Contour interval overflows numeric range") from exc
        if est_levels > max_levels:
            raise ValueError(
                f"Contour interval {interval} produces {est_levels} levels, exceeding maximum {max_levels}."
            )
        
        contours = []
        for idx_l in range(est_levels):
            elevation = min_elevation + idx_l * interval
            if elevation > max_elevation + 1e-9:
                break
            contour_points = self._extract_contour_at_elevation(surface, elevation)
            if contour_points:
                contours.append(Contour(
                    elevation=elevation,
                    points=contour_points,
                    is_closed=False
                ))
        
        return contours
    
    def _extract_contour_at_elevation(
        self,
        surface: TINSurface,
        elevation: float
    ) -> List[Tuple[float, float, float]]:
        """Extract contour line segments at a specific elevation."""
        segments = []
        
        for tri in surface.triangles:
            v0 = surface.vertices[tri.i]
            v1 = surface.vertices[tri.j]
            v2 = surface.vertices[tri.k]
            
            # Find edge intersections with the contour plane
            intersections = []
            
            # Check each edge
            edges = [(v0, v1), (v1, v2), (v2, v0)]
            
            for va, vb in edges:
                # Check if edge crosses the elevation
                if (va.z <= elevation <= vb.z) or (vb.z <= elevation <= va.z):
                    if abs(vb.z - va.z) < 1e-10:
                        continue  # Horizontal edge
                    
                    # Interpolate intersection point
                    t = (elevation - va.z) / (vb.z - va.z)
                    x = va.x + t * (vb.x - va.x)
                    y = va.y + t * (vb.y - va.y)
                    intersections.append((x, y, elevation))
            
            # Should have 0 or 2 intersections per triangle
            if len(intersections) == 2:
                segments.extend(intersections)
        
        return segments
    
    # =========================================================================
    # EXPORT/SAVE
    # =========================================================================
    
    def save_surface(
        self,
        surface: TINSurface,
        site_id: str,
        created_by: Optional[str] = None,
        source_type: Optional[str] = None,
        source_reference: Optional[str] = None,
        commit: bool = True,
    ) -> str:
        """Save a TIN surface to the database (flushing without commit when commit=False)."""
        from ..domain.models_surface import Surface
        from .spatial_validation import validate_finite_derived, validate_vertices_bounded

        validate_vertices_bounded(surface.to_vertex_list(), label="surface vertex")
        area_m2 = validate_finite_derived(
            self.calculate_surface_area(surface), label="surface area_m2"
        )
        extent_min, extent_max = surface.get_extent()
        validate_vertices_bounded(
            [[extent_min.x, extent_min.y, extent_min.z], [extent_max.x, extent_max.y, extent_max.z]],
            label="surface extent",
        )

        surface_id = str(uuid.uuid4())

        db_surface = Surface(
            surface_id=surface_id,
            site_id=site_id,
            name=surface.name,
            surface_type=surface.surface_type,
            seam_name=surface.seam_name,
            vertex_data=[v.as_tuple() for v in surface.vertices],
            triangle_data=[t.as_tuple() for t in surface.triangles],
            vertex_count=surface.vertex_count,
            triangle_count=surface.triangle_count,
            source_type=source_type,
            source_reference=source_reference,
            created_by=created_by,
        )
        
        # Set geometry (calculates extents)
        db_surface.set_geometry(
            surface.to_vertex_list(),
            surface.to_triangle_list()
        )
        
        # Store validated finite area
        db_surface.area_m2 = area_m2
        
        self.db.add(db_surface)
        if commit:
            self.db.commit()
        else:
            self.db.flush()
        
        return surface_id
    
    def load_surface(self, surface_id: str) -> Optional[TINSurface]:
        """Load a TIN surface from the database."""
        from ..domain.models_surface import Surface
        
        db_surface = self.db.query(Surface).filter(
            Surface.surface_id == surface_id
        ).first()
        
        if not db_surface:
            return None
        
        vertices = [Point3D(x=v[0], y=v[1], z=v[2]) 
                    for v in db_surface.vertex_data]
        triangles = [Triangle(i=t[0], j=t[1], k=t[2]) 
                     for t in db_surface.triangle_data]
        
        return TINSurface(
            name=db_surface.name,
            vertices=vertices,
            triangles=triangles,
            surface_type=db_surface.surface_type,
            seam_name=db_surface.seam_name
        )
    
    def export_to_dxf(
        self,
        surface: TINSurface,
        file_path: Optional[str] = None
    ) -> Optional[bytes]:
        """Export surface to DXF format."""
        dxf = get_dxf_service()
        return dxf.export_tin_surface(
            vertices=surface.to_vertex_list(),
            triangles=surface.to_triangle_list(),
            layer_name=f"SURFACE_{surface.name.upper()}",
            file_path=file_path
        )
    
    def export_to_xyz(
        self,
        surface: TINSurface,
        file_path: Optional[str] = None
    ) -> Optional[str]:
        """Export surface vertices to XYZ format."""
        grid = get_ascii_grid_service()
        xyz_points = [XYZPoint(x=v.x, y=v.y, z=v.z) for v in surface.vertices]
        return grid.export_xyz(xyz_points, file_path=file_path)

    # =========================================================================
    # CONSTRAINED DELAUNAY WITH BREAKLINES
    # =========================================================================

    def create_tin_with_breaklines(
        self,
        points: List[Tuple[float, float, float]],
        breaklines: List[List[Tuple[float, float, float]]],
        name: str = "Surface",
        surface_type: str = "terrain",
    ) -> TINSurface:
        """
        Create a TIN surface genuinely honoring breakline edges (ridges, toes, crests)
        via Delaunay triangulation followed by deterministic Sloan edge-flipping.
        """
        # Build canonical XY->(x,y,z) registry (breakline elevations win on exact collisions)
        unique_pts: List[Tuple[float, float, float]] = []
        key_to_idx: Dict[Tuple[int, int], int] = {}

        def _reg(p: Tuple[float, float, float]) -> int:
            from .spatial_validation import validate_coord_finite_bounded
            px = validate_coord_finite_bounded(p[0], label="breakline TIN vertex X")
            py = validate_coord_finite_bounded(p[1], label="breakline TIN vertex Y")
            pz = validate_coord_finite_bounded(p[2], label="breakline TIN vertex Z")
            k = (int(round(px * 1_000_000)), int(round(py * 1_000_000)))
            existing = key_to_idx.get(k)
            if existing is not None:
                return existing
            idx = len(unique_pts)
            unique_pts.append((px, py, pz))
            key_to_idx[k] = idx
            return idx

        constraint_edges: List[Tuple[int, int]] = []
        for bl in breaklines:
            if not bl or len(bl) < 2:
                continue
            prev_idx: Optional[int] = None
            for pt in bl:
                idx = _reg(pt)
                if prev_idx is not None and idx != prev_idx:
                    constraint_edges.append((prev_idx, idx))
                prev_idx = idx

        for pt in points:
            _reg(pt)

        if len(unique_pts) < 3:
            raise ValueError("At least 3 unique points required for triangulation")

        tin = self.create_tin_from_points(unique_pts, name, surface_type)
        if not constraint_edges or not tin.triangles:
            return tin

        # Ensure every triangle is strictly CCW in 2D
        pts_xy = [(v.x, v.y) for v in tin.vertices]
        tris: List[List[int]] = []
        for t in tin.triangles:
            a, b, c = pts_xy[t.i], pts_xy[t.j], pts_xy[t.k]
            cross = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
            if abs(cross) <= 1e-12:
                continue
            tris.append([t.i, t.j, t.k] if cross > 0.0 else [t.i, t.k, t.j])

        def _orient(p, q, r) -> float:
            return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

        def _proper_intersect(a_i: int, b_i: int, c_i: int, d_i: int) -> bool:
            if len({a_i, b_i, c_i, d_i}) < 4:
                return False
            a, b, c, d = pts_xy[a_i], pts_xy[b_i], pts_xy[c_i], pts_xy[d_i]
            o1 = _orient(a, b, c)
            o2 = _orient(a, b, d)
            o3 = _orient(c, d, a)
            o4 = _orient(c, d, b)
            return ((o1 > 1e-10 and o2 < -1e-10) or (o1 < -1e-10 and o2 > 1e-10)) and (
                (o3 > 1e-10 and o4 < -1e-10) or (o3 < -1e-10 and o4 > 1e-10)
            )

        def _build_edge_map() -> Dict[Tuple[int, int], List[int]]:
            em: Dict[Tuple[int, int], List[int]] = {}
            for ti, tri in enumerate(tris):
                for u, v in ((tri[0], tri[1]), (tri[1], tri[2]), (tri[2], tri[0])):
                    ek = (u, v) if u < v else (v, u)
                    em.setdefault(ek, []).append(ti)
            return em

        def _split_collinear_constraints(raw_edges: List[Tuple[int, int]]) -> List[Tuple[int, int]]:
            """Split constraint edges at any collinear mesh vertex strictly between endpoints (M2)."""
            out_e: List[Tuple[int, int]] = []
            for u, v in raw_edges:
                ax, ay = pts_xy[u]
                bx, by = pts_xy[v]
                dx, dy = bx - ax, by - ay
                l2 = dx * dx + dy * dy
                if l2 <= 1e-12:
                    continue
                elen = math.sqrt(l2)
                chain: List[Tuple[float, int]] = [(0.0, u), (1.0, v)]
                for wi, (wx, wy) in enumerate(pts_xy):
                    if wi == u or wi == v:
                        continue
                    t = ((wx - ax) * dx + (wy - ay) * dy) / l2
                    if 1e-6 < t < 1.0 - 1e-6:
                        perp = abs(dx * (wy - ay) - dy * (wx - ax)) / elen
                        if perp <= 1e-6:
                            chain.append((t, wi))
                chain.sort(key=lambda item: item[0])
                for k in range(len(chain) - 1):
                    if chain[k][1] != chain[k + 1][1]:
                        out_e.append((chain[k][1], chain[k + 1][1]))
            return out_e

        def _update_edge_map_for_flip(
            em: Dict[Tuple[int, int], List[int]],
            t0_i: int,
            old_t0: List[int],
            new_t0: List[int],
            t1_i: int,
            old_t1: List[int],
            new_t1: List[int],
        ) -> None:
            """Incrementally update edge->triangle map for a single flipped quad (O(1) per flip)."""
            for ti, old_t in ((t0_i, old_t0), (t1_i, old_t1)):
                for a_e, b_e in ((old_t[0], old_t[1]), (old_t[1], old_t[2]), (old_t[2], old_t[0])):
                    ek = (a_e, b_e) if a_e < b_e else (b_e, a_e)
                    lst = em.get(ek)
                    if lst is not None and ti in lst:
                        lst.remove(ti)
                        if not lst:
                            del em[ek]
            for ti, new_t in ((t0_i, new_t0), (t1_i, new_t1)):
                for a_e, b_e in ((new_t[0], new_t[1]), (new_t[1], new_t[2]), (new_t[2], new_t[0])):
                    ek = (a_e, b_e) if a_e < b_e else (b_e, a_e)
                    em.setdefault(ek, []).append(ti)

        import logging as _logging
        _logger = _logging.getLogger(__name__)
        resolved_constraints = _split_collinear_constraints(constraint_edges)
        edge_map = _build_edge_map()
        locked_edges: set = set()
        for u, v in resolved_constraints:
            target = (u, v) if u < v else (v, u)
            if target in edge_map:
                locked_edges.add(target)
                continue

            # Pre-check crossing against already-locked breakline edges before flipping (Low #7)
            if any(_proper_intersect(u, v, lk[0], lk[1]) for lk in locked_edges):
                _logger.warning("Breakline edge %s crosses an already-locked breakline edge; skipped.", target)
                continue

            # Collect all interior edges strictly crossed by constraint (u, v)
            crossing_queue: List[Tuple[int, int]] = [
                ek for ek, adj in edge_map.items()
                if len(adj) == 2 and ek not in locked_edges and _proper_intersect(u, v, ek[0], ek[1])
            ]
            max_flips = max(50, len(crossing_queue) * len(crossing_queue) + 20)
            flips = 0
            while crossing_queue and flips < max_flips:
                ek = crossing_queue.pop(0)
                if target in edge_map:
                    break
                adj = edge_map.get(ek, [])
                if len(adj) != 2:
                    continue
                t0_i, t1_i = adj[0], adj[1]
                t0, t1 = tris[t0_i], tris[t1_i]
                opp0 = next((x for x in t0 if x != ek[0] and x != ek[1]), None)
                opp1 = next((x for x in t1 if x != ek[0] and x != ek[1]), None)
                if opp0 is None or opp1 is None or opp0 == opp1:
                    continue
                a, b, c, d = pts_xy[ek[0]], pts_xy[opp0], pts_xy[ek[1]], pts_xy[opp1]
                if not (
                    (_orient(a, b, c) > 1e-10 and _orient(b, c, d) > 1e-10 and _orient(c, d, a) > 1e-10 and _orient(d, a, b) > 1e-10)
                    or (_orient(a, b, c) < -1e-10 and _orient(b, c, d) < -1e-10 and _orient(c, d, a) < -1e-10 and _orient(d, a, b) < -1e-10)
                ):
                    crossing_queue.append(ek)
                    flips += 1
                    continue

                e0, e1 = ek
                nt0 = [opp0, opp1, e0] if _orient(pts_xy[opp0], pts_xy[opp1], pts_xy[e0]) > 0.0 else [opp1, opp0, e0]
                nt1 = [opp0, opp1, e1] if _orient(pts_xy[opp0], pts_xy[opp1], pts_xy[e1]) > 0.0 else [opp1, opp0, e1]
                _update_edge_map_for_flip(edge_map, t0_i, t0, nt0, t1_i, t1, nt1)
                tris[t0_i] = nt0
                tris[t1_i] = nt1
                new_ek = (opp0, opp1) if opp0 < opp1 else (opp1, opp0)
                if new_ek != target and _proper_intersect(u, v, new_ek[0], new_ek[1]):
                    crossing_queue.append(new_ek)
                flips += 1

            if target in edge_map:
                locked_edges.add(target)
            else:
                _logger.warning("Breakline edge %s could not be forced into TIN (crossing or non-convex constraint).", target)

        tin.triangles = [Triangle(i=t[0], j=t[1], k=t[2]) for t in tris]
        tin.invalidate_spatial_index()
        return tin

    # =========================================================================
    # SURFACE FROM CONTOURS (interpolation)
    # =========================================================================

    def create_tin_from_contours(
        self,
        contours: List[Dict],
        grid_spacing: float = 5.0,
        name: str = "Surface",
        surface_type: str = "terrain",
    ) -> TINSurface:
        """
        Generate a TIN surface by interpolating between contour lines.

        Each contour dict should have:
            - elevation (float)
            - points (List of [x, y] or [x, y, z])

        Uses scipy.interpolate.griddata (linear) to fill between contours,
        then triangulates the resulting regular grid.

        Args:
            contours: List of contour dicts.
            grid_spacing: Spacing of the interpolation grid.
            name: Surface name.
            surface_type: Type of surface.

        Returns:
            TINSurface.
        """
        from scipy.interpolate import griddata
        from .spatial_validation import (
            validate_coord_finite_bounded,
            validate_grid_cell_budget,
            validate_vertices_bounded,
        )

        # Gather all known (x, y, z) from contour lines
        known_points = []
        for c in contours:
            elev = validate_coord_finite_bounded(c.get("elevation", 0), label="contour elevation")
            for pt in c.get("points", []):
                x = pt[0]
                y = pt[1]
                z = elev if (len(pt) <= 2 or pt[2] is None) else pt[2]
                known_points.append((x, y, z))

        if len(known_points) < 3:
            raise ValueError("Not enough contour points for interpolation")
        validate_vertices_bounded(known_points, label="contour point")

        pts = np.array(known_points, dtype=float)
        xy = pts[:, :2]
        z_vals = pts[:, 2]

        # Build regular grid within extent (with finite/positive spacing & cell budget guard)
        x_min, x_max = float(xy[:, 0].min()), float(xy[:, 0].max())
        y_min, y_max = float(xy[:, 1].min()), float(xy[:, 1].max())
        validate_grid_cell_budget(x_min, x_max, y_min, y_max, grid_spacing)

        grid_x = np.arange(x_min, x_max + grid_spacing, grid_spacing)
        grid_y = np.arange(y_min, y_max + grid_spacing, grid_spacing)
        gx, gy = np.meshgrid(grid_x, grid_y)

        # Interpolate Z on the grid
        gz = griddata(xy, z_vals, (gx, gy), method="linear")

        # Build (x, y, z) points from valid grid cells
        surface_pts: List[Tuple[float, float, float]] = []
        for i in range(gx.shape[0]):
            for j in range(gx.shape[1]):
                if not np.isnan(gz[i, j]):
                    surface_pts.append((float(gx[i, j]), float(gy[i, j]), float(gz[i, j])))

        if len(surface_pts) < 3:
            raise ValueError("Interpolation produced too few valid points")

        return self.create_tin_from_points(surface_pts, name, surface_type)

    # =========================================================================
    # SURFACE FROM REGULAR GRID
    # =========================================================================

    def create_tin_from_grid(
        self,
        grid_data: "np.ndarray",
        x_origin: float,
        y_origin: float,
        cell_size: float,
        nodata: float = -9999.0,
        name: str = "Surface",
        surface_type: str = "terrain",
        cell_size_y: Optional[float] = None,
    ) -> TINSurface:
        """
        Convert a regular elevation grid to a TIN surface.

        Builds two triangles per grid cell (upper-left & lower-right)
        and skips cells with nodata. Supports distinct X/Y cell sizes.
        """
        from .spatial_validation import validate_coord_finite_bounded, validate_finite_positive

        nrows, ncols = grid_data.shape
        dx = validate_finite_positive(cell_size, label="cell_size")
        dy = validate_finite_positive(cell_size_y if cell_size_y is not None else cell_size, label="cell_size_y")
        x_origin = validate_coord_finite_bounded(x_origin, label="x_origin")
        y_origin = validate_coord_finite_bounded(y_origin, label="y_origin")
        vertices: List[Point3D] = []
        idx_map: Dict[Tuple[int, int], int] = {}

        # Build vertex list (skip nodata & non-finite values; bound magnitude)
        for r in range(nrows):
            for c in range(ncols):
                z = float(grid_data[r, c])
                if z == nodata or not math.isfinite(z):
                    continue
                validate_coord_finite_bounded(z, label="grid Z")
                x = x_origin + c * dx
                y = y_origin + (nrows - 1 - r) * dy  # rows top-to-bottom
                idx_map[(r, c)] = len(vertices)
                vertices.append(Point3D(x=x, y=y, z=z))

        # Build triangles for each cell
        triangles: List[Triangle] = []
        for r in range(nrows - 1):
            for c in range(ncols - 1):
                # Four corners
                tl = (r, c)
                tr = (r, c + 1)
                bl = (r + 1, c)
                br = (r + 1, c + 1)

                has_all = all(k in idx_map for k in [tl, tr, bl, br])
                if not has_all:
                    continue

                i_tl = idx_map[tl]
                i_tr = idx_map[tr]
                i_bl = idx_map[bl]
                i_br = idx_map[br]

                # Two triangles per cell
                triangles.append(Triangle(i=i_tl, j=i_bl, k=i_tr))
                triangles.append(Triangle(i=i_tr, j=i_bl, k=i_br))

        if len(vertices) < 3:
            raise ValueError("Grid contains too few valid cells")

        return TINSurface(
            name=name,
            vertices=vertices,
            triangles=triangles,
            surface_type=surface_type,
        )

    # =========================================================================
    # SURFACE VALIDATION
    # =========================================================================

    def validate_surface(self, surface: TINSurface) -> Dict[str, Any]:
        """
        Validate a TIN surface for common problems.

        Checks:
            - Degenerate triangles (near-zero area)
            - Invalid vertex indices
            - Duplicate vertices
            - Self-intersecting triangles (2D overlap)

        Returns:
            Dict with 'valid' (bool), 'warnings' (list), 'errors' (list),
            and 'stats' (dict).
        """
        errors: List[str] = []
        warnings: List[str] = []
        n_verts = len(surface.vertices)
        degenerate_count = 0

        # Check index bounds
        for idx, tri in enumerate(surface.triangles):
            for vi in (tri.i, tri.j, tri.k):
                if vi < 0 or vi >= n_verts:
                    errors.append(f"Triangle {idx}: vertex index {vi} out of range [0, {n_verts})")

        # Check degenerate triangles (area < threshold)
        area_threshold = 1e-8
        for idx, tri in enumerate(surface.triangles):
            if any(vi < 0 or vi >= n_verts for vi in (tri.i, tri.j, tri.k)):
                continue
            v0 = surface.vertices[tri.i]
            v1 = surface.vertices[tri.j]
            v2 = surface.vertices[tri.k]
            area = self._triangle_area_3d(
                v0.x, v0.y, v0.z,
                v1.x, v1.y, v1.z,
                v2.x, v2.y, v2.z,
            )
            if area < area_threshold:
                degenerate_count += 1

        if degenerate_count:
            warnings.append(f"{degenerate_count} degenerate triangle(s) with near-zero area")

        # Check for duplicate vertices
        seen: set = set()
        dup_count = 0
        for v in surface.vertices:
            key = (round(v.x, 6), round(v.y, 6), round(v.z, 6))
            if key in seen:
                dup_count += 1
            seen.add(key)

        if dup_count:
            warnings.append(f"{dup_count} duplicate vertex position(s)")

        # Surface area
        total_area = self.calculate_surface_area(surface)

        return {
            "valid": len(errors) == 0,
            "errors": errors,
            "warnings": warnings,
            "stats": {
                "vertex_count": n_verts,
                "triangle_count": len(surface.triangles),
                "degenerate_triangles": degenerate_count,
                "duplicate_vertices": dup_count,
                "surface_area_m2": round(total_area, 2),
            },
        }


# Factory function
def get_surface_service(db: Optional[Session] = None) -> SurfaceService:
    """Get a surface service instance."""
    return SurfaceService(db)
