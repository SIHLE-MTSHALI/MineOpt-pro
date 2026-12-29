"""
Raster Router - Jailed Raster/DEM Operations.

All paths are strictly resolved inside RASTER_STORAGE_DIR (default: backend/storage/rasters)
to prevent path traversal, arbitrary file overwrite, and GDAL /vsi* SSRF.
"""

from pathlib import Path
from typing import List, Optional
import io
import os

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from ..schemas.base import FiniteBaseModel
from sqlalchemy.orm import Session

from ..database import get_db
from ..domain.models_core import Site
from ..domain.models_surface import RasterOverlay
from ._upload_utils import read_upload_bounded
from ..services.raster_service import HillshadeParams, get_raster_service
from ..services.security import UserContext, assert_site_access, get_current_user

router = APIRouter(prefix="/raster", tags=["Raster/DEM"])

_DEFAULT_STORAGE_DIR = (
    Path(__file__).resolve().parents[2] / "storage" / "rasters"
)
_ALLOWED_RASTER_EXTS = {".tif", ".tiff", ".asc", ".dem", ".img", ".ecw", ".png", ".jpg", ".jpeg", ".jp2"}


def get_raster_storage_dir() -> Path:
    base = Path(os.environ.get("RASTER_STORAGE_DIR", str(_DEFAULT_STORAGE_DIR)))
    base.mkdir(parents=True, exist_ok=True)
    return base.resolve()


def _resolve_safe_raster_path(
    raw_path: str,
    must_exist: bool = True,
    current_user: Optional[UserContext] = None,
    db: Optional[Session] = None,
) -> str:
    """Resolve a user-provided relative raster path inside the jailed storage root
    and enforce tenant site ownership on the leading ``<site_id>`` segment.
    """
    if not raw_path or not isinstance(raw_path, str):
        raise HTTPException(status_code=400, detail="Raster path is required")

    cleaned = raw_path.strip()
    lower = cleaned.lower()
    if lower.startswith("/vsi") or "://" in cleaned or "\x00" in cleaned:
        raise HTTPException(status_code=400, detail="Invalid raster path scheme")

    req_path = Path(cleaned)
    if req_path.is_absolute() or ".." in req_path.parts:
        raise HTTPException(status_code=400, detail="Path traversal is not permitted")

    root = get_raster_storage_dir()
    resolved = (root / req_path).resolve()
    try:
        rel = resolved.relative_to(root)
    except ValueError:
        raise HTTPException(status_code=400, detail="Path escapes raster storage root")

    if resolved.suffix.lower() not in _ALLOWED_RASTER_EXTS:
        raise HTTPException(status_code=400, detail="Unsupported raster file extension")

    if current_user is not None and not current_user.is_admin:
        # Must live inside an authorized `<site_id>/...` directory (never root-level).
        if len(rel.parts) < 2:
            raise HTTPException(
                status_code=403,
                detail="Raster path must be scoped to an authorized site directory",
            )
        path_site_id = rel.parts[0]
        if db is not None:
            assert_site_access(db, current_user, path_site_id, resource_type="raster", resource_id=cleaned)
        elif path_site_id not in current_user.site_access:
            raise HTTPException(
                status_code=403,
                detail=f"Access denied to site {path_site_id}",
            )

    if must_exist and not resolved.is_file():
        raise HTTPException(status_code=404, detail="Raster file not found")

    if not must_exist:
        resolved.parent.mkdir(parents=True, exist_ok=True)

    return str(resolved)


class SampleLineRequest(FiniteBaseModel):
    """Request for sampling along a line."""

    file_path: str
    start: List[float] = Field(..., description="[x, y]")
    end: List[float] = Field(..., description="[x, y]")
    interval: float
    band: int = 1


class SamplePointsRequest(FiniteBaseModel):
    """Request for sampling at multiple points."""

    file_path: str
    points: List[List[float]] = Field(..., description="[[x, y], ...]")
    band: int = 1


class GenerateTINRequest(FiniteBaseModel):
    """Request for TIN generation from DEM."""

    file_path: str
    sample_spacing: float
    band: int = 1
    boundary: Optional[List[List[float]]] = Field(None, description="Boundary [[x, y], ...]")


class HillshadeRequest(FiniteBaseModel):
    """Request for hillshade generation."""

    file_path: str
    azimuth: float = 315.0
    altitude: float = 45.0
    z_factor: float = 1.0
    output_path: Optional[str] = None


class MetadataResponse(FiniteBaseModel):
    """Raster metadata response."""

    file_path: str
    format: str
    width: int
    height: int
    band_count: int
    dtype: str
    crs_epsg: Optional[int]
    bounds: List[float]
    resolution: List[float]
    nodata: Optional[float]
    driver: str


class ElevationSampleResponse(FiniteBaseModel):
    """Elevation sample response."""

    x: float
    y: float
    elevation: Optional[float]
    band: int


class TINResponse(FiniteBaseModel):
    """TIN generation response."""

    vertex_count: int
    triangle_count: int
    bounds: List[float]
    sample_spacing: float


class ECWConvertRequest(FiniteBaseModel):
    """Request for ECW to GeoTIFF conversion."""

    ecw_path: str
    output_path: Optional[str] = None


@router.get("/metadata", response_model=MetadataResponse)
def get_metadata(
    file_path: str = Query(..., description="Relative path inside raster storage"),
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    """Get metadata from a raster file."""
    safe_path = _resolve_safe_raster_path(file_path, must_exist=True, current_user=current_user, db=db)
    service = get_raster_service()
    try:
        metadata = service.get_metadata(safe_path)
        return MetadataResponse(
            file_path=file_path,
            format=metadata.format,
            width=metadata.width,
            height=metadata.height,
            band_count=metadata.band_count,
            dtype=metadata.dtype,
            crs_epsg=metadata.crs_epsg,
            bounds=list(metadata.bounds),
            resolution=list(metadata.resolution),
            nodata=metadata.nodata,
            driver=metadata.driver,
        )
    except ImportError as exc:
        raise HTTPException(status_code=501, detail="Raster dependency unavailable") from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Failed to read raster metadata") from exc


@router.get("/check")
def check_readable(
    file_path: str = Query(...),
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    """Check if a raster file is readable."""
    safe_path = _resolve_safe_raster_path(file_path, must_exist=True, current_user=current_user, db=db)
    service = get_raster_service()
    is_readable, error = service.is_readable(safe_path)
    return {
        "file_path": file_path,
        "is_readable": is_readable,
        "error": error if not is_readable else None,
    }


@router.get("/formats")
def get_supported_formats():
    """Get list of supported raster formats."""
    service = get_raster_service()
    return {"formats": service.get_supported_formats()}


@router.get("/sample", response_model=ElevationSampleResponse)
def sample_elevation(
    file_path: str = Query(...),
    x: float = Query(..., allow_inf_nan=False),
    y: float = Query(..., allow_inf_nan=False),
    band: int = Query(1, ge=1),
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    """Sample elevation at a specific point."""
    safe_path = _resolve_safe_raster_path(file_path, must_exist=True, current_user=current_user, db=db)
    service = get_raster_service()
    try:
        elevation = service.sample_elevation(safe_path, x, y, band)
        return ElevationSampleResponse(x=x, y=y, elevation=elevation, band=band)
    except ImportError as exc:
        raise HTTPException(status_code=501, detail="Raster dependency unavailable") from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Failed to sample elevation") from exc


@router.post("/sample-line")
def sample_along_line(
    request: SampleLineRequest,
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    """Sample elevations along a line."""
    safe_path = _resolve_safe_raster_path(request.file_path, must_exist=True, current_user=current_user, db=db)
    service = get_raster_service()
    try:
        samples = service.sample_along_line(
            safe_path,
            tuple(request.start),
            tuple(request.end),
            request.interval,
            request.band,
        )
        return {
            "sample_count": len(samples),
            "samples": [
                {"x": s.x, "y": s.y, "elevation": s.elevation, "band": s.band}
                for s in samples
            ],
        }
    except ImportError as exc:
        raise HTTPException(status_code=501, detail="Raster dependency unavailable") from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Failed to sample line") from exc


@router.post("/sample-points")
def sample_at_points(
    request: SamplePointsRequest,
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    """Sample elevations at multiple points."""
    safe_path = _resolve_safe_raster_path(request.file_path, must_exist=True, current_user=current_user, db=db)
    service = get_raster_service()
    try:
        points = [(p[0], p[1]) for p in request.points]
        samples = service.sample_elevations(safe_path, points, request.band)
        return {
            "sample_count": len(samples),
            "samples": [
                {"x": s.x, "y": s.y, "elevation": s.elevation}
                for s in samples
            ],
        }
    except ImportError as exc:
        raise HTTPException(status_code=501, detail="Raster dependency unavailable") from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Failed to sample points") from exc


@router.post("/tin", response_model=TINResponse)
def generate_tin(
    request: GenerateTINRequest,
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    """Generate TIN from DEM raster."""
    safe_path = _resolve_safe_raster_path(request.file_path, must_exist=True, current_user=current_user, db=db)
    service = get_raster_service()
    try:
        boundary = [(p[0], p[1]) for p in request.boundary] if request.boundary else None
        result = service.generate_tin_from_dem(
            safe_path, request.sample_spacing, request.band, boundary
        )
        return TINResponse(
            vertex_count=result["vertex_count"],
            triangle_count=result["triangle_count"],
            bounds=list(result["bounds"]),
            sample_spacing=result["sample_spacing"],
        )
    except ImportError as exc:
        raise HTTPException(status_code=501, detail="Raster dependency unavailable") from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Failed to generate TIN") from exc


@router.post("/tin/full")
def generate_tin_full(
    request: GenerateTINRequest,
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    """Generate TIN from DEM raster, returning full geometry."""
    safe_path = _resolve_safe_raster_path(request.file_path, must_exist=True, current_user=current_user, db=db)
    service = get_raster_service()
    try:
        boundary = [(p[0], p[1]) for p in request.boundary] if request.boundary else None
        result = service.generate_tin_from_dem(
            safe_path, request.sample_spacing, request.band, boundary
        )
        return {
            "vertices": [[v[0], v[1], v[2]] for v in result["vertices"]],
            "triangles": [list(t) for t in result["triangles"]],
            "vertex_count": result["vertex_count"],
            "triangle_count": result["triangle_count"],
            "bounds": list(result["bounds"]),
            "sample_spacing": result["sample_spacing"],
        }
    except ImportError as exc:
        raise HTTPException(status_code=501, detail="Raster dependency unavailable") from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Failed to generate TIN") from exc


@router.get("/tile/{zoom}/{tile_x}/{tile_y}.png")
def get_tile(
    zoom: int,
    tile_x: int,
    tile_y: int,
    file_path: str = Query(...),
    tile_size: int = Query(256, ge=128, le=512),
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    """Get a map tile at specified TMS coordinates."""
    safe_path = _resolve_safe_raster_path(file_path, must_exist=True, current_user=current_user, db=db)
    service = get_raster_service()
    try:
        tile = service.generate_tile(safe_path, tile_x, tile_y, zoom, tile_size)
        return Response(content=tile.data, media_type="image/png")
    except ImportError as exc:
        raise HTTPException(status_code=501, detail="Raster dependency unavailable") from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Failed to generate tile") from exc


@router.get("/overview")
def get_overview(
    file_path: str = Query(...),
    max_size: int = Query(512, ge=64, le=2048),
    band: int = Query(1, ge=1),
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    """Get a downsampled overview image of the raster."""
    safe_path = _resolve_safe_raster_path(file_path, must_exist=True, current_user=current_user, db=db)
    service = get_raster_service()
    try:
        image_bytes = service.generate_overview_image(safe_path, max_size, band)
        return Response(content=image_bytes, media_type="image/png")
    except ImportError as exc:
        raise HTTPException(status_code=501, detail="Raster dependency unavailable") from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Failed to generate overview") from exc


@router.post("/hillshade")
def generate_hillshade(
    request: HillshadeRequest,
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    """Generate hillshade from DEM."""
    safe_in = _resolve_safe_raster_path(request.file_path, must_exist=True, current_user=current_user, db=db)
    safe_out = (
        _resolve_safe_raster_path(request.output_path, must_exist=False, current_user=current_user, db=db)
        if request.output_path
        else None
    )
    service = get_raster_service()
    try:
        params = HillshadeParams(
            azimuth=request.azimuth,
            altitude=request.altitude,
            z_factor=request.z_factor,
        )
        hillshade = service.generate_hillshade(safe_in, params, safe_out)
        return {
            "success": True,
            "output_path": request.output_path,
            "shape": list(hillshade.shape),
            "min_value": int(hillshade.min()),
            "max_value": int(hillshade.max()),
        }
    except ImportError as exc:
        raise HTTPException(status_code=501, detail="Raster dependency unavailable") from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Failed to generate hillshade") from exc


@router.get("/hillshade/preview")
def get_hillshade_preview(
    file_path: str = Query(...),
    azimuth: float = Query(315.0, allow_inf_nan=False),
    altitude: float = Query(45.0, allow_inf_nan=False),
    z_factor: float = Query(1.0, gt=0.0, allow_inf_nan=False),
    max_size: int = Query(512, ge=64, le=2048),
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    """Get hillshade preview as PNG image."""
    safe_path = _resolve_safe_raster_path(file_path, must_exist=True, current_user=current_user, db=db)
    service = get_raster_service()
    try:
        from PIL import Image

        params = HillshadeParams(azimuth=azimuth, altitude=altitude, z_factor=z_factor)
        hillshade = service.generate_hillshade(safe_path, params)
        img = Image.fromarray(hillshade, mode="L")
        if img.width > max_size or img.height > max_size:
            ratio = min(max_size / img.width, max_size / img.height)
            img = img.resize((int(img.width * ratio), int(img.height * ratio)), Image.LANCZOS)
        buffer = io.BytesIO()
        img.save(buffer, format="PNG")
        return Response(content=buffer.getvalue(), media_type="image/png")
    except ImportError as exc:
        raise HTTPException(status_code=501, detail="Raster dependency unavailable") from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Failed to generate hillshade preview") from exc


@router.get("/ecw/status")
def ecw_driver_status():
    """Check ECW driver availability."""
    service = get_raster_service()
    available = service.check_ecw_driver()
    result = {
        "ecw_driver_available": available,
        "read_support": available,
        "write_support": False,
        "recommended_format": "GeoTIFF",
        "license": "Free for desktop read-only (no paid license required)",
    }
    if not available:
        result["setup_instructions"] = service.ECW_SETUP_INSTRUCTIONS
        result["conversion_endpoint"] = "/raster/convert/ecw-to-geotiff"
    return result


@router.post("/convert/ecw-to-geotiff")
def convert_ecw_to_geotiff(
    request: ECWConvertRequest,
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    """Convert an ECW file to GeoTIFF format inside jailed storage."""
    safe_in = _resolve_safe_raster_path(request.ecw_path, must_exist=True, current_user=current_user, db=db)
    safe_out = (
        _resolve_safe_raster_path(request.output_path, must_exist=False, current_user=current_user, db=db)
        if request.output_path
        else None
    )
    service = get_raster_service()
    try:
        output = service.convert_ecw_to_geotiff(safe_in, safe_out)
        metadata = service.get_metadata(output)
        return {
            "success": True,
            "input_path": request.ecw_path,
            "output_path": request.output_path,
            "format": "GeoTIFF",
            "width": metadata.width,
            "height": metadata.height,
            "band_count": metadata.band_count,
            "crs_epsg": metadata.crs_epsg,
        }
    except RuntimeError as exc:
        raise HTTPException(status_code=501, detail="ECW driver not available") from exc
    except ImportError as exc:
        raise HTTPException(status_code=501, detail="Raster dependency unavailable") from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Failed to convert ECW file") from exc


@router.get("/capabilities")
def raster_capabilities():
    """Report supported raster formats plus native/OSGeo4W ECW read status."""
    return get_raster_service().detect_raster_capabilities()


@router.post("/upload", status_code=201)
def upload_raster_overlay(
    site_id: str = Form(...),
    file: UploadFile = File(...),
    world_file: Optional[UploadFile] = File(None),
    name: Optional[str] = Form(None),
    is_dem: bool = Form(False),
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    """Upload a GeoTIFF/COG/PNG/JPEG/ASC or read-only ECW orthophoto overlay."""
    assert_site_access(db, current_user, site_id)
    if not db.query(Site).filter(Site.site_id == site_id).first():
        raise HTTPException(status_code=404, detail="Site not found")
    filename = file.filename or "overlay.tif"
    ext = Path(filename).suffix.lower()
    if ext not in _ALLOWED_RASTER_EXTS:
        raise HTTPException(status_code=400, detail=f"Unsupported raster extension: {ext}")

    raw_bytes = read_upload_bounded(file, max_bytes=100 * 1024 * 1024)
    wf_bytes = read_upload_bounded(world_file) if world_file else None
    wf_ext = Path(world_file.filename).suffix.lower() if (world_file and world_file.filename) else None

    try:
        ov = get_raster_service(db).ingest_raster_overlay(
            db=db,
            site_id=site_id,
            storage_root=get_raster_storage_dir(),
            filename=filename,
            raw_bytes=raw_bytes,
            worldfile_bytes=wf_bytes,
            worldfile_ext=wf_ext,
            name=name,
            is_dem=is_dem,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Failed to ingest raster: {exc}") from exc

    return {
        "raster_id": ov.raster_id,
        "site_id": ov.site_id,
        "name": ov.name,
        "source_format": ov.source_format,
        "crs_epsg": ov.crs_epsg,
        "width": ov.width,
        "height": ov.height,
        "band_count": ov.band_count,
        "bounds": [ov.min_x, ov.min_y, ov.max_x, ov.max_y],
        "is_dem": ov.is_dem,
        "image_url": f"/raster/{ov.raster_id}/image",
    }


@router.get("/site/{site_id}")
def list_site_rasters(site_id: str, db: Session = Depends(get_db)):
    """List persisted aerial imagery / DEM overlays for a site."""
    rows = (
        db.query(RasterOverlay)
        .filter(RasterOverlay.site_id == site_id, RasterOverlay.is_active == True)
        .order_by(RasterOverlay.created_at.desc())
        .all()
    )
    return [
        {
            "raster_id": r.raster_id,
            "site_id": r.site_id,
            "name": r.name,
            "source_format": r.source_format,
            "crs_epsg": r.crs_epsg,
            "width": r.width,
            "height": r.height,
            "band_count": r.band_count,
            "bounds": [r.min_x, r.min_y, r.max_x, r.max_y],
            "is_dem": r.is_dem,
            "image_url": f"/raster/{r.raster_id}/image",
        }
        for r in rows
    ]


@router.get("/{raster_id}/image")
def get_raster_preview_image(
    raster_id: str,
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    """Serve cached WebGL-ready PNG preview for a site raster overlay."""
    ov = db.query(RasterOverlay).filter(RasterOverlay.raster_id == raster_id).first()
    if not ov or not ov.preview_path:
        raise HTTPException(status_code=404, detail="Raster preview not found")
    assert_site_access(db, current_user, ov.site_id, resource_type="raster", resource_id=raster_id)
    safe_preview = _resolve_safe_raster_path(ov.preview_path, must_exist=True, current_user=current_user, db=db)
    with open(safe_preview, "rb") as fh:
        data = fh.read()
    return Response(
        content=data,
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@router.delete("/{raster_id}")
def delete_raster_overlay(raster_id: str, db: Session = Depends(get_db)):
    """Delete a raster overlay record."""
    ov = db.query(RasterOverlay).filter(RasterOverlay.raster_id == raster_id).first()
    if not ov:
        raise HTTPException(status_code=404, detail="Raster overlay not found")
    db.delete(ov)
    db.commit()
    return {"deleted": True, "raster_id": raster_id}
