import React, { useEffect, useMemo, useRef } from 'react';
import * as THREE from 'three';
import { worldToScene } from '../../../cad/worldOrigin';

const SEAM_COLORS = {
  ANDERSON: '#f59e0b',
  'DIETZ 2': '#fb923c',
  'DIETZ 3': '#ef4444',
  CANYON: '#ec4899',
  'LOWER CANYON': '#c084fc',
  SMITH: '#38bdf8',
  ROLAND: '#2dd4bf',
  'SEAM 4 UPPER': '#f59e0b',
  'SEAM 4 LOWER': '#ec4899',
  'SEAM 5': '#38bdf8',
  'SEAM 2': '#a855f7',
};

const LITH_COLORS = {
  coal: '#f59e0b',
  sandstone: '#d4a373',
  shale: '#64748b',
  siltstone: '#94a3b8',
  claystone: '#a78bfa',
  mudstone: '#78716c',
  clinker: '#dc2626',
  soil: '#92400e',
  limestone: '#38bdf8',
  conglomerate: '#fbbf24',
  tillite: '#475569',
};

function getIntervalColor(seg, colorBy) {
  if (colorBy === 'ash') {
    if (!seg.is_coal || seg.ash == null) return new THREE.Color('#334155');
    const t = Math.max(0, Math.min(1, (seg.ash - 4) / 20));
    return new THREE.Color().setHSL((1 - t) * 0.34, 0.85, 0.5);
  }
  if (colorBy === 'cv') {
    if (!seg.is_coal || seg.cv == null) return new THREE.Color('#334155');
    const t = Math.max(0, Math.min(1, (seg.cv - 16) / 10));
    return new THREE.Color().setHSL(t * 0.36, 0.85, 0.5);
  }
  if (seg.seam) {
    const key = String(seg.seam).toUpperCase().trim();
    if (SEAM_COLORS[key]) return new THREE.Color(SEAM_COLORS[key]);
    return new THREE.Color('#f59e0b');
  }
  const lithLow = String(seg.lith || '').toLowerCase();
  for (const [k, hex] of Object.entries(LITH_COLORS)) {
    if (lithLow.includes(k)) return new THREE.Color(hex);
  }
  return new THREE.Color('#64748b');
}

function makeCollarLabel(text, highlighted = false) {
  const canvas = document.createElement('canvas');
  canvas.width = 192;
  canvas.height = 44;
  const ctx = canvas.getContext('2d');
  if (ctx) {
    ctx.fillStyle = highlighted ? 'rgba(14, 165, 233, 0.92)' : 'rgba(15, 23, 42, 0.78)';
    ctx.beginPath();
    ctx.roundRect(4, 4, canvas.width - 8, canvas.height - 8, 8);
    ctx.fill();
    ctx.font = '600 22px ui-monospace, SFMono-Regular, Menlo, monospace';
    ctx.fillStyle = highlighted ? '#ffffff' : '#e2e8f0';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText(text, canvas.width / 2, canvas.height / 2);
  }
  const texture = new THREE.CanvasTexture(canvas);
  texture.minFilter = THREE.LinearFilter;
  const material = new THREE.SpriteMaterial({
    map: texture,
    transparent: true,
    depthTest: false,
  });
  return { texture, material };
}

export default function Borehole3DPack({
  pack,
  origin,
  selectedId,
  collarRadius = 4.0,
  sceneRadius = 1500,
  colorBy = 'material',
  opacity = 1,
  showLabels = true,
  clippingPlanes = null,
  vex = 1,
  onSelect,
  onInspectBorehole,
  onHover,
}) {
  const collarRef = useRef(null);
  const segRef = useRef(null);

  const segs = useMemo(() => pack?.interval_segments || [], [pack]);

  // Fallback trace lines if no interval_segments are available
  const fallbackLineGeom = useMemo(() => {
    if (segs.length > 0) return null;
    const raw = pack?.trace_segments_xyz || [];
    if (raw.length < 6) return null;
    const arr = new Float32Array(raw.length);
    for (let i = 0; i < raw.length; i += 3) {
      arr[i] = raw[i] - origin.x;
      arr[i + 1] = raw[i + 2] - origin.z;
      arr[i + 2] = raw[i + 1] - origin.y;
    }
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.BufferAttribute(arr, 3));
    return g;
  }, [pack, origin, segs.length]);

  useEffect(() => {
    return () => {
      fallbackLineGeom?.dispose();
    };
  }, [fallbackLineGeom]);

  // Populate InstancedMesh for Collar Cones
  useEffect(() => {
    const mesh = collarRef.current;
    const n = pack?.count || 0;
    if (!mesh || n === 0) return;
    const dummy = new THREE.Object3D();
    const xyz = pack.collars_xyz || [];
    const cids = pack.collar_ids || [];
    const colNormal = new THREE.Color('#f8fafc');
    const colSel = new THREE.Color('#38bdf8');

    for (let i = 0; i < n; i++) {
      const [lx, ly, lz] = worldToScene([xyz[i * 3] || 0, xyz[i * 3 + 1] || 0, xyz[i * 3 + 2] || 0], origin);
      dummy.position.set(lx, ly + 0.6, lz);
      dummy.scale.set(1, 1, 1);
      dummy.updateMatrix();
      mesh.setMatrixAt(i, dummy.matrix);
      mesh.setColorAt(i, cids[i] === selectedId ? colSel : colNormal);
    }
    mesh.instanceMatrix.needsUpdate = true;
    if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true;
  }, [pack, origin, selectedId]);

  // Populate InstancedMesh for 3D Downhole Interval Cylinders
  useEffect(() => {
    const mesh = segRef.current;
    if (!mesh || segs.length === 0) return;
    const dummy = new THREE.Object3D();
    const up = new THREE.Vector3(0, 1, 0);
    const v0 = new THREE.Vector3();
    const v1 = new THREE.Vector3();
    const dir = new THREE.Vector3();

    for (let i = 0; i < segs.length; i++) {
      const s = segs[i];
      const p0s = worldToScene(s.p0, origin);
      const p1s = worldToScene(s.p1, origin);
      v0.set(p0s[0], p0s[1], p0s[2]);
      v1.set(p1s[0], p1s[1], p1s[2]);
      dir.subVectors(v1, v0);
      const len = Math.max(0.25, dir.length());
      dummy.position.copy(v0).addScaledVector(dir, 0.5);
      dummy.quaternion.setFromUnitVectors(up, dir.normalize());
      const thickMul = s.is_coal ? 1.55 : 0.85;
      dummy.scale.set(thickMul, len, thickMul);
      dummy.updateMatrix();
      mesh.setMatrixAt(i, dummy.matrix);
      mesh.setColorAt(i, s.cid === selectedId ? new THREE.Color('#38bdf8') : getIntervalColor(s, colorBy));
    }
    mesh.instanceMatrix.needsUpdate = true;
    if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true;
  }, [segs, origin, selectedId, colorBy]);

  // Spatially thinned Collar Labels (<= 32 crisp labels + always selected collar)
  const collarSprites = useMemo(() => {
    if (!showLabels || !pack?.count) return [];
    const n = pack.count;
    const xyz = pack.collars_xyz || [];
    const cids = pack.collar_ids || [];
    const hids = pack.hole_ids || [];
    const maxLabels = 32;
    const stride = Math.max(1, Math.floor(n / maxLabels));
    const chosen = new Set();
    for (let i = 0; i < n; i += stride) chosen.add(i);
    if (selectedId) {
      const sIdx = cids.indexOf(selectedId);
      if (sIdx >= 0) chosen.add(sIdx);
    }
    const items = [];
    chosen.forEach((idx) => {
      const pos = worldToScene([xyz[idx * 3] || 0, xyz[idx * 3 + 1] || 0, (xyz[idx * 3 + 2] || 0) + 2], origin);
      const spr = makeCollarLabel(hids[idx] || `BH-${idx + 1}`, cids[idx] === selectedId);
      items.push({ key: cids[idx] || idx, pos, ...spr });
    });
    return items;
  }, [showLabels, pack, origin, selectedId]);

  useEffect(() => {
    return () => {
      collarSprites.forEach((s) => {
        s.texture?.dispose();
        s.material?.dispose();
      });
    };
  }, [collarSprites]);

  if (!pack || pack.count === 0) return null;

  const labelW = Math.max(36, Math.min(340, sceneRadius * 0.036));
  const labelH = (labelW * 0.24) / Math.max(1, vex);
  const cylR = Math.max(1.8, collarRadius * 0.72);

  return (
    <group>
      {/* Collar Cones */}
      <instancedMesh
        ref={collarRef}
        args={[null, null, pack.count]}
        userData={{ pickSource: 'borehole' }}
        onPointerMove={
          onHover
            ? (e) => {
                e.stopPropagation();
                onHover(e.point);
              }
            : undefined
        }
        onClick={(e) => {
          e.stopPropagation();
          const idx = e.instanceId;
          const cid = pack.collar_ids?.[idx];
          if (!cid) return;
          const xyz = pack.collars_xyz || [];
          onSelect({
            type: 'Borehole',
            id: cid,
            label: pack.hole_ids?.[idx] || cid,
            data: {
              easting: xyz[idx * 3],
              northing: xyz[idx * 3 + 1],
              elevation: xyz[idx * 3 + 2],
              total_depth_m: pack.total_depths?.[idx],
            },
          });
          if (onInspectBorehole) onInspectBorehole(cid);
        }}
      >
        <coneGeometry args={[collarRadius, collarRadius * 1.4, 8]} />
        <meshStandardMaterial
          transparent={opacity < 1}
          opacity={opacity}
          clippingPlanes={clippingPlanes}
        />
      </instancedMesh>

      {/* 3D Downhole Lithology / Seam Cylinders */}
      {segs.length > 0 && (
        <instancedMesh
          ref={segRef}
          args={[null, null, segs.length]}
          userData={{ pickSource: 'borehole' }}
          onPointerMove={
            onHover
              ? (e) => {
                  e.stopPropagation();
                  onHover(e.point);
                }
              : undefined
          }
          onClick={(e) => {
            e.stopPropagation();
            const s = segs[e.instanceId];
            if (!s) return;
            onSelect({
              type: 'Borehole Interval',
              id: s.cid,
              label: `${s.hid} (${s.from_m}–${s.to_m}m)`,
              data: {
                hole_id: s.hid,
                from_m: s.from_m,
                to_m: s.to_m,
                seam: s.seam,
                lithology: s.lith,
                ash_pct: s.ash,
                cv_mj_kg: s.cv,
              },
            });
            if (onInspectBorehole) onInspectBorehole(s.cid);
          }}
        >
          <cylinderGeometry args={[cylR, cylR, 1, 8]} />
          <meshStandardMaterial
            transparent={opacity < 1}
            opacity={opacity}
            roughness={0.55}
            clippingPlanes={clippingPlanes}
          />
        </instancedMesh>
      )}

      {/* Fallback lines if interval_segments empty */}
      {fallbackLineGeom && (
        <lineSegments geometry={fallbackLineGeom}>
          <lineBasicMaterial color="#30d158" transparent={opacity < 1} opacity={opacity} />
        </lineSegments>
      )}

      {/* Collar ID Labels */}
      {collarSprites.map((sp) => (
        <sprite
          key={sp.key}
          material={sp.material}
          position={sp.pos}
          scale={[labelW, labelH, 1]}
        />
      ))}
    </group>
  );
}
