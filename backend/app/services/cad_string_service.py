"""
CAD String Service - Phase 2

Comprehensive service for CAD string (polyline) operations.
Supports all mining string types with geometry operations.

Features:
- CRUD operations for strings
- Vertex manipulation (insert, delete, move)
- String operations (split, merge, reverse, offset)
- Analysis (length, area, gradient, intersections)
- Surface projection
"""

from dataclasses import dataclass, field
from typing import List, Dict, Tuple, Optional, Any, Union
from enum import Enum
import math
import uuid
import datetime
import logging

from sqlalchemy.orm import Session

try:
    from shapely.geometry import LineString, Polygon, Point
    from shapely.ops import split, nearest_points
    from shapely import buffer, simplify
    SHAPELY_AVAILABLE = True
except ImportError:
    SHAPELY_AVAILABLE = False

from ..domain.models_surface import CADString, StringType


# =============================================================================
# Data Classes
# =============================================================================

@dataclass
class Vertex:
    """A 3D vertex point."""
    x: float
    y: float
    z: float
    
    def to_tuple(self) -> Tuple[float, float, float]:
        return (self.x, self.y, self.z)
    
    def distance_to(self, other: 'Vertex') -> float:
        """Calculate 3D distance to another vertex (overflow-safe)."""
        return math.hypot(self.x - other.x, self.y - other.y, self.z - other.z)
    
    def distance_2d_to(self, other: 'Vertex') -> float:
        """Calculate 2D (XY) distance to another vertex (overflow-safe)."""
        return math.hypot(self.x - other.x, self.y - other.y)


@dataclass
class StringGeometry:
    """Geometry of a CAD string."""
    vertices: List[Tuple[float, float, float]]
    is_closed: bool
    
    @property
    def length_3d(self) -> float:
        """Calculate 3D polyline length (overflow-safe)."""
        if len(self.vertices) < 2:
            return 0.0
        
        total = 0.0
        for i in range(len(self.vertices) - 1):
            total += math.hypot(
                self.vertices[i+1][0] - self.vertices[i][0],
                self.vertices[i+1][1] - self.vertices[i][1],
                self.vertices[i+1][2] - self.vertices[i][2],
            )
        
        if self.is_closed and len(self.vertices) > 2:
            total += math.hypot(
                self.vertices[0][0] - self.vertices[-1][0],
                self.vertices[0][1] - self.vertices[-1][1],
                self.vertices[0][2] - self.vertices[-1][2],
            )
        
        return total
    
    @property
    def length_2d(self) -> float:
        """Calculate 2D (XY) polyline length (overflow-safe)."""
        if len(self.vertices) < 2:
            return 0.0
        
        total = 0.0
        for i in range(len(self.vertices) - 1):
            total += math.hypot(
                self.vertices[i+1][0] - self.vertices[i][0],
                self.vertices[i+1][1] - self.vertices[i][1],
            )
        
        if self.is_closed and len(self.vertices) > 2:
            total += math.hypot(
                self.vertices[0][0] - self.vertices[-1][0],
                self.vertices[0][1] - self.vertices[-1][1],
            )
        
        return total
    
    @property
    def area(self) -> Optional[float]:
        """Calculate area if closed polygon (2D, using shoelace formula)."""
        if not self.is_closed or len(self.vertices) < 3:
            return None
        
        n = len(self.vertices)
        area = 0.0
        for i in range(n):
            j = (i + 1) % n
            area += self.vertices[i][0] * self.vertices[j][1]
            area -= self.vertices[j][0] * self.vertices[i][1]
        
        return abs(area) / 2.0


@dataclass
class GradientInfo:
    """Gradient information for a string."""
    min_gradient: float  # As percentage
    max_gradient: float
    avg_gradient: float
    segment_gradients: List[float]  # Gradient per segment

    def __contains__(self, key: str) -> bool:
        return key in {"min_gradient", "max_gradient", "avg_gradient", "segment_gradients"}

    def __getitem__(self, key: str):
        return getattr(self, key)


@dataclass
class IntersectionPoint:
    """Point where two strings intersect."""
    x: float
    y: float
    z: Optional[float]
    segment_index_1: int
    segment_index_2: int


# =============================================================================
# CAD String Service
# =============================================================================

class CADStringService:
    """
    Service for managing CAD strings (polylines).
    
    Provides comprehensive operations for mining CAD data:
    - CRUD operations
    - Geometry manipulation
    - Analysis and measurements
    - Surface projection
    """
    
    def __init__(self, db: Session):
        """Initialize with database session."""
        self.db = db
        self.logger = logging.getLogger(__name__)

    @staticmethod
    def _get_vertices(string: Any) -> List[Tuple[float, float, float]]:
        """Return normalized vertices from either `.vertices` or `.vertex_data`."""
        vertices = getattr(string, "vertices", None)
        if isinstance(vertices, list):
            return vertices

        vertex_data = getattr(string, "vertex_data", None)
        if isinstance(vertex_data, list):
            return [tuple(v) for v in vertex_data]

        return []
    
    # =========================================================================
    # CRUD Operations
    # =========================================================================
    
    def create_string(
        self,
        site_id: str,
        name: str,
        vertices: List[Tuple[float, float, float]],
        string_type: str = "custom",
        is_closed: bool = False,
        layer: str = "DEFAULT",
        description: str = None,
        color: str = None,
        line_weight: float = 1.0,
        elevation: float = None,
        surface_id: str = None,
        parent_string_id: str = None,
        commit: bool = True,
    ) -> CADString:
        """
        Create a new CAD string.
        
        Args:
            site_id: Site identifier
            name: String name
            vertices: List of (x, y, z) tuples
            string_type: Type from StringType enum
            is_closed: Whether polyline is closed
            layer: CAD layer name
            description: Optional description
            color: Hex color code
            line_weight: Line width
            elevation: For contour strings
            surface_id: Associated surface
            
        Returns:
            Created CADString object
        """
        if len(vertices) < 2:
            raise ValueError("At least 2 vertices required")
        from .spatial_validation import validate_vertices_bounded
        validate_vertices_bounded(vertices, label="CAD string vertex")
        
        if surface_id:
            from ..domain.models_surface import Surface

            surf_row = (
                self.db.query(Surface.site_id)
                .filter(Surface.surface_id == surface_id)
                .first()
            )
            if not surf_row:
                raise ValueError("Target surface not found")
            if str(surf_row[0]) != str(site_id):
                raise ValueError("Surface must belong to the same site as the CAD string")

        string = CADString(
            string_id=str(uuid.uuid4()),
            site_id=site_id,
            name=name,
            description=description,
            layer=layer,
            string_type=string_type,
            vertex_data=[list(v) for v in vertices],
            is_closed=is_closed,
            surface_id=surface_id,
            parent_string_id=parent_string_id,
            elevation=elevation,
            color=color,
            line_weight=line_weight,
            created_at=datetime.datetime.utcnow()
        )
        
        self.db.add(string)
        try:
            if commit:
                self.db.commit()
                self.db.refresh(string)
            else:
                self.db.flush()
        except Exception:
            self.db.rollback()
            raise
        
        self.logger.info(f"Created CAD string: {name} ({string_type})")
        return string
    
    def get_string(self, string_id: str) -> Optional[CADString]:
        """Get a CAD string by ID."""
        return self.db.query(CADString).filter(
            CADString.string_id == string_id
        ).first()
    
    def list_strings(
        self,
        site_id: str,
        string_type: str = None,
        layer: str = None,
        surface_id: str = None
    ) -> List[CADString]:
        """
        List CAD strings with optional filters.
        
        Args:
            site_id: Site identifier
            string_type: Filter by string type
            layer: Filter by layer
            surface_id: Filter by associated surface
            
        Returns:
            List of matching CADString objects
        """
        query = self.db.query(CADString).filter(CADString.site_id == site_id)
        
        if string_type:
            query = query.filter(CADString.string_type == string_type)
        if layer:
            query = query.filter(CADString.layer == layer)
        if surface_id:
            query = query.filter(CADString.surface_id == surface_id)
        
        rows = query.order_by(CADString.name).all()
        if isinstance(rows, list):
            return rows
        try:
            return list(rows)
        except TypeError:
            return []
    
    def update_string(
        self,
        string_id: str,
        **kwargs
    ) -> Optional[CADString]:
        """
        Update a CAD string's properties.
        
        Allowed kwargs: name, description, layer, string_type, is_closed,
                        color, line_weight, elevation, surface_id
        """
        string = self.get_string(string_id)
        if not string:
            return None
        
        allowed = {'name', 'description', 'layer', 'string_type', 'is_closed',
                   'color', 'line_weight', 'elevation', 'surface_id'}
        
        for key, value in kwargs.items():
            if key in allowed:
                setattr(string, key, value)
        
        string.updated_at = datetime.datetime.utcnow()
        self.db.commit()
        self.db.refresh(string)
        
        return string
    
    def delete_string(self, string_id: str) -> bool:
        """Delete a CAD string (preserving sibling boolean component parts instead of cascading)."""
        string = self.get_string(string_id)
        if not string:
            return False

        # Detach non-hole sibling parts before deleting root so ON DELETE CASCADE only removes this string's holes
        siblings = (
            self.db.query(CADString)
            .filter(CADString.parent_string_id == string.string_id, CADString.string_type != "hole")
            .order_by(CADString.created_at.asc(), CADString.string_id.asc())
            .all()
        )
        if siblings:
            new_root = siblings[0]
            new_root.parent_string_id = string.parent_string_id
            for other in siblings[1:]:
                other.parent_string_id = new_root.string_id
            self.db.flush()

        self.db.delete(string)
        self.db.commit()
        return True
    
    # =========================================================================
    # Vertex Operations
    # =========================================================================
    
    def get_vertices(self, string_id: str) -> List[Tuple[float, float, float]]:
        """Get vertices of a string."""
        string = self.get_string(string_id)
        if not string:
            return []
        return string.vertices
    
    def set_vertices(
        self,
        string_id: str,
        vertices: List[Tuple[float, float, float]]
    ) -> bool:
        """Replace all vertices of a string."""
        string = self.get_string(string_id)
        if not string:
            return False
        
        if len(vertices) < 2:
            raise ValueError("At least 2 vertices required")
        from .spatial_validation import validate_vertices_bounded
        validate_vertices_bounded(vertices, label="CAD string vertex")
        
        string.vertex_data = [list(v) for v in vertices]
        string.updated_at = datetime.datetime.utcnow()
        self.db.commit()
        return True
    
    def insert_vertex(
        self,
        string_id: str,
        index: int,
        x,
        y: float = None,
        z: float = None
    ) -> bool:
        """Insert a vertex at the specified index."""
        string = self.get_string(string_id)
        if not string:
            return False
        
        vertices = list(string.vertex_data or [])
        if index < 0 or index > len(vertices):
            raise ValueError(f"Index {index} out of range")
        
        if isinstance(x, (list, tuple)) and len(x) >= 3:
            vx, vy, vz = float(x[0]), float(x[1]), float(x[2])
        else:
            if y is None or z is None:
                raise ValueError("Vertex requires x, y, z coordinates")
            vx, vy, vz = float(x), float(y), float(z)

        from .spatial_validation import validate_vertices_bounded
        validate_vertices_bounded([(vx, vy, vz)], label="CAD string vertex")

        vertices.insert(index, [vx, vy, vz])
        string.vertex_data = vertices
        string.updated_at = datetime.datetime.utcnow()
        self.db.commit()
        return True
    
    def delete_vertex(self, string_id: str, index: int) -> bool:
        """Delete a vertex at the specified index."""
        string = self.get_string(string_id)
        if not string:
            return False
        
        vertices = list(string.vertex_data or [])
        if index < 0 or index >= len(vertices):
            raise ValueError(f"Index {index} out of range")
        
        if len(vertices) <= 2:
            raise ValueError("Cannot delete: minimum 2 vertices required")
        
        del vertices[index]
        string.vertex_data = vertices
        string.updated_at = datetime.datetime.utcnow()
        self.db.commit()
        return True
    
    def move_vertex(
        self,
        string_id: str,
        index: int,
        x: float,
        y: float,
        z: float
    ) -> bool:
        """Move a vertex to a new position."""
        string = self.get_string(string_id)
        if not string:
            return False
        
        vertices = list(string.vertex_data or [])
        if index < 0 or index >= len(vertices):
            raise ValueError(f"Index {index} out of range")
        
        from .spatial_validation import validate_vertices_bounded
        validate_vertices_bounded([(x, y, z)], label="CAD string vertex")

        vertices[index] = [x, y, z]
        string.vertex_data = vertices
        string.updated_at = datetime.datetime.utcnow()
        self.db.commit()
        return True
    
    # =========================================================================
    # Geometry Operations
    # =========================================================================
    
    def split_string(
        self,
        string_id: str,
        vertex_index: int
    ) -> Tuple[Optional[CADString], Optional[CADString]]:
        """
        Split a string at the specified vertex index.
        
        Returns two new strings, original is deleted.
        """
        string = self.get_string(string_id)
        if not string:
            return None, None
        
        vertices = self._get_vertices(string)
        if vertex_index <= 0 or vertex_index >= len(vertices) - 1:
            raise ValueError("Split index must be between first and last vertex")
        
        # Create two new strings
        verts1 = vertices[:vertex_index + 1]
        verts2 = vertices[vertex_index:]
        
        string1 = self.create_string(
            site_id=string.site_id,
            name=f"{string.name}_part1",
            vertices=verts1,
            string_type=string.string_type,
            is_closed=False,
            layer=string.layer,
            color=string.color,
            line_weight=string.line_weight
        )
        
        string2 = self.create_string(
            site_id=string.site_id,
            name=f"{string.name}_part2",
            vertices=verts2,
            string_type=string.string_type,
            is_closed=False,
            layer=string.layer,
            color=string.color,
            line_weight=string.line_weight
        )
        
        # Delete original
        self.delete_string(string_id)
        
        self.logger.info(f"Split string {string.name} at vertex {vertex_index}")
        return string1, string2
    
    def merge_strings(
        self,
        string_id_1: str,
        string_id_2: str,
        new_name: str = None,
        max_gap_m: Optional[float] = None,
        preserve_originals: bool = False,
    ) -> Optional[CADString]:
        """
        Merge two strings into one, choosing best endpoint orientation.
        Validates max_gap_m when provided and optionally preserves original strings.
        """
        string1 = self.get_string(string_id_1)
        string2 = self.get_string(string_id_2)
        
        if not string1 or not string2:
            return None
        
        if string1.site_id != string2.site_id:
            raise ValueError("Strings must belong to the same site")
        
        verts1 = list(string1.vertices)
        verts2 = list(string2.vertices)
        
        if verts1 and verts2:
            last = verts1[-1]
            d_fwd = math.sqrt((last[0] - verts2[0][0])**2 + (last[1] - verts2[0][1])**2 + (last[2] - verts2[0][2])**2)
            d_rev = math.sqrt((last[0] - verts2[-1][0])**2 + (last[1] - verts2[-1][1])**2 + (last[2] - verts2[-1][2])**2)
            if d_rev < d_fwd:
                verts2 = list(reversed(verts2))
                gap = d_rev
            else:
                gap = d_fwd
            if max_gap_m is not None and gap > float(max_gap_m):
                raise ValueError(
                    f"String endpoint gap ({gap:.3f}m) exceeds max_gap_m ({float(max_gap_m):.3f}m)."
                )
            combined = verts1 + (verts2[1:] if gap < 0.001 else verts2)
        else:
            combined = verts1 + verts2
        
        merged = self.create_string(
            site_id=string1.site_id,
            name=new_name or f"{string1.name}_{string2.name}_merged",
            vertices=combined,
            string_type=string1.string_type,
            is_closed=False,
            layer=string1.layer,
            color=string1.color,
            line_weight=string1.line_weight
        )
        
        if not preserve_originals:
            self.delete_string(string_id_1)
            self.delete_string(string_id_2)
        
        self.logger.info(f"Merged strings {string1.name} and {string2.name}")
        return merged
    
    def reverse_string(self, string_id: str) -> bool:
        """Reverse the direction of a string."""
        string = self.get_string(string_id)
        if not string:
            return False
        
        vertices = list(string.vertex_data or [])
        vertices.reverse()
        string.vertex_data = vertices
        string.updated_at = datetime.datetime.utcnow()
        self.db.commit()
        
        self.logger.info(f"Reversed string {string.name}")
        return True
    
    def close_string(self, string_id: str) -> bool:
        """Close an open string (connect last vertex to first)."""
        string = self.get_string(string_id)
        if not string:
            return False
        
        if string.is_closed:
            return True  # Already closed
        
        string.is_closed = True
        string.updated_at = datetime.datetime.utcnow()
        self.db.commit()
        return True
    
    def open_string(self, string_id: str) -> bool:
        """Open a closed string (break the closure)."""
        string = self.get_string(string_id)
        if not string:
            return False
        
        string.is_closed = False
        string.updated_at = datetime.datetime.utcnow()
        self.db.commit()
        return True
    
    # =========================================================================
    # Advanced Operations
    # =========================================================================
    
    def offset_string(
        self,
        string_id: str,
        distance: float,
        side: str = "left"  # "left" or "right"
    ) -> Optional[CADString]:
        """
        Create an offset (parallel) string.
        
        Args:
            string_id: Source string ID
            distance: Offset distance in coordinate units
            side: "left" or "right" relative to string direction
            
        Returns:
            New offset CADString
        """
        if not SHAPELY_AVAILABLE:
            raise ImportError("Shapely required for offset operations")
        
        string = self.get_string(string_id)
        if not string:
            return None
        
        vertices = string.vertices
        if len(vertices) < 2:
            return None
        
        # Create 2D linestring for buffering
        coords_2d = [(v[0], v[1]) for v in vertices]
        line = LineString(coords_2d)
        
        # Use single-side offset
        if side == "right":
            distance = -distance
        
        try:
            offset_line = line.parallel_offset(distance, 'left', join_style=2)
            
            if offset_line.is_empty:
                return None
            
            # Extract coordinates and add Z values
            offset_coords = list(offset_line.coords)
            
            # Interpolate Z values from original
            new_vertices = []
            for ox, oy in offset_coords:
                # Find nearest original point for Z
                min_dist = float('inf')
                nearest_z = 0.0
                for vx, vy, vz in vertices:
                    d = math.sqrt((ox - vx)**2 + (oy - vy)**2)
                    if d < min_dist:
                        min_dist = d
                        nearest_z = vz
                new_vertices.append((ox, oy, nearest_z))
            
            # Create new string
            return self.create_string(
                site_id=string.site_id,
                name=f"{string.name}_offset_{distance}m",
                vertices=new_vertices,
                string_type=string.string_type,
                is_closed=string.is_closed,
                layer=string.layer,
                color=string.color,
                line_weight=string.line_weight
            )
        except Exception as e:
            self.logger.error(f"Offset failed: {e}")
            return None
    
    def smooth_string(
        self,
        string_id: str,
        factor: float = 0.5,
        iterations: Optional[int] = None
    ) -> bool:
        """
        Smooth string vertices using Chaikin's algorithm.
        
        Args:
            string_id: String to smooth
            factor: Smoothing factor (0.0 = no change, 1.0 = maximum)
            
        Returns:
            Success status
        """
        string = self.get_string(string_id)
        if not string:
            return False
        
        vertices = self._get_vertices(string)
        if len(vertices) < 3:
            return False
        
        # Chaikin's corner cutting algorithm
        smoothing_iterations = iterations if iterations is not None else max(1, int(factor * 3))
        
        for _ in range(smoothing_iterations):
            new_vertices = []
            n = len(vertices)
            
            for i in range(n - 1):
                p1 = vertices[i]
                p2 = vertices[i + 1]
                
                # Create two new points at 1/4 and 3/4 positions
                q = (
                    0.75 * p1[0] + 0.25 * p2[0],
                    0.75 * p1[1] + 0.25 * p2[1],
                    0.75 * p1[2] + 0.25 * p2[2]
                )
                r = (
                    0.25 * p1[0] + 0.75 * p2[0],
                    0.25 * p1[1] + 0.75 * p2[1],
                    0.25 * p1[2] + 0.75 * p2[2]
                )
                new_vertices.extend([q, r])
            
            if string.is_closed:
                # Connect back to start
                p1 = vertices[-1]
                p2 = vertices[0]
                q = (
                    0.75 * p1[0] + 0.25 * p2[0],
                    0.75 * p1[1] + 0.25 * p2[1],
                    0.75 * p1[2] + 0.25 * p2[2]
                )
                r = (
                    0.25 * p1[0] + 0.75 * p2[0],
                    0.25 * p1[1] + 0.75 * p2[1],
                    0.25 * p1[2] + 0.75 * p2[2]
                )
                new_vertices.extend([q, r])
            
            vertices = new_vertices
        
        string.vertex_data = [list(v) for v in vertices]
        string.updated_at = datetime.datetime.utcnow()
        self.db.commit()
        
        self.logger.info(f"Smoothed string {string.name} with factor {factor}")
        return True
    
    def simplify_string(
        self,
        string_id: str,
        tolerance: float = 1.0
    ) -> bool:
        """
        Simplify string using Douglas-Peucker algorithm.
        
        Args:
            string_id: String to simplify
            tolerance: Maximum deviation from original line
            
        Returns:
            Success status
        """
        if not SHAPELY_AVAILABLE:
            raise ImportError("Shapely required for simplify operations")
        
        string = self.get_string(string_id)
        if not string:
            return False
        
        vertices = self._get_vertices(string)
        if len(vertices) < 3:
            return False
        
        # Create 2D linestring
        coords_2d = [(v[0], v[1]) for v in vertices]
        original_z = {(v[0], v[1]): v[2] for v in vertices}
        
        line = LineString(coords_2d)
        simplified = simplify(line, tolerance)
        
        # Extract simplified coordinates and restore Z
        new_vertices = []
        for x, y in simplified.coords:
            # Find nearest original Z
            min_dist = float('inf')
            nearest_z = 0.0
            for ox, oy, oz in vertices:
                d = (x - ox)**2 + (y - oy)**2
                if d < min_dist:
                    min_dist = d
                    nearest_z = oz
            new_vertices.append((x, y, nearest_z))
        
        if len(new_vertices) >= 2:
            string.vertex_data = [list(v) for v in new_vertices]
            string.updated_at = datetime.datetime.utcnow()
            self.db.commit()
            
            self.logger.info(f"Simplified string {string.name}: {len(vertices)} -> {len(new_vertices)} vertices")
            return True
        
        return False
    
    def densify_string(
        self,
        string_id: str,
        max_segment_length: float
    ) -> bool:
        """
        Add vertices to ensure no segment exceeds max length.
        
        Args:
            string_id: String to densify
            max_segment_length: Maximum distance between vertices
            
        Returns:
            Success status
        """
        from .spatial_validation import validate_finite_positive
        max_seg = validate_finite_positive(max_segment_length, label="max_segment_length")
        MAX_DENSIFY_SEGMENTS = 100_000

        string = self.get_string(string_id)
        if not string:
            return False
        
        vertices = string.vertices
        if len(vertices) < 2:
            return False
        
        new_vertices = [vertices[0]]
        added_total = 0
        
        for i in range(len(vertices) - 1):
            p1 = vertices[i]
            p2 = vertices[i + 1]
            
            # Calculate segment length (overflow-safe)
            dx = p2[0] - p1[0]
            dy = p2[1] - p1[1]
            dz = p2[2] - p1[2]
            length = math.hypot(dx, dy, dz)
            
            if length > max_seg:
                if length > (MAX_DENSIFY_SEGMENTS - added_total) * max_seg:
                    raise ValueError(
                        f"Densification would exceed safe limit of {MAX_DENSIFY_SEGMENTS:,} vertices. "
                        "Increase max_segment_length."
                    )
                # Add intermediate points
                n_segments = math.ceil(length / max_seg)
                added_total += max(0, n_segments - 1)
                for j in range(1, n_segments):
                    t = j / n_segments
                    new_vertices.append((
                        p1[0] + t * dx,
                        p1[1] + t * dy,
                        p1[2] + t * dz
                    ))
            
            new_vertices.append(p2)
        
        string.vertex_data = [list(v) for v in new_vertices]
        string.updated_at = datetime.datetime.utcnow()
        self.db.commit()
        
        self.logger.info(f"Densified string {string.name}: {len(vertices)} -> {len(new_vertices)} vertices")
        return True
    
    def project_to_elevation(
        self,
        string_id: str,
        elevation: float
    ) -> bool:
        """Set all vertices to a constant elevation."""
        from .spatial_validation import validate_coord_finite_bounded
        elev_v = validate_coord_finite_bounded(elevation, label="elevation")
        string = self.get_string(string_id)
        if not string:
            return False
        
        vertices = [(v[0], v[1], elev_v) for v in string.vertices]
        string.vertex_data = [list(v) for v in vertices]
        string.elevation = elev_v
        string.updated_at = datetime.datetime.utcnow()
        self.db.commit()
        
        return True
    
    def buffer_string(
        self,
        string_id: str,
        distance: float
    ) -> Optional[CADString]:
        """
        Create a polygon buffer around a string.
        
        Returns a closed polygon string.
        """
        if not SHAPELY_AVAILABLE:
            raise ImportError("Shapely required for buffer operations")
        
        string = self.get_string(string_id)
        if not string:
            return None
        
        vertices = string.vertices
        if len(vertices) < 2:
            return None
        
        # Average Z for result
        avg_z = sum(v[2] for v in vertices) / len(vertices)
        
        # Create 2D geometry and buffer
        coords_2d = [(v[0], v[1]) for v in vertices]
        
        if string.is_closed:
            geom = Polygon(coords_2d)
        else:
            geom = LineString(coords_2d)
        
        buffered = buffer(geom, distance, cap_style=2, join_style=2)
        
        if buffered.is_empty:
            return None
        
        # Extract exterior ring
        if hasattr(buffered, 'exterior'):
            coords = list(buffered.exterior.coords)
        else:
            return None
        
        # Add Z value
        buffer_vertices = [(x, y, avg_z) for x, y in coords]
        
        return self.create_string(
            site_id=string.site_id,
            name=f"{string.name}_buffer_{distance}m",
            vertices=buffer_vertices,
            string_type="boundary",
            is_closed=True,
            layer=string.layer,
            color=string.color
        )
    
    # =========================================================================
    # Analysis Operations
    # =========================================================================
    
    def calculate_length(self, string_id: str) -> Optional[float]:
        """Calculate 3D polyline length."""
        string = self.get_string(string_id)
        if not string:
            return None

        vertices = getattr(string, "vertices", None)
        if not isinstance(vertices, list):
            vertex_data = getattr(string, "vertex_data", None)
            vertices = vertex_data if isinstance(vertex_data, list) else []

        geom = StringGeometry(vertices=vertices, is_closed=bool(getattr(string, "is_closed", False)))
        return geom.length_3d
    
    @staticmethod
    def _net_polygon_areas(
        outer_verts: List[Tuple[float, float, float]],
        hole_verts_list: List[List[Tuple[float, float, float]]],
    ) -> Tuple[float, float, float]:
        """Compute (gross_area_m2, hole_area_m2, net_area_m2) via Shapely (no overlapping-hole double subtraction)."""
        gross = float(StringGeometry(vertices=outer_verts, is_closed=True).area or 0.0)
        valid_holes = [[(float(p[0]), float(p[1])) for p in hv] for hv in hole_verts_list if len(hv) >= 3]
        if not valid_holes:
            return gross, 0.0, gross
        try:
            from shapely.geometry import Polygon as _ShPoly
            from shapely.ops import unary_union as _sh_union

            ext_poly = _ShPoly([(float(p[0]), float(p[1])) for p in outer_verts])
            if not ext_poly.is_valid:
                ext_poly = ext_poly.buffer(0)
            h_polys = []
            for hr in valid_holes:
                hp = _ShPoly(hr)
                if not hp.is_valid:
                    hp = hp.buffer(0)
                if not hp.is_empty and hp.area > 1e-9:
                    h_polys.append(hp)
            if not h_polys:
                return float(ext_poly.area), 0.0, float(ext_poly.area)
            net_poly = ext_poly.difference(_sh_union(h_polys))
            net_a = max(0.0, float(net_poly.area))
            gross_a = float(ext_poly.area)
            return gross_a, max(0.0, gross_a - net_a), net_a
        except Exception:
            hole_a = sum(float(StringGeometry(vertices=hv, is_closed=True).area or 0.0) for hv in hole_verts_list if len(hv) >= 3)
            return gross, hole_a, max(0.0, gross - hole_a)

    def calculate_area(self, string_id: str) -> Optional[float]:
        """Calculate net area of closed polygon (subtracting linked interior hole rings)."""
        string = self.get_string(string_id)
        if not string or not string.is_closed:
            return None

        outer_verts = self._get_vertices(string)
        if len(outer_verts) < 3:
            return 0.0
        if getattr(string, "string_type", None) == "hole":
            return float(StringGeometry(vertices=outer_verts, is_closed=True).area or 0.0)
        holes = (
            self.db.query(CADString)
            .filter(
                CADString.parent_string_id == string.string_id,
                CADString.string_type == "hole",
            )
            .all()
        )
        _gross, _hole, net = self._net_polygon_areas(outer_verts, [self._get_vertices(h) for h in holes])
        return net
    
    def calculate_gradient(self, string_id: str) -> Optional[GradientInfo]:
        """
        Calculate gradient (slope) along string.
        
        Returns min, max, average gradients and per-segment values.
        """
        string = self.get_string(string_id)
        if not string:
            return None
        
        vertices = self._get_vertices(string)
        if len(vertices) < 2:
            return None
        
        gradients = []
        
        for i in range(len(vertices) - 1):
            p1 = vertices[i]
            p2 = vertices[i + 1]
            
            # Horizontal distance
            dx = p2[0] - p1[0]
            dy = p2[1] - p1[1]
            horiz_dist = math.sqrt(dx*dx + dy*dy)
            
            # Vertical change
            dz = p2[2] - p1[2]
            
            # Gradient as percentage
            if horiz_dist > 0.001:
                gradient = (dz / horiz_dist) * 100
            else:
                gradient = 0.0
            
            gradients.append(gradient)
        
        if not gradients:
            return None
        
        return GradientInfo(
            min_gradient=min(gradients),
            max_gradient=max(gradients),
            avg_gradient=sum(gradients) / len(gradients),
            segment_gradients=gradients
        )
    
    def find_intersections(
        self,
        string_id_1: str,
        string_id_2: str
    ) -> List[IntersectionPoint]:
        """
        Find intersection points between two strings.
        
        Returns list of intersection points in 2D (XY plane).
        """
        if not SHAPELY_AVAILABLE:
            raise ImportError("Shapely required for intersection operations")
        
        string1 = self.get_string(string_id_1)
        string2 = self.get_string(string_id_2)
        
        if not string1 or not string2:
            return []
        
        # Create 2D linestrings
        coords1 = [(v[0], v[1]) for v in string1.vertices]
        coords2 = [(v[0], v[1]) for v in string2.vertices]
        
        if string1.is_closed:
            line1 = Polygon(coords1).exterior
        else:
            line1 = LineString(coords1)
        
        if string2.is_closed:
            line2 = Polygon(coords2).exterior
        else:
            line2 = LineString(coords2)
        
        intersection = line1.intersection(line2)
        
        if intersection.is_empty:
            return []
        
        points = []
        
        if intersection.geom_type == 'Point':
            points.append(IntersectionPoint(
                x=intersection.x,
                y=intersection.y,
                z=None,
                segment_index_1=0,
                segment_index_2=0
            ))
        elif intersection.geom_type == 'MultiPoint':
            for pt in intersection.geoms:
                points.append(IntersectionPoint(
                    x=pt.x,
                    y=pt.y,
                    z=None,
                    segment_index_1=0,
                    segment_index_2=0
                ))
        
        return points
    
    def snap_to_grid(
        self,
        string_id: str,
        grid_size: float
    ) -> bool:
        """
        Snap all vertices to a regular grid.
        
        Args:
            string_id: String to snap
            grid_size: Grid cell size
            
        Returns:
            Success status
        """
        string = self.get_string(string_id)
        if not string:
            return False
        
        new_vertices = []
        for x, y, z in string.vertices:
            snapped_x = round(x / grid_size) * grid_size
            snapped_y = round(y / grid_size) * grid_size
            new_vertices.append((snapped_x, snapped_y, z))
        
        string.vertex_data = [list(v) for v in new_vertices]
        string.updated_at = datetime.datetime.utcnow()
        self.db.commit()
        
        return True
    
    # =========================================================================
    # Import/Export
    # =========================================================================
    
    def get_string_types(self) -> List[Dict[str, str]]:
        """Get list of available string types."""
        return [
            {"value": t.value, "name": t.name.replace("_", " ").title()}
            for t in StringType
        ]
    
    def fillet_string(
        self,
        string_id: str,
        radius_m: float = 15.0,
        segments: int = 4,
    ) -> Optional[CADString]:
        """Round sharp corners on a CAD string using true circular-arc tangent fillets."""
        if radius_m <= 0.0:
            raise ValueError(f"Fillet radius_m must be positive, got {radius_m}")
        string = self.get_string(string_id)
        if not string:
            return None
        verts = self._get_vertices(string)
        n = len(verts)
        if n < 3:
            return string

        segs = max(2, min(32, int(segments)))
        out: List[Tuple[float, float, float]] = []
        is_closed = bool(string.is_closed)

        for i in range(n):
            if not is_closed and (i == 0 or i == n - 1):
                out.append(verts[i])
                continue
            p_prev = verts[(i - 1) % n]
            p_curr = verts[i]
            p_next = verts[(i + 1) % n]

            v1 = (p_prev[0] - p_curr[0], p_prev[1] - p_curr[1], p_prev[2] - p_curr[2])
            v2 = (p_next[0] - p_curr[0], p_next[1] - p_curr[1], p_next[2] - p_curr[2])
            l1 = math.sqrt(v1[0] ** 2 + v1[1] ** 2)
            l2 = math.sqrt(v2[0] ** 2 + v2[1] ** 2)
            if l1 < 1e-3 or l2 < 1e-3:
                out.append(p_curr)
                continue

            u1 = (v1[0] / l1, v1[1] / l1, v1[2] / l1)
            u2 = (v2[0] / l2, v2[1] / l2, v2[2] / l2)
            dot = max(-0.999, min(0.999, u1[0] * u2[0] + u1[1] * u2[1]))
            angle = math.acos(dot)
            if angle < 0.08 or angle > math.pi - 0.05:
                out.append(p_curr)
                continue

            half = angle / 2.0
            tan_dist = radius_m / math.tan(half)
            max_trim = 0.4 * min(l1, l2)
            t_d = min(tan_dist, max_trim)
            # Effective circular arc radius guaranteeing tangency to both edges
            r_eff = t_d * math.tan(half)
            a_pt = (p_curr[0] + u1[0] * t_d, p_curr[1] + u1[1] * t_d, p_curr[2] + u1[2] * t_d)
            b_pt = (p_curr[0] + u2[0] * t_d, p_curr[1] + u2[1] * t_d, p_curr[2] + u2[2] * t_d)

            # Bisector unit vector in XY pointing from p_curr toward arc center O
            bx, by = u1[0] + u2[0], u1[1] + u2[1]
            bl = math.hypot(bx, by)
            if bl < 1e-9:
                out.append(p_curr)
                continue
            bx, by = bx / bl, by / bl
            center_dist = r_eff / math.sin(half)
            ox = p_curr[0] + bx * center_dist
            oy = p_curr[1] + by * center_dist

            ang_a = math.atan2(a_pt[1] - oy, a_pt[0] - ox)
            ang_b = math.atan2(b_pt[1] - oy, b_pt[0] - ox)
            d_ang = ang_b - ang_a
            while d_ang > math.pi:
                d_ang -= 2.0 * math.pi
            while d_ang < -math.pi:
                d_ang += 2.0 * math.pi

            for s in range(segs + 1):
                t = s / segs
                theta = ang_a + t * d_ang
                qx = ox + r_eff * math.cos(theta)
                qy = oy + r_eff * math.sin(theta)
                qz = a_pt[2] + t * (b_pt[2] - a_pt[2])
                out.append((round(qx, 3), round(qy, 3), round(qz, 3)))

        string.vertex_data = [list(v) for v in out]
        string.updated_at = datetime.datetime.utcnow()
        self.db.commit()
        self.db.refresh(string)
        return string

    def drape_string_to_surface(
        self,
        string_id: str,
        surface_id: str,
        z_offset: float = 0.0,
    ) -> Optional[CADString]:
        """Drape every vertex Z of a CAD string onto a persisted TIN Surface."""
        from .surface_service import SurfaceService

        string = self.get_string(string_id)
        if not string:
            return None
        surf_svc = SurfaceService(self.db)
        tin = surf_svc.load_surface(surface_id)
        if not tin:
            raise ValueError("Target surface not found")
        from ..domain.models_surface import Surface

        surf_row = (
            self.db.query(Surface.site_id)
            .filter(Surface.surface_id == surface_id)
            .first()
        )
        if not surf_row or str(surf_row[0]) != str(string.site_id):
            raise ValueError("Surface must belong to the same site as the CAD string")

        verts = self._get_vertices(string)
        new_verts: List[List[float]] = []
        draped_count = 0
        for vx, vy, vz in verts:
            elev = surf_svc.query_elevation(tin, vx, vy)
            if elev is not None:
                draped_count += 1
                new_z = float(elev) + float(z_offset)
            else:
                new_z = float(vz)
            new_verts.append([float(vx), float(vy), round(new_z, 3)])

        if draped_count == 0 and new_verts:
            # Fallback to nearest TIN vertex elevation if wholly outside hull
            for row in new_verts:
                vx, vy = row[0], row[1]
                nearest = min(tin.vertices, key=lambda v: (v.x - vx) ** 2 + (v.y - vy) ** 2)
                row[2] = round(float(nearest.z) + float(z_offset), 3)

        string.vertex_data = new_verts
        string.surface_id = surface_id
        string.updated_at = datetime.datetime.utcnow()
        self.db.commit()
        self.db.refresh(string)
        return string

    def compute_string_metrics(
        self,
        string_id: str,
        max_allowed_grade_pct: float = 10.0,
    ) -> Optional[Dict[str, Any]]:
        """Return full 2D/3D length, polygon area, centroid, min/max/avg gradient, and grade compliance."""
        string = self.get_string(string_id)
        if not string:
            return None
        verts = self._get_vertices(string)
        geom = StringGeometry(vertices=verts, is_closed=bool(string.is_closed))
        gross_area_m2 = geom.area or 0.0
        hole_area_m2 = 0.0
        area_m2 = gross_area_m2
        if string.is_closed and len(verts) >= 3 and getattr(string, "string_type", None) != "hole":
            holes = (
                self.db.query(CADString)
                .filter(CADString.parent_string_id == string.string_id, CADString.string_type == "hole")
                .all()
            )
            gross_area_m2, hole_area_m2, area_m2 = self._net_polygon_areas(verts, [self._get_vertices(h) for h in holes])

        segs = []
        n = len(verts)
        pairs = list(range(n - 1))
        if string.is_closed and n >= 3:
            pairs.append(n - 1)
        for i in pairs:
            p1 = verts[i]
            p2 = verts[(i + 1) % n]
            dx, dy, dz = p2[0] - p1[0], p2[1] - p1[1], p2[2] - p1[2]
            hd = math.sqrt(dx * dx + dy * dy)
            d3 = math.sqrt(hd * hd + dz * dz)
            grade = (dz / hd * 100.0) if hd > 0.05 else 0.0
            az = (math.degrees(math.atan2(dx, dy)) + 360.0) % 360.0 if hd > 0.05 else 0.0
            segs.append({
                "segment_index": i,
                "length_2d_m": round(hd, 2),
                "length_3d_m": round(d3, 2),
                "delta_z_m": round(dz, 2),
                "azimuth_deg": round(az, 1),
                "grade_pct": round(grade, 2),
                "exceeds_max_grade": abs(grade) > float(max_allowed_grade_pct),
            })

        grades = [s["grade_pct"] for s in segs]
        flagged = [s for s in segs if s["exceeds_max_grade"]]
        cx = sum(v[0] for v in verts) / max(1, len(verts))
        cy = sum(v[1] for v in verts) / max(1, len(verts))
        cz = sum(v[2] for v in verts) / max(1, len(verts))

        return {
            "string_id": string.string_id,
            "name": string.name,
            "layer": string.layer,
            "string_type": string.string_type,
            "is_closed": bool(string.is_closed),
            "vertex_count": len(verts),
            "length_2d_m": round(geom.length_2d, 2),
            "length_3d_m": round(geom.length_3d, 2),
            "area_m2": round(area_m2, 2),
            "area_ha": round(area_m2 / 10000.0, 4),
            "gross_area_m2": round(gross_area_m2, 2),
            "hole_area_m2": round(hole_area_m2, 2),
            "centroid": [round(cx, 2), round(cy, 2), round(cz, 2)],
            "min_z_m": round(min((v[2] for v in verts), default=0.0), 2),
            "max_z_m": round(max((v[2] for v in verts), default=0.0), 2),
            "min_grade_pct": min(grades, default=0.0),
            "max_grade_pct": max(grades, default=0.0),
            "avg_abs_grade_pct": round(sum(abs(g) for g in grades) / max(1, len(grades)), 2),
            "max_allowed_grade_pct": float(max_allowed_grade_pct),
            "grade_compliant": len(flagged) == 0,
            "flagged_segments": len(flagged),
            "segments": segs,
        }

    def boolean_strings(
        self,
        site_id: str,
        string_id_1: str,
        string_id_2: str,
        operation: str = "union",
        output_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Compute 2D Polygon Boolean operation (union, intersection, difference) preserving mean Z."""
        if not SHAPELY_AVAILABLE:
            raise ImportError("Shapely required for boolean polygon operations")

        s1 = self.get_string(string_id_1)
        s2 = self.get_string(string_id_2)
        if not s1 or not s2:
            raise ValueError("One or both CAD strings not found")
        if str(s1.site_id) != str(site_id) or str(s2.site_id) != str(site_id):
            raise ValueError("Both CAD strings must belong to the target site")
        v1 = self._get_vertices(s1)
        v2 = self._get_vertices(s2)
        if len(v1) < 3 or len(v2) < 3:
            raise ValueError("Both CAD strings must contain at least 3 vertices")

        def _poly_with_holes(cad_str: CADString, ext_verts: List[Any]) -> Polygon:
            hole_rows = (
                self.db.query(CADString)
                .filter(
                    CADString.parent_string_id == cad_str.string_id,
                    CADString.string_type == "hole",
                )
                .all()
            )
            hole_rings = []
            for h_row in hole_rows:
                hv = self._get_vertices(h_row)
                if len(hv) >= 3:
                    hole_rings.append([(float(pt[0]), float(pt[1])) for pt in hv])
            poly = Polygon([(float(v[0]), float(v[1])) for v in ext_verts], holes=hole_rings)
            if not poly.is_valid:
                poly = poly.buffer(0)
            return poly

        # GEO-R4: Subtract linked interior hole rings from parent polygons BEFORE boolean ops!
        p1 = _poly_with_holes(s1, v1)
        p2 = _poly_with_holes(s2, v2)

        op = (operation or "").lower().strip()
        if op in {"intersection", "intersect"}:
            res_geom = p1.intersection(p2)
            op_tag = "intersection"
        elif op in {"difference", "subtract"}:
            res_geom = p1.difference(p2)
            op_tag = "difference"
        elif op == "union":
            res_geom = p1.union(p2)
            op_tag = "union"
        else:
            raise ValueError(
                f"Unsupported boolean operation '{operation}'. Must be union, intersection, or difference."
            )

        if res_geom.is_empty:
            raise ValueError(f"Boolean {op_tag} produced an empty polygon (polygons may be disjoint or fully contained)")

        if hasattr(res_geom, "geoms"):
            polys = [g for g in res_geom.geoms if g.geom_type == "Polygon" and g.area > 1e-3]
        elif res_geom.geom_type == "Polygon" and res_geom.area > 1e-3:
            polys = [res_geom]
        else:
            polys = []
        if not polys:
            raise ValueError(f"Boolean {op_tag} produced no polygon area")

        # Sort largest first; preserve full total area, component count & interior holes
        polys.sort(key=lambda g: g.area, reverse=True)
        res_poly = polys[0]
        src_verts = v1 + v2

        def _interp_z(px: float, py: float) -> float:
            w_sum = 0.0
            z_sum = 0.0
            for vx, vy, vz in src_verts:
                d = math.hypot(px - float(vx), py - float(vy))
                if d < 1e-6:
                    return float(vz)
                w = 1.0 / (d * d)
                w_sum += w
                z_sum += w * float(vz)
            return z_sum / w_sum if w_sum > 0 else 0.0

        ext = list(res_poly.exterior.coords)[:-1]
        verts_3d = [(round(float(x), 3), round(float(y), 3), round(_interp_z(float(x), float(y)), 3)) for x, y in ext]
        holes_out = [
            [(round(float(x), 3), round(float(y), 3), round(_interp_z(float(x), float(y)), 3)) for x, y in list(ring.coords)[:-1]]
            for pg in polys
            for ring in pg.interiors
        ]
        mean_z = sum(v[2] for v in verts_3d) / max(1, len(verts_3d))
        total_area_ha = round(sum(float(pg.area) for pg in polys) / 10000.0, 3)

        name = output_name or f"{s1.name}_{op_tag}_{s2.name}"
        base_layer = s1.layer or "BOOLEAN_OPS"
        base_color = s1.color or "#38bdf8"

        # Persist ALL disjoint polygon components AND ALL interior hole rings (Re-Audit #39)
        created_strings = []
        hole_strings = []
        for idx, pg in enumerate(polys):
            p_ext = list(pg.exterior.coords)[:-1]
            p_verts = [
                (round(float(x), 3), round(float(y), 3), round(_interp_z(float(x), float(y)), 3))
                for x, y in p_ext
            ]
            p_mean_z = sum(v[2] for v in p_verts) / max(1, len(p_verts))
            comp_name = name if idx == 0 else f"{name}_part{idx + 1}"
            comp_str = self.create_string(
                site_id=site_id,
                name=comp_name,
                vertices=p_verts,
                string_type=s1.string_type,
                is_closed=True,
                layer=base_layer,
                color=base_color,
                elevation=round(p_mean_z, 2),
                parent_string_id=(created_strings[0].string_id if idx > 0 else None),
            )
            created_strings.append(comp_str)
            for h_idx, ring in enumerate(pg.interiors):
                h_verts = [
                    (round(float(x), 3), round(float(y), 3), round(_interp_z(float(x), float(y)), 3))
                    for x, y in list(ring.coords)[:-1]
                ]
                h_mean_z = sum(v[2] for v in h_verts) / max(1, len(h_verts))
                hole_strings.append(
                    self.create_string(
                        site_id=site_id,
                        name=f"{comp_name}_hole{h_idx + 1}",
                        vertices=h_verts,
                        string_type="hole",
                        is_closed=True,
                        layer=f"{base_layer}_HOLES",
                        color="#94a3b8",
                        elevation=round(h_mean_z, 2),
                        parent_string_id=comp_str.string_id,
                    )
                )

        return {
            "operation": op_tag,
            "area_ha": total_area_ha,
            "primary_component_area_ha": round(float(res_poly.area) / 10000.0, 3),
            "primary_area_m2": round(float(res_poly.area), 3),
            "persisted_area_ha": total_area_ha,
            "total_area_ha": total_area_ha,
            "total_area_m2": round(sum(float(pg.area) for pg in polys), 3),
            "component_count": len(polys),
            "hole_count": len(holes_out),
            "holes": holes_out,
            "string": created_strings[0],
            "strings": created_strings,
            "hole_strings": hole_strings,
        }

    def export_to_dxf_entities(
        self,
        string_id: str
    ) -> Dict[str, Any]:
        """
        Export string as DXF entity data.
        
        Returns dict ready for DXF writing.
        """
        string = self.get_string(string_id)
        if not string:
            return {}

        vertices = self._get_vertices(string)
        line_weight = getattr(string, "line_weight", 1.0)
        try:
            line_weight_int = int(float(line_weight) * 100)
        except (TypeError, ValueError):
            line_weight_int = 100
        
        return {
            "type": "LWPOLYLINE" if not string.is_closed else "CLOSED_LWPOLYLINE",
            "layer": string.layer,
            "vertices": vertices,
            "is_closed": string.is_closed,
            "color": string.color,
            "lineweight": line_weight_int
        }


# =============================================================================
# Factory Function
# =============================================================================

def get_cad_string_service(db: Session) -> CADStringService:
    """Get CAD string service instance."""
    return CADStringService(db)
