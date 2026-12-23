import React, { useEffect, useMemo } from 'react';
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
};

function buildQuadGeometry(p00, p10, p11, p01) {
  const geom = new THREE.BufferGeometry();
  const positions = new Float32Array([
    p00[0], p00[1], p00[2],
    p10[0], p10[1], p10[2],
    p11[0], p11[1], p11[2],
    p00[0], p00[1], p00[2],
    p11[0], p11[1], p11[2],
    p01[0], p01[1], p01[2],
  ]);
  geom.setAttribute('position', new THREE.BufferAttribute(positions, 3));
  geom.computeVertexNormals();
  return geom;
}

function buildQuadOutline(p00, p10, p11, p01, color) {
  const pts = [
    new THREE.Vector3(...p00),
    new THREE.Vector3(...p10),
    new THREE.Vector3(...p11),
    new THREE.Vector3(...p01),
    new THREE.Vector3(...p00),
  ];
  const geom = new THREE.BufferGeometry().setFromPoints(pts);
  const mat = new THREE.LineBasicMaterial({ color, transparent: true, opacity: 0.95 });
  return { line: new THREE.Line(geom, mat), geom, mat };
}

export default function Fence3DPlane({
  fenceData,
  origin,
  visible = true,
  clippingPlanes = null,
}) {
  const objects = useMemo(() => {
    if (!visible || !fenceData?.holes || fenceData.holes.length < 2) {
      return { hostWalls: [], seamWalls: [], outlines: [], pinsGeom: null };
    }

    const holes = fenceData.holes;
    const hostWalls = [];
    const seamWalls = [];
    const outlines = [];
    const pinPositions = [];

    const baseRl = Number.isFinite(fenceData.z_min) ? fenceData.z_min : 950;

    // 1. Vertical borehole trace pins along the fence curtain
    for (const h of holes) {
      const top = worldToScene([h.easting, h.northing, h.elevation], origin);
      const bot = worldToScene([h.easting, h.northing, h.elevation - (h.total_depth || 60)], origin);
      pinPositions.push(...top, ...bot);
    }

    // 2. Host overburden / interburden semi-transparent vertical backdrop panels
    for (let i = 0; i < holes.length - 1; i++) {
      const h0 = holes[i];
      const h1 = holes[i + 1];
      const p00 = worldToScene([h0.easting, h0.northing, h0.elevation], origin);
      const p10 = worldToScene([h1.easting, h1.northing, h1.elevation], origin);
      const p11 = worldToScene([h1.easting, h1.northing, baseRl], origin);
      const p01 = worldToScene([h0.easting, h0.northing, baseRl], origin);
      hostWalls.push({
        key: `host-${i}`,
        geom: buildQuadGeometry(p00, p10, p11, p01),
      });
    }

    // 3. Vibrant correlated Coal Seam ribbons between consecutive intercept holes
    for (const sc of fenceData.seam_correlations || []) {
      const sname = String(sc.seam_name || '').toUpperCase().trim();
      const color = SEAM_COLORS[sname] || '#f59e0b';
      (sc.segments || []).forEach((seg, sIdx) => {
        const h0 = holes[seg.h0_idx];
        const h1 = holes[seg.h1_idx];
        if (!h0 || !h1) return;
        const p00 = worldToScene([h0.easting, h0.northing, seg.roof0], origin);
        const p10 = worldToScene([h1.easting, h1.northing, seg.roof1], origin);
        const p11 = worldToScene([h1.easting, h1.northing, seg.floor1], origin);
        const p01 = worldToScene([h0.easting, h0.northing, seg.floor0], origin);
        seamWalls.push({
          key: `seam-${sname}-${sIdx}`,
          color,
          dashed: Boolean(seg.pinched_gap),
          geom: buildQuadGeometry(p00, p10, p11, p01),
        });
        outlines.push({
          key: `out-${sname}-${sIdx}`,
          ...buildQuadOutline(p00, p10, p11, p01, '#fef3c7'),
        });
      });
    }

    const pinsGeom = new THREE.BufferGeometry();
    pinsGeom.setAttribute('position', new THREE.Float32BufferAttribute(pinPositions, 3));

    return { hostWalls, seamWalls, outlines, pinsGeom };
  }, [visible, fenceData, origin]);

  useEffect(() => {
    return () => {
      objects.hostWalls.forEach((w) => w.geom?.dispose());
      objects.seamWalls.forEach((w) => w.geom?.dispose());
      objects.outlines.forEach((o) => {
        o.geom?.dispose();
        o.mat?.dispose();
      });
      objects.pinsGeom?.dispose();
    };
  }, [objects]);

  if (!visible || (objects.hostWalls.length === 0 && objects.seamWalls.length === 0)) {
    return null;
  }

  return (
    <group>
      {objects.hostWalls.map((w) => (
        <mesh key={w.key} geometry={w.geom} userData={{ pickSource: 'fence' }}>
          <meshStandardMaterial
            color="#334155"
            transparent
            opacity={0.28}
            side={THREE.DoubleSide}
            depthWrite={false}
            clippingPlanes={clippingPlanes}
          />
        </mesh>
      ))}
      {objects.seamWalls.map((w) => (
        <mesh key={w.key} geometry={w.geom} userData={{ pickSource: 'fence' }}>
          <meshStandardMaterial
            color={w.color}
            emissive={w.color}
            emissiveIntensity={0.28}
            transparent
            opacity={w.dashed ? 0.55 : 0.9}
            side={THREE.DoubleSide}
            clippingPlanes={clippingPlanes}
          />
        </mesh>
      ))}
      {objects.outlines.map((o) => (
        <primitive key={o.key} object={o.line} />
      ))}
      {objects.pinsGeom && (
        <lineSegments geometry={objects.pinsGeom}>
          <lineBasicMaterial color="#e2e8f0" />
        </lineSegments>
      )}
    </group>
  );
}
