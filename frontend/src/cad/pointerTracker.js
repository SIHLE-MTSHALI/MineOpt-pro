import * as THREE from 'three';
import { sceneToWorld } from './worldOrigin';
import { findBestSnap } from './snapEngine';

export const SOURCE_LABELS = {
  surface: 'SURFACE',
  block: 'BLOCK',
  borehole: 'BOREHOLE',
  stockpile: 'STOCKPILE',
  string: 'STRING',
  fence: 'FENCE',
  raster: 'RASTER',
  plane: 'DATUM',
  space: '3D SPACE',
  idle: 'IDLE',
};

const _upNormal = new THREE.Vector3(0, 1, 0);
const _workingPlane = new THREE.Plane();
const _cameraPlane = new THREE.Plane();
const _camDir = new THREE.Vector3();
const _targetPt = new THREE.Vector3();
const _hitPt = new THREE.Vector3();

function isFinitePoint(pt) {
  return (
    pt != null &&
    Number.isFinite(pt.x) &&
    Number.isFinite(pt.y) &&
    Number.isFinite(pt.z)
  );
}

/**
 * Resolve a 3D pointer ray (and optional geometry hit) into real-world Easting/Northing/RL
 * coordinates with vertical exaggeration unscaled and snap applied.
 *
 * Priority:
 * 1. Direct 3D geometry hit (`hitPoint`)
 * 2. Infinite horizontal working datum plane at `workingPlaneY` (works from above & below)
 * 3. Camera-facing plane through `fallbackTarget` (guarantees finite XYZ even pointing at sky)
 */
export function resolvePointerWorldPoint({
  ray,
  hitPoint = null,
  hitSource = null,
  workingPlaneY = 0,
  fallbackTarget = null,
  cameraDirection = null,
  maxPlaneDistance = 50000,
  verticalExaggeration = 1,
  worldOrigin = { x: 0, y: 0, z: 0 },
  snapMode = 'off',
  snapTargets = null,
  snapToleranceM = 12.0,
}) {
  let scenePt = null;
  let source = 'idle';

  if (isFinitePoint(hitPoint)) {
    scenePt = { x: hitPoint.x, y: hitPoint.y, z: hitPoint.z };
    source = hitSource || 'surface';
  } else if (ray && isFinitePoint(ray.origin) && isFinitePoint(ray.direction)) {
    // Priority 2: Infinite horizontal working datum plane
    _workingPlane.set(_upNormal, -workingPlaneY);
    const datumHit = ray.intersectPlane(_workingPlane, _hitPt);
    if (datumHit && isFinitePoint(datumHit)) {
      const dist = datumHit.distanceTo(ray.origin);
      if (dist <= maxPlaneDistance) {
        scenePt = { x: datumHit.x, y: datumHit.y, z: datumHit.z };
        source = 'plane';
      }
    }

    // Priority 3: Camera-facing plane through orbit target so horizon/sky always tracks live XYZ
    if (!scenePt) {
      if (isFinitePoint(cameraDirection)) {
        _camDir.set(cameraDirection.x, cameraDirection.y, cameraDirection.z);
      } else {
        _camDir.set(ray.direction.x, ray.direction.y, ray.direction.z);
      }
      if (_camDir.lengthSq() > 1e-8) {
        _camDir.normalize();
        if (isFinitePoint(fallbackTarget)) {
          _targetPt.set(fallbackTarget.x, fallbackTarget.y, fallbackTarget.z);
        } else {
          _targetPt.set(0, workingPlaneY, 0);
        }
        _cameraPlane.setFromNormalAndCoplanarPoint(_camDir, _targetPt);
        const spaceHit = ray.intersectPlane(_cameraPlane, _hitPt);
        if (spaceHit && isFinitePoint(spaceHit)) {
          scenePt = { x: spaceHit.x, y: spaceHit.y, z: spaceHit.z };
          source = 'space';
        }
      }
    }
  }

  if (!scenePt) return null;

  const safeVex = Math.max(1, Number(verticalExaggeration) || 1);
  const unscaled = {
    x: scenePt.x,
    y: scenePt.y / safeVex,
    z: scenePt.z,
  };
  const rawWorld = sceneToWorld(unscaled, worldOrigin);
  const snapRes = snapTargets
    ? findBestSnap(rawWorld, snapMode, snapTargets, snapToleranceM)
    : { point: rawWorld, snapped: false, kind: null };

  return {
    x: snapRes.point.x,
    y: snapRes.point.y,
    z: snapRes.point.z,
    snapped: Boolean(snapRes.snapped),
    snapKind: snapRes.kind || null,
    source,
  };
}
