/**
 * 3D CAD Snap & Bearing Math Engine.
 */

export function closestPointOnSegment3D(p, a, b) {
  const abx = b.x - a.x;
  const aby = b.y - a.y;
  const abz = b.z - a.z;
  const lenSq = abx * abx + aby * aby + abz * abz;
  if (lenSq < 1e-9) return { ...a };
  let t = ((p.x - a.x) * abx + (p.y - a.y) * aby + (p.z - a.z) * abz) / lenSq;
  t = Math.max(0, Math.min(1, t));
  return {
    x: a.x + t * abx,
    y: a.y + t * aby,
    z: a.z + t * abz,
  };
}

export function findBestSnap(worldPt, snapMode, snapTargets, toleranceM = 8.0) {
  if (!worldPt || snapMode === 'off') {
    return { point: worldPt, snapped: false, kind: null };
  }

  if (snapMode === 'grid') {
    const step = 5.0;
    return {
      point: {
        x: Math.round(worldPt.x / step) * step,
        y: Math.round(worldPt.y / step) * step,
        z: Math.round(worldPt.z * 2) / 2,
      },
      snapped: true,
      kind: 'grid',
    };
  }

  let best = null;
  let bestDist = toleranceM;

  if (snapMode === 'vertex') {
    for (const v of snapTargets?.vertices || []) {
      const d = Math.hypot(v.x - worldPt.x, v.y - worldPt.y);
      if (d < bestDist) {
        bestDist = d;
        best = { x: v.x, y: v.y, z: v.z };
      }
    }
    if (best) return { point: best, snapped: true, kind: 'vertex' };
  }

  if (snapMode === 'edge') {
    for (const [a, b] of snapTargets?.segments || []) {
      const cp = closestPointOnSegment3D(worldPt, a, b);
      const d = Math.hypot(cp.x - worldPt.x, cp.y - worldPt.y);
      if (d < bestDist) {
        bestDist = d;
        best = cp;
      }
    }
    if (best) return { point: best, snapped: true, kind: 'edge' };
  }

  return { point: worldPt, snapped: false, kind: null };
}

export function computeSegmentMetrics(a, b) {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const dz = (b.z ?? 0) - (a.z ?? 0);
  const horiz = Math.hypot(dx, dy);
  const slope = Math.hypot(horiz, dz);
  const azimuthRad = Math.atan2(dx, dy);
  const azimuthDeg = ((azimuthRad * 180) / Math.PI + 360) % 360;
  const gradePct = horiz > 1e-4 ? (dz / horiz) * 100 : 0;
  return { horiz, slope, dz, azimuthDeg, gradePct };
}
