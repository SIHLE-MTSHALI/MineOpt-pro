import React, { useEffect, useMemo } from 'react';
import * as THREE from 'three';

function pickNiceStep(span, targetTicks = 5) {
  if (!Number.isFinite(span) || span <= 0) return 50;
  const raw = span / Math.max(2, targetTicks);
  const mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const norm = raw / mag;
  if (norm <= 1.2) return mag;
  if (norm <= 2.5) return 2 * mag;
  if (norm <= 5.5) return 5 * mag;
  return 10 * mag;
}

function makeTextSprite(text, color = '#cbd5e1', fontSize = 30) {
  const canvas = document.createElement('canvas');
  canvas.width = 280;
  canvas.height = 64;
  const ctx = canvas.getContext('2d');
  if (ctx) {
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.fillStyle = 'rgba(15, 23, 42, 0.78)';
    ctx.beginPath();
    ctx.roundRect(4, 6, canvas.width - 8, canvas.height - 12, 10);
    ctx.fill();
    ctx.font = `700 ${fontSize}px ui-monospace, SFMono-Regular, Menlo, monospace`;
    ctx.fillStyle = color;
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

export default function CoordinateGridCage({ bounds, origin, visible = true, vex = 1 }) {
  const cageData = useMemo(() => {
    if (!visible || !bounds) return null;
    const { min_e, max_e, min_n, max_n, min_rl, max_rl } = bounds;
    const spanE = Math.max(100, (max_e ?? origin.x + 200) - (min_e ?? origin.x - 200));
    const spanN = Math.max(100, (max_n ?? origin.y + 200) - (min_n ?? origin.y - 200));
    const spanZ = Math.max(40, (max_rl ?? origin.z + 50) - (min_rl ?? origin.z - 80));

    const padE = spanE * 0.04;
    const padN = spanN * 0.04;
    const e0 = (min_e ?? origin.x - 200) - padE;
    const e1 = (max_e ?? origin.x + 200) + padE;
    const n0 = (min_n ?? origin.y - 200) - padN;
    const n1 = (max_n ?? origin.y + 200) + padN;
    const z0 = (min_rl ?? origin.z - 80) - Math.max(10, spanZ * 0.08);
    const z1 = (max_rl ?? origin.z + 50) + Math.max(15, spanZ * 0.12);

    const stepE = pickNiceStep(e1 - e0, 5);
    const stepN = pickNiceStep(n1 - n0, 5);
    const stepZ = pickNiceStep(z1 - z0, 4);

    const x0 = e0 - origin.x;
    const x1 = e1 - origin.x;
    const y0 = z0 - origin.z;
    const y1 = z1 - origin.z;
    const zLoc0 = n0 - origin.y;
    const zLoc1 = n1 - origin.y;

    const linePts = [];
    const labels = [];

    // Outer frame edges (bottom rectangle + vertical corners + top back edges)
    const addSeg = (ax, ay, az, bx, by, bz) => {
      linePts.push(ax, ay, az, bx, by, bz);
    };

    // Easting ticks on south floor edge & north floor wall
    const startE = Math.ceil(e0 / stepE) * stepE;
    for (let e = startE; e <= e1; e += stepE) {
      const lx = e - origin.x;
      addSeg(lx, y0, zLoc0, lx, y0, zLoc1);
      addSeg(lx, y0, zLoc0, lx, y1, zLoc0);
      labels.push({
        pos: [lx, y0, zLoc1 + Math.max(18, spanN * 0.03)],
        text: `${Math.round(e).toLocaleString()}E`,
        color: '#93c5fd',
        key: `E-${e}`,
      });
    }

    // Northing ticks on floor & west back wall
    const startN = Math.ceil(n0 / stepN) * stepN;
    for (let n = startN; n <= n1; n += stepN) {
      const lz = n - origin.y;
      addSeg(x0, y0, lz, x1, y0, lz);
      addSeg(x0, y0, lz, x0, y1, lz);
      labels.push({
        pos: [x1 + Math.max(24, spanE * 0.035), y0, lz],
        text: `${Math.round(n).toLocaleString()}N`,
        color: '#86efac',
        key: `N-${n}`,
      });
    }

    // Elevation RL ticks on north and west walls
    const startZ = Math.ceil(z0 / stepZ) * stepZ;
    for (let rl = startZ; rl <= z1; rl += stepZ) {
      const ly = rl - origin.z;
      addSeg(x0, ly, zLoc0, x1, ly, zLoc0);
      addSeg(x0, ly, zLoc0, x0, ly, zLoc1);
      labels.push({
        pos: [x0 - Math.max(20, spanE * 0.03), ly, zLoc1],
        text: `${Math.round(rl)}mRL`,
        color: '#fde68a',
        key: `Z-${rl}`,
      });
    }

    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute('position', new THREE.Float32BufferAttribute(linePts, 3));

    const labelScaleW = Math.max(70, Math.min(950, Math.max(spanE, spanN) * 0.088));
    const labelScaleH = labelScaleW * 0.23;

    return {
      geometry,
      labels,
      labelScaleW,
      labelScaleH,
      vex,
    };
  }, [visible, bounds, origin.x, origin.y, origin.z, vex]);

  const sprites = useMemo(() => {
    if (!cageData) return [];
    return cageData.labels.map((lb) => {
      const spr = makeTextSprite(lb.text, lb.color);
      return { ...lb, ...spr };
    });
  }, [cageData]);

  useEffect(() => {
    return () => {
      cageData?.geometry?.dispose();
    };
  }, [cageData]);

  useEffect(() => {
    return () => {
      sprites.forEach((s) => {
        s.texture?.dispose();
        s.material?.dispose();
      });
    };
  }, [sprites]);

  if (!cageData) return null;

  return (
    <group>
      <lineSegments geometry={cageData.geometry}>
        <lineBasicMaterial color="#475569" transparent opacity={0.48} />
      </lineSegments>
      {sprites.map((sp) => (
        <sprite
          key={sp.key}
          material={sp.material}
          position={sp.pos}
          scale={[cageData.labelScaleW, cageData.labelScaleH / Math.max(1, cageData.vex), 1]}
        />
      ))}
    </group>
  );
}
