"""
Raster Service - Phase 5

Service for handling raster/DEM data including GeoTIFF, ECW, and other formats.

Features:
- Read GeoTIFF, ECW (read-only), JPEG2000
- Extract metadata (extent, resolution, CRS)
- Point sampling / elevation queries
- Generate TIN from DEM
- Tile generation for web display
- Hillshade generation
"""

from dataclasses import dataclass
from pathlib import Path
from typing import List, Dict, Optional, Any, Tuple
from enum import Enum
import hashlib
import math
import shutil
import subprocess
import uuid
import datetime
import logging
import os
import io

try:
    import PIL
    from PIL import Image as PILImage
    PILImage.MAX_IMAGE_PIXELS = 50_000_000
    # Some tests patch 'PIL.Image' directly; ensure attribute exists on PIL module.
    if not hasattr(PIL, "Image"):
        PIL.Image = PILImage
except Exception:
    PIL = None
    PILImage = None

_ALLOWED_PIL_MODES = {"L", "LA", "RGB", "RGBA", "P", "1"}
_ALLOWED_RASTER_UPLOAD_EXTS = {".tif", ".tiff", ".png", ".jpg", ".jpeg", ".asc", ".jp2", ".ecw"}
_MAX_IMAGE_DIM = 16384
_MAX_IMAGE_PIXELS = 50_000_000
_MAX_RASTER_BANDS = 16


def validate_untrusted_image_bytes(raw_bytes: bytes, ext: str) -> None:
    """Validate uploaded raster/image extension, magic bytes, dimensions, and mode (SEC-07)."""
    if not raw_bytes:
        raise ValueError("INVALID_RASTER_IMAGE: Uploaded raster file is empty.")
    norm_ext = (ext or "").strip().lower()
    if norm_ext not in _ALLOWED_RASTER_UPLOAD_EXTS:
        raise ValueError(f"INVALID_RASTER_IMAGE: Unsupported raster extension '{norm_ext}'.")
    if norm_ext == ".png":
        if not raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("INVALID_RASTER_IMAGE: File content does not match PNG signature.")
    elif norm_ext in {".jpg", ".jpeg"}:
        if not raw_bytes.startswith(b"\xff\xd8\xff"):
            raise ValueError("INVALID_RASTER_IMAGE: File content does not match JPEG signature.")
    elif norm_ext in {".tif", ".tiff"}:
        if raw_bytes[:4] not in {b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+"}:
            raise ValueError("INVALID_RASTER_IMAGE: File content does not match TIFF signature.")
    elif norm_ext == ".jp2":
        if not (raw_bytes.startswith(b"\x00\x00\x00\x0cjP  ") or raw_bytes.startswith(b"\xff\x4f\xff\x51")):
            raise ValueError("INVALID_RASTER_IMAGE: File content does not match JPEG2000 signature.")
    elif norm_ext == ".asc":
        head = raw_bytes[:256].decode("ascii", errors="ignore").lower()
        if "ncols" not in head:
            raise ValueError("INVALID_RASTER_IMAGE: ASCII grid header missing 'ncols'.")

    if norm_ext in {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".jp2"} and PILImage is not None:
        try:
            with PILImage.open(io.BytesIO(raw_bytes)) as img:
                w, h = img.size
                if w <= 0 or h <= 0 or w > _MAX_IMAGE_DIM or h > _MAX_IMAGE_DIM or (w * h) > _MAX_IMAGE_PIXELS:
                    raise ValueError(
                        f"INVALID_RASTER_IMAGE: Image dimensions {w}x{h} exceed safety limits ({_MAX_IMAGE_DIM}px / {_MAX_IMAGE_PIXELS:,}px)."
                    )
                if norm_ext in {".png", ".jpg", ".jpeg"} and img.mode not in _ALLOWED_PIL_MODES:
                    raise ValueError(
                        f"INVALID_RASTER_IMAGE: Unsupported image mode '{img.mode}'."
                    )
                if norm_ext in {".png", ".jpg", ".jpeg"}:
                    img.verify()
        except ValueError:
            raise
        except Exception:
            # GeoTIFF/multi-band scientific rasters may not open in Pillow — rasterio staging check validates them strictly.
            if norm_ext in {".png", ".jpg", ".jpeg"}:
                raise ValueError("INVALID_RASTER_IMAGE: Corrupted or unparseable image file.")

try:
    import numpy as np
    NUMPY_AVAILABLE = True
except ImportError:
    NUMPY_AVAILABLE = False
    np = None

try:
    import rasterio
    from rasterio.windows import Window
    from rasterio.enums import Resampling
    from rasterio.warp import calculate_default_transform, reproject
    RASTERIO_AVAILABLE = True
except ImportError:
    RASTERIO_AVAILABLE = False
    rasterio = None

from sqlalchemy.orm import Session


# =============================================================================
# Data Classes
# =============================================================================

class RasterFormat(str, Enum):
    """Supported raster formats."""
    GEOTIFF = "geotiff"
    ECW = "ecw"
    JPEG2000 = "jpeg2000"
    MrSID = "mrsid"
    ASCII_GRID = "asc"
    PNG = "png"
    UNKNOWN = "unknown"


@dataclass
class RasterMetadata:
    """Metadata for a raster file."""
    file_path: str
    format: str
    width: int
    height: int
    band_count: int
    dtype: str
    crs_epsg: Optional[int]
    crs_wkt: Optional[str]
    transform: Tuple[float, ...]  # Affine transform
    bounds: Tuple[float, float, float, float]  # (min_x, min_y, max_x, max_y)
    resolution: Tuple[float, float]  # (x_res, y_res)
    nodata: Optional[float]
    driver: str


@dataclass
class RasterTile:
    """A tile from a raster for web display."""
    tile_x: int
    tile_y: int
    zoom: int
    data: bytes
    format: str  # 'png' or 'jpeg'
    width: int
    height: int


@dataclass
class ElevationSample:
    """Elevation sample at a point."""
    x: float
    y: float
    elevation: Optional[float]
    band: int = 1


@dataclass
class HillshadeParams:
    """Parameters for hillshade generation."""
    azimuth: float = 315.0  # Light source direction (degrees from north)
    altitude: float = 45.0  # Light source elevation (degrees)
    z_factor: float = 1.0   # Vertical exaggeration


# =============================================================================
# Raster Service
# =============================================================================

class RasterService:
    """
    Service for handling raster/DEM data.
    
    Provides:
    - Raster file reading and metadata extraction
    - Point elevation sampling
    - TIN generation from DEM
    - Tile generation for web display
    - Hillshade generation
    """
    
    def __init__(self, db: Optional[Session] = None):
        """Initialize raster service."""
        self.db = db
        self.logger = logging.getLogger(__name__)
        self._check_dependencies()
        
        # Cached raster datasets
        self._cache: Dict[str, Any] = {}
    
    ECW_SETUP_INSTRUCTIONS = (
        "ECW support requires GDAL compiled with the Hexagon ECW/JP2 SDK.\n"
        "Setup options:\n"
        "  Windows:  conda install -c conda-forge gdal (includes ECW driver)\n"
        "  Linux:    conda install -c conda-forge gdal  OR build GDAL with ECW SDK\n"
        "  macOS:    conda install -c conda-forge gdal\n"
        "Alternative: Convert ECW to GeoTIFF using the /raster/convert/ecw-to-geotiff endpoint."
    )

    def _check_dependencies(self):
        """Check required dependencies."""
        if not RASTERIO_AVAILABLE:
            self.logger.warning(
                "rasterio not available. Install with: pip install rasterio"
            )
        if not NUMPY_AVAILABLE:
            raise ImportError("numpy is required for raster operations")

    def check_ecw_driver(self) -> bool:
        """Check if the ECW GDAL driver is available for reading ECW files."""
        if not RASTERIO_AVAILABLE:
            return False
        try:
            from osgeo import gdal
            driver = gdal.GetDriverByName('ECW')
            return driver is not None
        except ImportError:
            # Fallback: try rasterio driver list
            try:
                return 'ECW' in rasterio.drivers.raster_driver_extensions()
            except Exception:
                return False
    
    # =========================================================================
    # File Operations
    # =========================================================================
    
    def get_metadata(self, file_path: str) -> RasterMetadata:
        """
        Get metadata from a raster file.
        
        Args:
            file_path: Path to raster file
            
        Returns:
            RasterMetadata object
        """
        if not RASTERIO_AVAILABLE:
            raise ImportError("rasterio required for raster operations")
        
        with rasterio.open(file_path) as src:
            # Determine format
            driver = src.driver
            raster_format = self._driver_to_format(driver)
            
            # Get CRS info
            crs_epsg = None
            crs_wkt = None
            if src.crs:
                try:
                    crs_epsg = src.crs.to_epsg()
                except:
                    pass
                crs_wkt = src.crs.to_wkt()
            
            return RasterMetadata(
                file_path=file_path,
                format=raster_format.value,
                width=src.width,
                height=src.height,
                band_count=src.count,
                dtype=str(src.dtypes[0]),
                crs_epsg=crs_epsg,
                crs_wkt=crs_wkt,
                transform=tuple(src.transform),
                bounds=src.bounds,
                resolution=(src.res[0], src.res[1]),
                nodata=src.nodata,
                driver=driver
            )
    
    def _driver_to_format(self, driver: str) -> RasterFormat:
        """Convert rasterio driver to format enum."""
        driver_map = {
            "GTiff": RasterFormat.GEOTIFF,
            "ECW": RasterFormat.ECW,
            "JP2OpenJPEG": RasterFormat.JPEG2000,
            "MrSID": RasterFormat.MrSID,
            "AAIGrid": RasterFormat.ASCII_GRID,
            "PNG": RasterFormat.PNG
        }
        return driver_map.get(driver, RasterFormat.UNKNOWN)
    
    def is_readable(self, file_path: str) -> Tuple[bool, Optional[str]]:
        """
        Check if a raster file is readable.
        
        For ECW files, provides specific guidance if the ECW driver is missing.
        
        Args:
            file_path: Path to raster file
            
        Returns:
            (success, error_message)
        """
        if not RASTERIO_AVAILABLE:
            return False, "rasterio not installed"
        
        # ECW-specific check
        if file_path.lower().endswith('.ecw') and not self.check_ecw_driver():
            return False, (
                f"ECW driver not available. {self.ECW_SETUP_INSTRUCTIONS}"
            )
        
        try:
            with rasterio.open(file_path) as src:
                _ = src.read(1, window=Window(0, 0, 1, 1))
            return True, None
        except Exception as e:
            error_msg = str(e)
            if file_path.lower().endswith('.ecw'):
                error_msg += f"\n\n{self.ECW_SETUP_INSTRUCTIONS}"
            return False, error_msg
    
    # =========================================================================
    # Elevation Sampling
    # =========================================================================
    
    def sample_elevation(
        self,
        file_path: str,
        x: float,
        y: float,
        band: int = 1
    ) -> Optional[float]:
        """
        Sample elevation at a specific XY coordinate.
        
        Args:
            file_path: Path to DEM file
            x, y: Coordinates in raster CRS
            band: Band to sample (1-indexed)
            
        Returns:
            Elevation value or None if outside raster
        """
        if not RASTERIO_AVAILABLE:
            raise ImportError("rasterio required")
        
        with rasterio.open(file_path) as src:
            # Convert coordinates to pixel indices
            row, col = src.index(x, y)
            
            # Check bounds
            if row < 0 or row >= src.height or col < 0 or col >= src.width:
                return None
            
            # Read single pixel
            window = Window(col, row, 1, 1)
            data = src.read(band, window=window)
            value = float(data[0, 0])
            
            # Check nodata
            if src.nodata is not None and value == src.nodata:
                return None
            
            return value
    
    def sample_elevations(
        self,
        file_path: str,
        points: List[Tuple[float, float]],
        band: int = 1
    ) -> List[ElevationSample]:
        """
        Sample elevations at multiple points.
        
        Args:
            file_path: Path to DEM file
            points: List of (x, y) coordinates
            band: Band to sample
            
        Returns:
            List of ElevationSample objects
        """
        results = []
        
        with rasterio.open(file_path) as src:
            for x, y in points:
                try:
                    row, col = src.index(x, y)
                    
                    if 0 <= row < src.height and 0 <= col < src.width:
                        window = Window(col, row, 1, 1)
                        data = src.read(band, window=window)
                        value = float(data[0, 0])
                        
                        if src.nodata is not None and value == src.nodata:
                            value = None
                    else:
                        value = None
                except:
                    value = None
                
                results.append(ElevationSample(x=x, y=y, elevation=value, band=band))
        
        return results
    
    def sample_along_line(
        self,
        file_path: str,
        start: Tuple[float, float],
        end: Tuple[float, float],
        interval: float,
        band: int = 1
    ) -> List[ElevationSample]:
        """
        Sample elevations along a line at regular intervals.
        
        Args:
            file_path: Path to DEM file
            start: Start point (x, y)
            end: End point (x, y)
            interval: Sampling interval
            band: Band to sample
            
        Returns:
            List of ElevationSample objects
        """
        dx = end[0] - start[0]
        dy = end[1] - start[1]
        distance = math.sqrt(dx*dx + dy*dy)
        
        if distance < interval:
            return self.sample_elevations(file_path, [start, end], band)
        
        # Generate points along line
        n_samples = int(distance / interval) + 1
        points = []
        for i in range(n_samples):
            t = i / (n_samples - 1) if n_samples > 1 else 0
            x = start[0] + t * dx
            y = start[1] + t * dy
            points.append((x, y))
        
        return self.sample_elevations(file_path, points, band)
    
    # =========================================================================
    # TIN Generation
    # =========================================================================
    
    def generate_tin_from_dem(
        self,
        file_path: str,
        sample_spacing: float,
        band: int = 1,
        boundary: Optional[List[Tuple[float, float]]] = None
    ) -> Dict[str, Any]:
        """
        Generate TIN surface from DEM raster.
        
        Args:
            file_path: Path to DEM file
            sample_spacing: Grid sampling spacing
            band: Band to use
            boundary: Optional boundary polygon
            
        Returns:
            Dict with 'vertices' and 'triangles' for TIN
        """
        if not RASTERIO_AVAILABLE or not NUMPY_AVAILABLE:
            raise ImportError("rasterio and numpy required")
        
        from scipy.spatial import Delaunay
        
        metadata = self.get_metadata(file_path)
        
        # Calculate evenly-spaced sample grid at cell centers strictly inside raster extent (GEO-8-07)
        b_left, b_bottom, b_right, b_top = metadata.bounds
        min_x, max_x = min(float(b_left), float(b_right)), max(float(b_left), float(b_right))
        min_y, max_y = min(float(b_bottom), float(b_top)), max(float(b_bottom), float(b_top))
        if sample_spacing <= 0:
            raise ValueError(f"sample_spacing must be positive, got {sample_spacing}")
        span_x = max_x - min_x
        span_y = max_y - min_y
        if span_x <= 0.0 or span_y <= 0.0:
            raise ValueError("Raster extent is empty or degenerate")

        nx = max(1, int(math.ceil(span_x / sample_spacing)))
        ny = max(1, int(math.ceil(span_y / sample_spacing)))
        dx_step = span_x / nx
        dy_step = span_y / ny
        
        # Sample DEM at evenly spaced cell centers (no edge sliver rows/cols)
        points = []
        with rasterio.open(file_path) as src:
            for i in range(nx):
                x = min_x + (i + 0.5) * dx_step
                for j in range(ny):
                    y = min_y + (j + 0.5) * dy_step
                    
                    # Check boundary if provided
                    if boundary and not self._point_in_polygon(x, y, boundary):
                        continue
                    
                    try:
                        row, col = src.index(x, y)
                        if 0 <= row < src.height and 0 <= col < src.width:
                            window = Window(col, row, 1, 1)
                            data = src.read(band, window=window)
                            z = float(data[0, 0])
                            
                            if (src.nodata is None or z != src.nodata) and math.isfinite(z):
                                points.append((x, y, z))
                    except Exception:
                        continue
        
        if len(points) < 3:
            raise ValueError("Not enough valid points for triangulation")
        
        # Triangulate
        pts_2d = np.array([(p[0], p[1]) for p in points])
        tri = Delaunay(pts_2d)
        
        return {
            "vertices": points,
            "triangles": [tuple(int(v) for v in s) for s in tri.simplices],
            "vertex_count": len(points),
            "triangle_count": len(tri.simplices),
            "bounds": metadata.bounds,
            "sample_spacing": sample_spacing
        }
    
    # =========================================================================
    # Tile Generation
    # =========================================================================
    
    def generate_overview_image(
        self,
        file_path: str,
        max_size: int = 512,
        band: int = 1
    ) -> bytes:
        """
        Generate a downsampled overview image of the raster.
        
        Args:
            file_path: Path to raster file
            max_size: Maximum dimension of output
            band: Band to use for single-band rasters
            
        Returns:
            PNG image bytes
        """
        if not RASTERIO_AVAILABLE or not NUMPY_AVAILABLE:
            raise ImportError("rasterio and numpy required")
        
        from PIL import Image
        
        with rasterio.open(file_path) as src:
            # Calculate output size maintaining aspect ratio
            if src.width > src.height:
                out_width = max_size
                out_height = int(max_size * src.height / src.width)
            else:
                out_height = max_size
                out_width = int(max_size * src.width / src.height)
            
            # Read resampled data
            if src.count >= 3:
                # RGB image
                data = src.read(
                    [1, 2, 3],
                    out_shape=(3, out_height, out_width),
                    resampling=Resampling.bilinear
                )
                # Transpose to (height, width, channels)
                img_array = np.transpose(data, (1, 2, 0))
            else:
                # Single band - create grayscale
                data = src.read(
                    band,
                    out_shape=(out_height, out_width),
                    resampling=Resampling.bilinear
                )
                
                # Normalize to 0-255
                valid = data[data != src.nodata] if src.nodata else data
                if len(valid) > 0:
                    vmin, vmax = np.percentile(valid, [2, 98])
                    data = np.clip((data - vmin) / (vmax - vmin) * 255, 0, 255)
                    data = data.astype(np.uint8)
                else:
                    data = np.zeros((out_height, out_width), dtype=np.uint8)
                
                img_array = data
            
            # Convert to PIL Image and save as PNG
            if len(img_array.shape) == 3:
                img = Image.fromarray(img_array.astype(np.uint8), mode='RGB')
            else:
                img = Image.fromarray(img_array, mode='L')
            
            buffer = io.BytesIO()
            img.save(buffer, format='PNG')
            return buffer.getvalue()
    
    def generate_tile(
        self,
        file_path: str,
        tile_x: int,
        tile_y: int,
        zoom: int,
        tile_size: int = 256
    ) -> RasterTile:
        """
        Generate a map tile at specified TMS coordinates.
        
        Args:
            file_path: Path to raster file
            tile_x, tile_y: Tile coordinates
            zoom: Zoom level
            tile_size: Tile size in pixels
            
        Returns:
            RasterTile object
        """
        if not RASTERIO_AVAILABLE or not NUMPY_AVAILABLE:
            raise ImportError("rasterio and numpy required")
        
        from PIL import Image
        
        # Calculate tile bounds in CRS coordinates
        # This is a simplified implementation - would need proper projection handling
        metadata = self.get_metadata(file_path)
        min_x, min_y, max_x, max_y = metadata.bounds
        
        width = max_x - min_x
        height = max_y - min_y
        
        n_tiles = 2 ** zoom
        tile_width = width / n_tiles
        tile_height = height / n_tiles
        
        tile_min_x = min_x + tile_x * tile_width
        tile_max_x = tile_min_x + tile_width
        tile_max_y = max_y - tile_y * tile_height  # Y is inverted
        tile_min_y = tile_max_y - tile_height
        
        with rasterio.open(file_path) as src:
            # Calculate window in pixel coordinates
            col_start = int((tile_min_x - min_x) / metadata.resolution[0])
            row_start = int((max_y - tile_max_y) / metadata.resolution[1])
            col_end = int((tile_max_x - min_x) / metadata.resolution[0])
            row_end = int((max_y - tile_min_y) / metadata.resolution[1])
            
            # Clamp to valid range
            col_start = max(0, min(col_start, src.width - 1))
            col_end = max(col_start + 1, min(col_end, src.width))
            row_start = max(0, min(row_start, src.height - 1))
            row_end = max(row_start + 1, min(row_end, src.height))
            
            window = Window(col_start, row_start, col_end - col_start, row_end - row_start)
            
            # Read and resample
            if src.count >= 3:
                data = src.read(
                    [1, 2, 3],
                    window=window,
                    out_shape=(3, tile_size, tile_size),
                    resampling=Resampling.bilinear
                )
                img_array = np.transpose(data, (1, 2, 0))
                img = Image.fromarray(img_array.astype(np.uint8), mode='RGB')
            else:
                data = src.read(
                    1,
                    window=window,
                    out_shape=(tile_size, tile_size),
                    resampling=Resampling.bilinear
                )
                
                # Normalize
                valid = data[data != src.nodata] if src.nodata else data.flatten()
                if len(valid) > 0:
                    vmin, vmax = np.percentile(valid, [2, 98])
                    data = np.clip((data - vmin) / (vmax - vmin) * 255, 0, 255)
                
                img = Image.fromarray(data.astype(np.uint8), mode='L')
            
            buffer = io.BytesIO()
            img.save(buffer, format='PNG')
            
            return RasterTile(
                tile_x=tile_x,
                tile_y=tile_y,
                zoom=zoom,
                data=buffer.getvalue(),
                format='png',
                width=tile_size,
                height=tile_size
            )
    
    # =========================================================================
    # Hillshade
    # =========================================================================
    
    def generate_hillshade(
        self,
        file_path: str,
        params: Optional[HillshadeParams] = None,
        output_path: Optional[str] = None
    ) -> np.ndarray:
        """
        Generate hillshade from DEM.
        
        Args:
            file_path: Path to DEM file
            params: Hillshade parameters
            output_path: Optional output file path
            
        Returns:
            Hillshade array (0-255)
        """
        if not RASTERIO_AVAILABLE or not NUMPY_AVAILABLE:
            raise ImportError("rasterio and numpy required")
        
        params = params or HillshadeParams()
        
        with rasterio.open(file_path) as src:
            elevation = src.read(1).astype(float)
            res = src.res[0]  # Assume square pixels
            
            # Handle nodata
            if src.nodata is not None:
                elevation[elevation == src.nodata] = np.nan
        
        # Calculate gradients
        dy, dx = np.gradient(elevation * params.z_factor, res)
        
        # Convert angles to radians
        azimuth_rad = np.radians(params.azimuth)
        altitude_rad = np.radians(params.altitude)
        
        # Calculate slope and aspect
        slope = np.arctan(np.sqrt(dx**2 + dy**2))
        aspect = np.arctan2(-dx, dy)
        
        # Calculate hillshade
        hillshade = (
            np.sin(altitude_rad) * np.cos(slope) +
            np.cos(altitude_rad) * np.sin(slope) * 
            np.cos(azimuth_rad - aspect)
        )
        
        # Scale to 0-255
        hillshade = np.clip(hillshade * 255, 0, 255).astype(np.uint8)
        
        # Handle nodata
        hillshade[np.isnan(elevation)] = 0
        
        if output_path:
            # Save as GeoTIFF
            with rasterio.open(file_path) as src:
                profile = src.profile.copy()
                profile.update(dtype=rasterio.uint8, count=1)
                
                with rasterio.open(output_path, 'w', **profile) as dst:
                    dst.write(hillshade, 1)
        
        return hillshade
    
    # =========================================================================
    # Helper Methods
    # =========================================================================
    
    def _point_in_polygon(
        self,
        x: float,
        y: float,
        polygon: List[Tuple[float, float]]
    ) -> bool:
        """Ray casting algorithm for point in polygon test."""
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
    
    def get_supported_formats(self) -> List[Dict[str, Any]]:
        """Get list of supported raster formats with driver availability."""
        ecw_available = self.check_ecw_driver()
        formats = [
            {"format": "geotiff", "extensions": [".tif", ".tiff"], "writable": True, "available": RASTERIO_AVAILABLE},
            {"format": "ecw", "extensions": [".ecw"], "writable": False, "available": ecw_available,
             "note": None if ecw_available else "ECW driver not installed. " + self.ECW_SETUP_INSTRUCTIONS},
            {"format": "jpeg2000", "extensions": [".jp2", ".j2k"], "writable": True, "available": RASTERIO_AVAILABLE},
            {"format": "mrsid", "extensions": [".sid"], "writable": False, "available": False},
            {"format": "ascii_grid", "extensions": [".asc"], "writable": True, "available": RASTERIO_AVAILABLE},
            {"format": "png", "extensions": [".png"], "writable": True, "available": RASTERIO_AVAILABLE}
        ]
        return formats

    def convert_ecw_to_geotiff(
        self,
        ecw_path: str,
        output_path: Optional[str] = None,
    ) -> str:
        """
        Convert an ECW file to GeoTIFF format.
        
        Requires GDAL ECW driver to be available.
        
        Args:
            ecw_path: Path to input ECW file
            output_path: Path for output GeoTIFF (auto-generated if None)
            
        Returns:
            Path to the output GeoTIFF file
        """
        if not RASTERIO_AVAILABLE:
            raise ImportError("rasterio required for conversion")
        
        if not os.path.exists(ecw_path):
            raise FileNotFoundError(f"ECW file not found: {ecw_path}")
        
        if not ecw_path.lower().endswith('.ecw'):
            raise ValueError("Input file must have .ecw extension")
        
        if not self.check_ecw_driver():
            raise RuntimeError(
                f"Cannot read ECW files. {self.ECW_SETUP_INSTRUCTIONS}"
            )
        
        # Auto-generate output path
        if output_path is None:
            base = os.path.splitext(ecw_path)[0]
            output_path = f"{base}.tif"
        
        self.logger.info(f"Converting ECW to GeoTIFF: {ecw_path} → {output_path}")
        
        with rasterio.open(ecw_path) as src:
            profile = src.profile.copy()
            profile.update(
                driver='GTiff',
                compress='deflate',
                tiled=True,
                blockxsize=256,
                blockysize=256,
            )
            
            with rasterio.open(output_path, 'w', **profile) as dst:
                for band_idx in range(1, src.count + 1):
                    # Read in blocks to handle large files
                    for _, window in src.block_windows(band_idx):
                        data = src.read(band_idx, window=window)
                        dst.write(data, band_idx, window=window)
        
        self.logger.info(f"Conversion complete: {output_path}")
        return output_path

    def _gdal_env(self, exe: Path) -> Dict[str, str]:
        """Build subprocess environment with GDAL_DRIVER_PATH, GDAL_DATA, and PATH."""
        env = os.environ.copy()
        bin_dir = exe.parent
        env["PATH"] = f"{bin_dir}{os.pathsep}{env.get('PATH', '')}"
        plugins_dir = bin_dir / "gdalplugins"
        if plugins_dir.is_dir():
            env["GDAL_DRIVER_PATH"] = str(plugins_dir)
        data_dir = bin_dir / "gdal-data"
        if data_dir.is_dir():
            env["GDAL_DATA"] = str(data_dir)
        proj_dir = bin_dir / "projlib"
        if proj_dir.is_dir():
            env["PROJ_LIB"] = str(proj_dir)
            env["PROJ_DATA"] = str(proj_dir)
        return env

    def find_gdal_ecw_bridge(self) -> Optional[str]:
        """Locate an external `gdal_translate` binary whose build includes the ECW driver."""
        candidates: List[Path] = []
        env_dir = os.environ.get("GDAL_BIN_DIR")
        if env_dir:
            candidates.append(Path(env_dir) / "gdal_translate.exe")
            candidates.append(Path(env_dir) / "gdal_translate")

        for fixed in (
            Path(r"C:\Program Files\GDAL\gdal_translate.exe"),
            Path(r"C:\Program Files (x86)\GDAL\gdal_translate.exe"),
            Path(r"C:\OSGeo4W\bin\gdal_translate.exe"),
            Path(r"C:\OSGeo4W64\bin\gdal_translate.exe"),
        ):
            candidates.append(fixed)

        which_bin = shutil.which("gdal_translate")
        if which_bin:
            candidates.append(Path(which_bin))

        qgis_root = Path(r"C:\Program Files")
        if qgis_root.exists():
            for qdir in qgis_root.glob("QGIS*"):
                candidates.append(qdir / "bin" / "gdal_translate.exe")

        seen = set()
        for exe in candidates:
            key = str(exe).lower()
            if key in seen or not exe.is_file():
                continue
            seen.add(key)
            gdalinfo = exe.parent / ("gdalinfo.exe" if exe.suffix.lower() == ".exe" else "gdalinfo")
            if not gdalinfo.is_file():
                continue
            try:
                proc = subprocess.run(
                    [str(gdalinfo), "--format", "ECW"],
                    capture_output=True,
                    text=True,
                    env=self._gdal_env(exe),
                    timeout=5,
                )
                if proc.returncode == 0 and "ECW" in (proc.stdout or ""):
                    return str(exe)
            except Exception:
                continue
        return None

    def detect_raster_capabilities(self) -> Dict[str, Any]:
        """Report native rasterio/GDAL formats and ECW read capability (native or bridge)."""
        native_ecw = self.check_ecw_driver()
        bridge_bin = None if native_ecw else self.find_gdal_ecw_bridge()
        return {
            "rasterio_available": RASTERIO_AVAILABLE,
            "native_ecw": native_ecw,
            "external_ecw_bridge": bridge_bin is not None,
            "ecw_readable": native_ecw or (bridge_bin is not None),
            "gdal_translate_path": bridge_bin,
            "supported_extensions": [".tif", ".tiff", ".png", ".jpg", ".jpeg", ".asc", ".jp2", ".ecw"],
            "ecw_setup_instructions": self.ECW_SETUP_INSTRUCTIONS,
        }

    def ingest_raster_overlay(
        self,
        db: Session,
        site_id: str,
        storage_root: Path,
        filename: str,
        raw_bytes: bytes,
        worldfile_bytes: Optional[bytes] = None,
        worldfile_ext: Optional[str] = None,
        name: Optional[str] = None,
        is_dem: bool = False,
        max_preview_px: int = 2048,
    ):
        """
        Save an uploaded aerial orthophoto / DEM into jailed storage, generate a WebGL
        PNG preview (converting ECW read-only via native GDAL or external OSGeo4W bridge),
        and persist a `RasterOverlay` database row.
        """
        from ..domain.models_surface import RasterOverlay

        if not RASTERIO_AVAILABLE:
            raise RuntimeError("rasterio is required for raster ingestion")

        ext = Path(filename).suffix.lower()
        validate_untrusted_image_bytes(raw_bytes, ext)

        import tempfile

        raster_id = str(uuid.uuid4())
        safe_stem = "".join(c if (c.isalnum() or c in "-_") else "_" for c in Path(filename).stem)[:64] or "raster"
        raw_name = f"{raster_id[:8]}_{safe_stem}{ext}"
        site_dir = (storage_root / site_id).resolve()

        # SEC-07: Stage and validate with rasterio BEFORE persisting anything into site_dir!
        tmp_dir_obj = tempfile.TemporaryDirectory(prefix="mineopt_raster_stage_")
        try:
            stage_dir = Path(tmp_dir_obj.name)
            stage_raw = stage_dir / raw_name
            stage_raw.write_bytes(raw_bytes)
            stage_wf = None
            if worldfile_bytes and worldfile_ext:
                wf_clean = worldfile_ext if worldfile_ext.startswith(".") else f".{worldfile_ext}"
                stage_wf = stage_raw.with_suffix(wf_clean.lower())
                stage_wf.write_bytes(worldfile_bytes)

            stage_read = stage_raw
            if ext == ".ecw":
                if not self.check_ecw_driver():
                    bridge_exe = self.find_gdal_ecw_bridge()
                    if not bridge_exe:
                        raise RuntimeError(
                            "ECW driver unavailable on this host. Install OSGeo4W/QGIS with the "
                            "free Hexagon ECW read-only plugin or convert `.ecw` to GeoTIFF/COG via "
                            "`gdal_translate -of COG input.ecw output.tif`."
                        )
                    digest = hashlib.sha256(raw_bytes[:65536]).hexdigest()[:12]
                    stage_tif = stage_dir / f"{raster_id[:8]}_{digest}_ecw.tif"
                    bridge_path = Path(bridge_exe)
                    proc = subprocess.run(
                        [bridge_exe, "-of", "GTiff", "-co", "TILED=YES", "-co", "COMPRESS=DEFLATE", str(stage_raw), str(stage_tif)],
                        capture_output=True,
                        text=True,
                        env=self._gdal_env(bridge_path),
                        timeout=180,
                    )
                    if proc.returncode != 0 or not stage_tif.is_file():
                        raise RuntimeError(f"ECW bridge translation failed: {proc.stderr.strip()}")
                    stage_read = stage_tif

            # Pre-validate dimensions & bands strictly against unified 50M/16384/16 limits (SEC-07)
            with rasterio.open(str(stage_read)) as vsrc:
                vw, vh, vb = int(vsrc.width), int(vsrc.height), int(vsrc.count)
                if vb > _MAX_RASTER_BANDS:
                    raise ValueError(f"INVALID_RASTER_IMAGE: Raster has {vb} bands, exceeding limit {_MAX_RASTER_BANDS}.")
                if vw <= 0 or vh <= 0 or vw > _MAX_IMAGE_DIM or vh > _MAX_IMAGE_DIM or (vw * vh) > _MAX_IMAGE_PIXELS:
                    raise ValueError(
                        f"INVALID_RASTER_IMAGE: Raster dimensions {vw}x{vh} ({vw * vh:,} pixels) exceed "
                        f"unified safety limits ({_MAX_IMAGE_DIM}px / {_MAX_IMAGE_PIXELS:,}px)."
                    )

            # Validation passed — move verified staged files into site_dir
            site_dir.mkdir(parents=True, exist_ok=True)
            raw_path = site_dir / raw_name
            shutil.move(str(stage_raw), str(raw_path))
            if stage_wf is not None and stage_wf.is_file():
                shutil.move(str(stage_wf), str(raw_path.with_suffix(stage_wf.suffix)))
            read_path = raw_path
            if stage_read != stage_raw and stage_read.is_file():
                cached_tif = site_dir / stage_read.name
                shutil.move(str(stage_read), str(cached_tif))
                read_path = cached_tif
        finally:
            tmp_dir_obj.cleanup()

        src_format = self._driver_to_format("ECW" if ext == ".ecw" else "GTiff").value
        if ext == ".png":
            src_format = "png"
        elif ext in {".jpg", ".jpeg"}:
            src_format = "jpeg"
        elif ext == ".asc":
            src_format = "asc"
        elif ext == ".ecw":
            src_format = "ecw"

        with rasterio.open(str(read_path)) as src:
            width = int(src.width)
            height = int(src.height)
            band_count = int(src.count)
            # Unified decoded pixel & band limits (50M / 16384 / 16 — SEC-07)
            if band_count > _MAX_RASTER_BANDS:
                raise ValueError(f"Raster has {band_count} bands, exceeding {_MAX_RASTER_BANDS}.")
            if width > _MAX_IMAGE_DIM or height > _MAX_IMAGE_DIM or (width * height) > _MAX_IMAGE_PIXELS:
                raise ValueError(
                    f"Raster dimensions {width}x{height} ({width * height:,} pixels) exceed "
                    f"unified limits ({_MAX_IMAGE_DIM}px / {_MAX_IMAGE_PIXELS:,}px)."
                )

            epsg = None
            try:
                if src.crs:
                    epsg = src.crs.to_epsg()
            except Exception:
                epsg = None

            # Check site CRS for reprojection/de-rotation (G-12)
            from ..domain.models_core import Site
            site_row = db.query(Site).filter(Site.site_id == site_id).first()
            site_epsg = getattr(site_row, "crs_epsg", None) if site_row else None
            has_rot_or_shear = abs(float(src.transform.b)) > 1e-9 or abs(float(src.transform.d)) > 1e-9
            is_unreferenced = src.crs is None and src.transform.is_identity

            needs_warp = bool(
                src.crs is not None and (has_rot_or_shear or (site_epsg and epsg and epsg != site_epsg))
            )
            dst_crs = rasterio.crs.CRS.from_epsg(site_epsg) if (needs_warp and site_epsg) else src.crs

            b = src.bounds
            min_x, min_y, max_x, max_y = float(b.left), float(b.bottom), float(b.right), float(b.top)
            if is_unreferenced:
                self.logger.warning("Uploaded raster '%s' has no CRS or geotransform; using pixel extents.", filename)
                min_x, min_y, max_x, max_y = 0.0, 0.0, float(width), float(height)
            elif min_y > max_y:
                min_y, max_y = max_y, min_y

            scale = min(1.0, float(max_preview_px) / max(width, height, 1))
            out_w = max(1, int(round(width * scale)))
            out_h = max(1, int(round(height * scale)))

            preview_name = f"{raster_id[:8]}_{safe_stem}_preview.png"
            preview_path = site_dir / preview_name

            if needs_warp:
                from rasterio.warp import Resampling as WarpResampling, calculate_default_transform, reproject
                w_transform, w_w, w_h = calculate_default_transform(
                    src.crs, dst_crs, width, height, *src.bounds
                )
                w_scale = min(1.0, float(max_preview_px) / max(w_w, w_h, 1))
                out_w = max(1, int(round(w_w * w_scale)))
                out_h = max(1, int(round(w_h * w_scale)))
                out_transform = w_transform * w_transform.scale(w_w / out_w, w_h / out_h)
                # Compute exact warped north-up bounds
                min_x = float(w_transform.c)
                max_y = float(w_transform.f)
                max_x = min_x + float(w_transform.a) * w_w
                min_y = max_y + float(w_transform.e) * w_h
                if min_x > max_x:
                    min_x, max_x = max_x, min_x
                if min_y > max_y:
                    min_y, max_y = max_y, min_y
                if site_epsg:
                    epsg = site_epsg

                if PIL is not None:
                    if band_count >= 3:
                        dst = np.zeros((3, out_h, out_w), dtype=np.float32)
                        for b_idx in (1, 2, 3):
                            reproject(
                                source=rasterio.band(src, b_idx),
                                destination=dst[b_idx - 1],
                                src_transform=src.transform,
                                src_crs=src.crs,
                                dst_transform=out_transform,
                                dst_crs=dst_crs,
                                resampling=WarpResampling.bilinear,
                            )
                        arr = np.transpose(dst, (1, 2, 0))
                        hi = float(np.nanpercentile(arr, 99.0)) if arr.size else 255.0
                        lo = float(np.nanpercentile(arr, 1.0)) if arr.size else 0.0
                        span = (hi - lo) or 1.0
                        arr = np.clip((arr - lo) / span * 255.0, 0, 255).astype(np.uint8)
                        PIL.Image.fromarray(arr, mode="RGB").save(str(preview_path), format="PNG")
                    else:
                        dst = np.full((out_h, out_w), np.nan, dtype=np.float32)
                        reproject(
                            source=rasterio.band(src, 1),
                            destination=dst,
                            src_transform=src.transform,
                            src_crs=src.crs,
                            dst_transform=out_transform,
                            dst_crs=dst_crs,
                            resampling=WarpResampling.bilinear,
                            dst_nodata=np.nan,
                        )
                        finite = dst[np.isfinite(dst)]
                        if finite.size:
                            lo, hi = float(np.percentile(finite, 2.0)), float(np.percentile(finite, 98.0))
                            span = (hi - lo) or 1.0
                            norm = np.clip((np.nan_to_num(dst, nan=lo) - lo) / span * 255.0, 0, 255).astype(np.uint8)
                        else:
                            norm = np.zeros((out_h, out_w), dtype=np.uint8)
                        PIL.Image.fromarray(norm, mode="L").save(str(preview_path), format="PNG")
                    rel_preview = str(preview_path.relative_to(storage_root)).replace("\\", "/")
                else:
                    rel_preview = None
            elif PIL is not None:
                if band_count >= 3:
                    arr = src.read([1, 2, 3], out_shape=(3, out_h, out_w), resampling=Resampling.bilinear)
                    arr = np.transpose(arr, (1, 2, 0))
                    if arr.dtype != np.uint8:
                        hi = float(np.nanpercentile(arr, 99.0)) if arr.size else 255.0
                        lo = float(np.nanpercentile(arr, 1.0)) if arr.size else 0.0
                        span = (hi - lo) or 1.0
                        arr = np.clip(((arr.astype(np.float32) - lo) / span) * 255.0, 0, 255).astype(np.uint8)
                    PIL.Image.fromarray(arr, mode="RGB").save(str(preview_path), format="PNG")
                else:
                    arr = src.read(1, out_shape=(out_h, out_w), resampling=Resampling.bilinear).astype(np.float32)
                    if src.nodata is not None:
                        arr = np.where(arr == src.nodata, np.nan, arr)
                    finite = arr[np.isfinite(arr)]
                    if finite.size:
                        lo, hi = float(np.percentile(finite, 2.0)), float(np.percentile(finite, 98.0))
                        span = (hi - lo) or 1.0
                        norm = np.clip((np.nan_to_num(arr, nan=lo) - lo) / span * 255.0, 0, 255).astype(np.uint8)
                    else:
                        norm = np.zeros((out_h, out_w), dtype=np.uint8)
                    PIL.Image.fromarray(norm, mode="L").save(str(preview_path), format="PNG")
                rel_preview = str(preview_path.relative_to(storage_root)).replace("\\", "/")
            else:
                rel_preview = None

        rel_file = str(raw_path.relative_to(storage_root)).replace("\\", "/")
        overlay = RasterOverlay(
            raster_id=raster_id,
            site_id=site_id,
            name=(name or Path(filename).stem).strip(),
            source_format=src_format,
            file_path=rel_file,
            preview_path=rel_preview,
            crs_epsg=epsg,
            width=width,
            height=height,
            band_count=band_count,
            min_x=min_x,
            min_y=min_y,
            max_x=max_x,
            max_y=max_y,
            is_dem=is_dem,
            is_active=True,
        )
        db.add(overlay)
        db.commit()
        db.refresh(overlay)
        return overlay


# =============================================================================
# Factory Function
# =============================================================================

def get_raster_service(db: Optional[Session] = None) -> RasterService:
    """Get raster service instance."""
    return RasterService(db)
