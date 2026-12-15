/**
 * 64-bit Floating-Origin coordinate helpers for WebGL precision.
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
      for (const v of st.vertices || []) {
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
