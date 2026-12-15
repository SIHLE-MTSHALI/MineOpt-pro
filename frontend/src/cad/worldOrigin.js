/**
 * 64-bit Floating-Origin & Scene Extent helpers for WebGL precision.
 * Keeps real world Easting/Northing/RL in Float64 while offsetting Three.js
 * scene coordinates so mines at UTM N=7,125,000 render without Float32 jitter.
 */

export function computeWorldOrigin(sceneData) {
  if (!sceneData) return { x: 0, y: 0, z: 0 };

  if (Array.isArray(sceneData.boreholePack?.origin) && sceneData.boreholePack.count > 0) {
    const [ox, oy, oz] = sceneData.boreholePack.origin;
    if (Number.isFinite(ox) && Number.isFinite(oy)) {
      return { x: ox, y: oy, z: Number.isFinite(oz) ? oz : 0 };
    }
  }

  let sx = 0;
  let sy = 0;
  let sz = 0;
  let n = 0;

  for (const s of sceneData.surfaces || []) {
    for (const v of (s.vertices || []).slice(0, 64)) {
      if (Number.isFinite(v[0]) && Number.isFinite(v[1])) {
        sx += v[0];
        sy += v[1];
        sz += Number.isFinite(v[2]) ? v[2] : 0;
        n += 1;
      }
    }
  }

  if (n === 0) {
    for (const c of sceneData.boreholes || []) {
      if (Number.isFinite(c.easting) && Number.isFinite(c.northing)) {
        sx += c.easting;
        sy += c.northing;
        sz += Number.isFinite(c.elevation) ? c.elevation : 0;
        n += 1;
      }
    }
  }

  if (n === 0) {
    for (const st of sceneData.cadStrings || []) {
      for (const v of st.vertices || st.vertex_data || []) {
        if (Number.isFinite(v[0]) && Number.isFinite(v[1])) {
          sx += v[0];
          sy += v[1];
          sz += Number.isFinite(v[2]) ? v[2] : 0;
          n += 1;
        }
      }
    }
  }

  if (n === 0) return { x: 0, y: 0, z: 0 };
  return { x: sx / n, y: sy / n, z: sz / n };
}

/**
 * Estimate bounding radius (meters) around Floating Origin so camera presets,
 * grid extent, borehole collar markers, and clip planes automatically frame any mine scale.
 */
export function computeSceneRadius(sceneData, origin = { x: 0, y: 0, z: 0 }) {
  if (!sceneData) return 120;
  let maxDist = 0;
  const checkPt = (ex, ny, rl = origin.z) => {
    if (!Number.isFinite(ex) || !Number.isFinite(ny)) return;
    const dx = ex - origin.x;
    const dz = ny - origin.y;
    const dy = (Number.isFinite(rl) ? rl : origin.z) - origin.z;
    const d = Math.hypot(dx, dz, dy);
    if (d > maxDist) maxDist = d;
  };

  const xyz = sceneData.boreholePack?.collars_xyz || [];
  for (let i = 0; i + 2 < xyz.length; i += 3) {
    checkPt(xyz[i], xyz[i + 1], xyz[i + 2]);
  }
  for (const s of sceneData.surfaces || []) {
    const verts = s.vertices || [];
    const step = Math.max(1, Math.floor(verts.length / 80));
    for (let i = 0; i < verts.length; i += step) {
      checkPt(verts[i][0], verts[i][1], verts[i][2]);
    }
  }
  for (const b of (sceneData.blocks || []).slice(0, 200)) {
    checkPt(b.x, b.y, b.z);
  }
  for (const a of sceneData.areas || []) {
    const poly = a.geometry?.polygon;
    if (Array.isArray(poly)) {
      for (const p of poly) checkPt(p[0], p[1], a.elevation_rl ?? origin.z);
    }
  }
  for (const r of sceneData.rasters || []) {
    if (Array.isArray(r.bounds) && r.bounds.length >= 4) {
      checkPt(r.bounds[0], r.bounds[1], origin.z);
      checkPt(r.bounds[2], r.bounds[3], origin.z);
    }
  }
  return maxDist > 10 ? Math.min(8000, maxDist * 1.1) : 120;
}

/** Convert World (Easting, Northing, RL) -> Three.js local (X=E, Y=RL, Z=N). */
export function worldToScene(pt, origin = { x: 0, y: 0, z: 0 }) {
  const ex = Array.isArray(pt) ? pt[0] : pt.x;
  const ny = Array.isArray(pt) ? pt[1] : pt.y;
  const rl = Array.isArray(pt) ? pt[2] ?? 0 : pt.z ?? 0;
  return [ex - origin.x, rl - origin.z, ny - origin.y];
}

/** Convert Three.js local (X, Y=RL, Z=N) -> World (Easting, Northing, RL). */
export function sceneToWorld(vec, origin = { x: 0, y: 0, z: 0 }) {
  const sx = Array.isArray(vec) ? vec[0] : vec.x;
  const sy = Array.isArray(vec) ? vec[1] : vec.y;
  const sz = Array.isArray(vec) ? vec[2] : vec.z;
  return {
    x: sx + origin.x,
    y: sz + origin.y,
    z: sy + origin.z,
  };
}
