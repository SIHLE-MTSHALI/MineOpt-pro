import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import * as THREE from 'three';
import { Canvas, useFrame, useThree } from '@react-three/fiber';
import { Grid, OrbitControls } from '@react-three/drei';
import { acceleratedRaycast, computeBoundsTree, disposeBoundsTree } from 'three-mesh-bvh';
import {
  Box,
  Layers,
  Maximize2,
  Pause,
  Play,
  RefreshCw,
  Scissors,
  SkipBack,
  SkipForward,
  SlidersHorizontal,
  Tag,
  Trash2,
} from 'lucide-react';
import {
  blockModelAPI,
  boreholeAPI,
  cadStringAPI,
  calendarAPI,
  configAPI,
  pitDesignAPI,
  rasterAPI,
  scheduleAPI,
  stockpileAPI,
  surfaceAPI,
} from '../../../services/api';
import { useSite } from '../../../context/SiteContext';
import { useToast } from '../../../context/ToastContext';
import { useWorkspaceStore } from '../../../store/workspaceStore';
import {
  computeSceneRadius,
  computeWorldOrigin,
  sceneToWorld,
  worldToScene,
} from '../../../cad/worldOrigin';
import { computeSegmentMetrics, findBestSnap } from '../../../cad/snapEngine';
import CadCommandBar from '../CadCommandBar';
import CoordinateGridCage from '../cad/CoordinateGridCage';
import Borehole3DPack from '../cad/Borehole3DPack';
import ViewportHudOverlay from '../cad/ViewportHudOverlay';

// Enable BVH accelerated raycasting once for CAD precision picking
THREE.BufferGeometry.prototype.computeBoundsTree = computeBoundsTree;
THREE.BufferGeometry.prototype.disposeBoundsTree = disposeBoundsTree;
THREE.Mesh.prototype.raycast = acceleratedRaycast;

function CameraRig({ cameraPreset, fitSignal, sceneRadius, controlsRef }) {
  const { camera } = useThree();

  useEffect(() => {
    const dist = Math.max(120, sceneRadius * 1.45);
    const dirMap = {
      iso: [dist * 0.78, dist * 0.56, dist * 0.78],
      plan: [0, dist * 1.6, 0.01],
      north: [0, dist * 0.35, dist * 1.35],
      east: [dist * 1.35, dist * 0.35, 0],
    };
    const pos = dirMap[cameraPreset] || dirMap.iso;
    camera.position.set(...pos);
    camera.updateProjectionMatrix();
    const ctrl = controlsRef.current;
    if (ctrl) {
      ctrl.target.set(0, 0, 0);
      ctrl.update();
    }
  }, [camera, cameraPreset, fitSignal, sceneRadius, controlsRef]);

  return null;
}

function CameraTelemetryTracker({ controlsRef, onTelemetry }) {
  const { camera, size } = useThree();
  const lastRef = useRef({ az: 0, ppm: 0.05, t: 0 });

  useFrame(() => {
    const now = performance.now();
    if (now - lastRef.current.t < 140) return;
    const tgt = controlsRef.current?.target || new THREE.Vector3();
    const dx = camera.position.x - tgt.x;
    const dz = camera.position.z - tgt.z;
    const azDeg = (Math.atan2(dx, dz) * 180) / Math.PI;
    const dist = Math.max(10, camera.position.distanceTo(tgt));
    const fovRad = ((camera.fov || 45) * Math.PI) / 180;
    const visH = 2 * dist * Math.tan(fovRad / 2);
    const ppm = size.height / Math.max(1, visH);

    if (
      Math.abs(azDeg - lastRef.current.az) > 1.5 ||
      Math.abs(ppm - lastRef.current.ppm) / Math.max(0.001, lastRef.current.ppm) > 0.05
    ) {
      lastRef.current = { az: azDeg, ppm, t: now };
      onTelemetry({ azimuthDeg: azDeg, pxPerMeter: ppm });
    }
  });

  return null;
}

function valueToRampColor(val, minVal, maxVal, colorBy) {
  const span = maxVal - minVal || 1;
  const t = Math.max(0, Math.min(1, ((val ?? minVal) - minVal) / span));
  if (colorBy === 'ash') {
    return new THREE.Color().setHSL((1 - t) * 0.36, 0.72, 0.48);
  }
  if (colorBy === 'cv') {
    return new THREE.Color().setHSL(t * 0.33, 0.75, 0.46);
  }
  return new THREE.Color().setHSL(0.58 - t * 0.48, 0.55, 0.46);
}

function InstancedBlockModel({
  blocks,
  blockSize,
  origin,
  colorBy,
  opacity,
  wireframe,
  clippingPlanes,
  onSelect,
}) {
  const meshRef = useRef(null);

  const stats = useMemo(() => {
    const vals = (blocks || []).map((b) => b.value).filter((v) => typeof v === 'number');
    return {
      min: vals.length ? Math.min(...vals) : 0,
      max: vals.length ? Math.max(...vals) : 100,
    };
  }, [blocks]);

  useEffect(() => {
    const mesh = meshRef.current;
    if (!mesh || !blocks || blocks.length === 0) return;
    const dummy = new THREE.Object3D();
    const sx = blockSize?.x || 10;
    const sy = blockSize?.y || 10;
    const sz = blockSize?.z || 5;

    blocks.forEach((b, idx) => {
      const [lx, ly, lz] = worldToScene([b.x, b.y, b.z], origin);
      dummy.position.set(lx, ly, lz);
      dummy.scale.set(sx * 0.96, sz * 0.96, sy * 0.96);
      dummy.updateMatrix();
      mesh.setMatrixAt(idx, dummy.matrix);
      mesh.setColorAt(idx, valueToRampColor(b.value, stats.min, stats.max, colorBy));
    });
    mesh.instanceMatrix.needsUpdate = true;
    if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true;
  }, [blocks, blockSize, origin, stats.min, stats.max, colorBy]);

  if (!blocks || blocks.length === 0) return null;

  return (
    <instancedMesh
      ref={meshRef}
      args={[null, null, blocks.length]}
      onClick={(e) => {
        e.stopPropagation();
        const b = blocks[e.instanceId];
        if (!b) return;
        onSelect({
          type: 'Block Model Cell',
          id: b.block_id,
          label: `Block (${b.i}, ${b.j}, ${b.k})`,
          data: {
            easting_x: b.x,
            northing_y: b.y,
            elevation_z: b.z,
            estimated_value: b.value,
            kriging_variance: b.variance,
            mineable: b.is_mineable,
          },
        });
      }}
    >
      <boxGeometry args={[1, 1, 1]} />
      <meshStandardMaterial
        wireframe={wireframe}
        transparent={opacity < 1}
        opacity={opacity}
        roughness={0.6}
        clippingPlanes={clippingPlanes}
      />
    </instancedMesh>
  );
}

const SEAM_SURF_COLORS = {
  ANDERSON: '#f59e0b',
  'DIETZ 2': '#fb923c',
  'DIETZ 3': '#ef4444',
  CANYON: '#ec4899',
  'LOWER CANYON': '#a855f7',
  SMITH: '#38bdf8',
};

function TinSurfaceMesh({
  surface,
  origin,
  wireframe,
  opacity,
  drapedTexture,
  drapedBounds,
  clippingPlanes,
  onSelect,
  onSceneClick,
  onHover,
}) {
  const sType = surface?.surface_type || 'terrain';
  const useDraped = sType === 'terrain' && Boolean(drapedTexture) && Array.isArray(drapedBounds) && drapedBounds.length >= 4;

  const geometry = useMemo(() => {
    const verts = surface?.vertices || [];
    const tris = surface?.triangles || [];
    if (verts.length < 3 || tris.length < 1) return null;

    let minZ = Infinity;
    let maxZ = -Infinity;
    for (let i = 0; i < verts.length; i++) {
      const z = Number(verts[i][2] ?? 0);
      if (z < minZ) minZ = z;
      if (z > maxZ) maxZ = z;
    }
    const zSpan = maxZ - minZ || 1;

    const positions = new Float32Array(verts.length * 3);
    const colors = new Float32Array(verts.length * 3);
    const uvs = new Float32Array(verts.length * 2);
    const tmpCol = new THREE.Color();

    const bx0 = drapedBounds?.[0] ?? 0;
    const by0 = drapedBounds?.[1] ?? 0;
    const bw = Math.max(1, (drapedBounds?.[2] ?? 1) - bx0);
    const bh = Math.max(1, (drapedBounds?.[3] ?? 1) - by0);

    const seamKey = String(surface.seam_name || '').toUpperCase();
    const baseSeamCol = SEAM_SURF_COLORS[seamKey] ? new THREE.Color(SEAM_SURF_COLORS[seamKey]) : null;

    for (let i = 0; i < verts.length; i++) {
      const vx = verts[i][0];
      const vy = verts[i][1];
      const [lx, ly, lz] = worldToScene(verts[i], origin);
      positions[i * 3] = lx;
      positions[i * 3 + 1] = ly;
      positions[i * 3 + 2] = lz;

      // Three.js Plane/Image texture V runs bottom-to-top in UV space
      uvs[i * 2] = Math.max(0, Math.min(1, (vx - bx0) / bw));
      uvs[i * 2 + 1] = Math.max(0, Math.min(1, (vy - by0) / bh));

      const t = Math.max(0, Math.min(1, ((verts[i][2] ?? minZ) - minZ) / zSpan));
      if (sType === 'pit_design') {
        tmpCol.setHSL(0.54, 0.72, 0.34 + t * 0.25);
      } else if (sType === 'seam_roof' || sType === 'seam_floor') {
        if (baseSeamCol) {
          tmpCol.copy(baseSeamCol).offsetHSL(0, 0, (t - 0.5) * 0.14);
        } else {
          tmpCol.setHSL(0.09 + t * 0.04, 0.78, 0.38 + t * 0.2);
        }
      } else if (sType === 'dump_design') {
        tmpCol.setHSL(0.75, 0.45, 0.36 + t * 0.2);
      } else {
        tmpCol.setHSL(0.28 - t * 0.16, 0.28 + t * 0.12, 0.28 + t * 0.26);
      }
      colors[i * 3] = tmpCol.r;
      colors[i * 3 + 1] = tmpCol.g;
      colors[i * 3 + 2] = tmpCol.b;
    }

    const indices = new Uint32Array(tris.length * 3);
    for (let i = 0; i < tris.length; i++) {
      indices[i * 3] = tris[i][0];
      indices[i * 3 + 1] = tris[i][1];
      indices[i * 3 + 2] = tris[i][2];
    }

    const geom = new THREE.BufferGeometry();
    geom.setAttribute('position', new THREE.BufferAttribute(positions, 3));
    geom.setAttribute('color', new THREE.BufferAttribute(colors, 3));
    geom.setAttribute('uv', new THREE.BufferAttribute(uvs, 2));
    geom.setIndex(new THREE.BufferAttribute(indices, 1));
    geom.computeVertexNormals();
    return geom;
  }, [surface, origin, sType, drapedBounds]);

  useEffect(() => {
    return () => {
      geometry?.dispose();
    };
  }, [geometry]);

  if (!geometry) return null;

  const isSeam = sType === 'seam_roof' || sType === 'seam_floor';
  const effectiveOpacity = isSeam ? Math.min(opacity, 0.58) : opacity;

  return (
    <mesh
      geometry={geometry}
      onPointerMove={(e) => {
        if (onHover) onHover(e.point);
      }}
      onClick={(e) => {
        e.stopPropagation();
        if (onSceneClick && onSceneClick(e.point)) return;
        onSelect({
          type: 'TIN Surface',
          id: surface.surface_id,
          label: surface.name,
          data: {
            surface_type: surface.surface_type,
            seam_name: surface.seam_name,
            vertices: surface.vertex_count,
            triangles: surface.triangle_count,
            area_m2: surface.area_m2,
          },
        });
      }}
    >
      <meshStandardMaterial
        color="#ffffff"
        map={useDraped ? drapedTexture : null}
        vertexColors={!useDraped}
        wireframe={wireframe}
        transparent={effectiveOpacity < 1}
        opacity={effectiveOpacity}
        side={THREE.DoubleSide}
        roughness={0.84}
        clippingPlanes={clippingPlanes}
      />
    </mesh>
  );
}

function AerialRasterFallbackMesh({ raster, origin, terrainZ, opacity, onHover, onSceneClick }) {
  const [texture, setTexture] = useState(null);

  useEffect(() => {
    let active = true;
    let objUrl = null;
    const token = typeof window !== 'undefined' ? localStorage.getItem('token') : null;
    fetch(rasterAPI.imageUrl(raster.raster_id), {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    })
      .then((res) => (res.ok ? res.blob() : null))
      .then((blob) => {
        if (!active || !blob) return;
        objUrl = URL.createObjectURL(blob);
        new THREE.TextureLoader().load(objUrl, (tex) => {
          if (!active) {
            tex.dispose();
            return;
          }
          tex.colorSpace = THREE.SRGBColorSpace;
          setTexture(tex);
        });
      })
      .catch(() => {});

    return () => {
      active = false;
      if (objUrl) URL.revokeObjectURL(objUrl);
    };
  }, [raster.raster_id]);

  if (!texture || !Array.isArray(raster.bounds) || raster.bounds.length < 4) return null;
  const [minX, minY, maxX, maxY] = raster.bounds;
  const w = Math.max(1, maxX - minX);
  const h = Math.max(1, maxY - minY);
  const cx = 0.5 * (minX + maxX) - origin.x;
  const cz = 0.5 * (minY + maxY) - origin.y;
  const yLocal = Number.isFinite(terrainZ) ? terrainZ - origin.z : 0;

  return (
    <mesh
      rotation={[-Math.PI / 2, 0, 0]}
      position={[cx, yLocal, cz]}
      onPointerMove={(e) => onHover && onHover(e.point)}
      onClick={(e) => {
        e.stopPropagation();
        if (onSceneClick) onSceneClick(e.point);
      }}
    >
      <planeGeometry args={[w, h]} />
      <meshBasicMaterial map={texture} transparent opacity={opacity} depthWrite={false} side={THREE.DoubleSide} />
    </mesh>
  );
}

function ContourLines3D({ activeContours, origin, visible = true }) {
  const lineObjs = useMemo(() => {
    if (!visible || !activeContours?.contours?.length) return [];
    return activeContours.contours.map((c) => {
      const pts = (c.points || []).map((p) => new THREE.Vector3(...worldToScene(p, origin)));
      const geometry = new THREE.BufferGeometry().setFromPoints(pts);
      const material = new THREE.LineBasicMaterial({
        color: c.is_major ? '#facc15' : '#cbd5e1',
        transparent: true,
        opacity: c.is_major ? 0.92 : 0.45,
      });
      return { line: new THREE.Line(geometry, material), geometry, material };
    });
  }, [visible, activeContours, origin]);

  useEffect(() => {
    return () => {
      lineObjs.forEach((o) => {
        o.geometry?.dispose();
        o.material?.dispose();
      });
    };
  }, [lineObjs]);

  if (lineObjs.length === 0) return null;
  return (
    <group>
      {lineObjs.map((o, idx) => (
        <primitive key={idx} object={o.line} />
      ))}
    </group>
  );
}

function MiningBlockMesh({
  area,
  idx,
  origin,
  selected,
  playbackState,
  wireframe,
  opacity,
  clippingPlanes,
  onSelect,
  onHoverPoint,
}) {
  const geom = area.geometry || {};
  const poly = Array.isArray(geom.polygon) && geom.polygon.length >= 3 ? geom.polygon : null;
  const pos = Array.isArray(geom.position)
    ? geom.position
    : [(idx % 4) * 26 - 39, 0, Math.floor(idx / 4) * 26 - 26];
  const extrudeDepth = Array.isArray(geom.size) && typeof geom.size[1] === 'number' ? geom.size[1] : 8;
  const size = useMemo(() => (Array.isArray(geom.size) ? geom.size : [22, 8, 22]), [geom.size]);
  const elev = typeof area.elevation_rl === 'number' ? area.elevation_rl : pos[1];

  const extrudeGeom = useMemo(() => {
    if (!poly) return null;
    const shape = new THREE.Shape();
    poly.forEach((pt, k) => {
      const lx = pt[0] - origin.x;
      const lz = -(pt[1] - origin.y);
      if (k === 0) shape.moveTo(lx, lz);
      else shape.lineTo(lx, lz);
    });
    shape.closePath();
    const g = new THREE.ExtrudeGeometry(shape, { depth: extrudeDepth, bevelEnabled: false });
    g.rotateX(-Math.PI / 2);
    return g;
  }, [poly, origin.x, origin.y, extrudeDepth]);

  useEffect(() => {
    return () => {
      extrudeGeom?.dispose();
    };
  }, [extrudeGeom]);

  const isCoalBlock =
    /seam|coal|anderson|dietz|canyon|smith|roland/i.test(area.name || '') ||
    /seam|coal|anderson|dietz|canyon|smith|roland/i.test(area.bench_level || '') ||
    (Array.isArray(area.slice_states) &&
      area.slice_states.some((s) => /coal/i.test(s?.material || '') || s?.is_coal));

  const meshColor = selected
    ? '#0a84ff'
    : playbackState === 'active'
      ? '#30d158'
      : playbackState === 'mined'
        ? '#475569'
        : area.is_locked
          ? '#6e7482'
          : isCoalBlock
            ? '#1e293b'
            : '#a1887f';

  const effectiveOpacity = playbackState === 'mined' ? opacity * 0.25 : opacity;
  const botLocalY = (typeof geom.bottom_rl === 'number' ? geom.bottom_rl : elev - size[1] * 0.5) - origin.z;

  const commonHandlers = {
    onClick: (e) => {
      e.stopPropagation();
      onSelect({
        type: 'Mining Block',
        id: area.area_id,
        label: area.name,
        data: {
          bench_level: area.bench_level,
          elevation_rl: area.elevation_rl,
          area_m2: geom.area_m2,
          volume_bcm: geom.volume_bcm,
          slices: area.slice_count,
          priority: area.priority,
          locked: area.is_locked,
        },
      });
    },
    onPointerMove: (e) => {
      e.stopPropagation();
      if (onHoverPoint) onHoverPoint(e.point);
    },
  };

  if (extrudeGeom) {
    return (
      <mesh geometry={extrudeGeom} position={[0, botLocalY, 0]} {...commonHandlers}>
        <meshStandardMaterial
          color={meshColor}
          wireframe={wireframe}
          transparent={effectiveOpacity < 1}
          opacity={effectiveOpacity}
          roughness={0.65}
          metalness={0.1}
          clippingPlanes={clippingPlanes}
        />
      </mesh>
    );
  }

  const worldNorthing = Math.abs(pos[1]) > 10000 ? pos[1] : pos[2];
  return (
    <mesh position={[pos[0] - origin.x, elev - origin.z, worldNorthing - origin.y]} {...commonHandlers}>
      <boxGeometry args={[size[0], size[1], size[2]]} />
      <meshStandardMaterial
        color={meshColor}
        wireframe={wireframe}
        transparent={effectiveOpacity < 1}
        opacity={effectiveOpacity}
        roughness={0.65}
        metalness={0.1}
        clippingPlanes={clippingPlanes}
      />
    </mesh>
  );
}

function StockpileMesh({ pile, idx, origin, sceneRadius = 120, selected, wireframe, opacity, onSelect }) {
  const geomPos = pile.location_geometry?.position;
  const scale = Math.max(1, Math.min(3.2, sceneRadius / 550));
  const [x, y, z] =
    Array.isArray(geomPos) && geomPos.length >= 2
      ? worldToScene([geomPos[0], geomPos[1], geomPos[2] ?? origin.z + 5], origin)
      : [-(sceneRadius * 0.42) + idx * 42 * scale, 4 * scale, sceneRadius * 0.35];
  return (
    <mesh
      position={[x, y, z]}
      onClick={(e) => {
        e.stopPropagation();
        onSelect({
          type: 'Stockpile',
          id: pile.node_id || pile.config_id || String(idx),
          label: pile.name || `Stockpile ${idx + 1}`,
          data: {
            capacity_tonnes: pile.capacity_tonnes,
            current_tonnes: pile.current_tonnes,
            reclaim_method: pile.reclaim_method,
          },
        });
      }}
    >
      <coneGeometry args={[14 * scale, 10 * scale, 16]} />
      <meshStandardMaterial color={selected ? '#0a84ff' : '#ff9f0a'} wireframe={wireframe} transparent={opacity < 1} opacity={opacity} roughness={0.8} />
    </mesh>
  );
}

function CadStringLines({ cadStrings, origin, visible, opacity, selectedId, onSelect }) {
  const lines = useMemo(() => {
    if (!visible || !Array.isArray(cadStrings)) return [];
    return cadStrings
      .filter((s) => {
        const verts = s.vertices || s.vertex_data;
        return Array.isArray(verts) && verts.length >= 2;
      })
      .map((s) => {
        const verts = s.vertices || s.vertex_data;
        const pts = verts.map((v) => new THREE.Vector3(...worldToScene(v, origin)));
        if (s.is_closed && verts.length >= 3) {
          pts.push(new THREE.Vector3(...worldToScene(verts[0], origin)));
        }
        const geometry = new THREE.BufferGeometry().setFromPoints(pts);
        const isSel = s.string_id === selectedId;
        const material = new THREE.LineBasicMaterial({
          color: isSel ? '#facc15' : s.color || '#38bdf8',
          transparent: opacity < 1,
          opacity,
        });
        return {
          id: s.string_id,
          name: s.name,
          string_type: s.string_type,
          vertex_count: verts.length,
          line: new THREE.Line(geometry, material),
          geometry,
          material,
        };
      });
  }, [visible, cadStrings, origin, opacity, selectedId]);

  useEffect(() => {
    return () => {
      lines.forEach((l) => {
        l.geometry?.dispose();
        l.material?.dispose();
      });
    };
  }, [lines]);

  return (
    <group>
      {lines.map((item) => (
        <primitive
          key={item.id}
          object={item.line}
          onClick={(e) => {
            e.stopPropagation();
            onSelect({
              type: 'CAD String',
              id: item.id,
              label: item.name,
              data: { string_type: item.string_type, vertices: item.vertex_count },
            });
          }}
        />
      ))}
    </group>
  );
}

function DraftStringOverlay({ points, closed, origin, snapIndicator }) {
  const lineObj = useMemo(() => {
    if (!points || points.length < 2) return null;
    const pts = points.map((p) => new THREE.Vector3(...worldToScene(p, origin)));
    if (closed && points.length >= 3) pts.push(pts[0].clone());
    const geom = new THREE.BufferGeometry().setFromPoints(pts);
    const mat = new THREE.LineBasicMaterial({ color: '#0a84ff' });
    return { line: new THREE.Line(geom, mat), geom, mat };
  }, [points, closed, origin]);

  useEffect(() => {
    return () => {
      lineObj?.geom?.dispose();
      lineObj?.mat?.dispose();
    };
  }, [lineObj]);

  return (
    <group>
      {(points || []).map((pt, idx) => (
        <mesh key={idx} position={worldToScene(pt, origin)}>
          <sphereGeometry args={[2.5, 12, 12]} />
          <meshStandardMaterial color="#0a84ff" />
        </mesh>
      ))}
      {lineObj && <primitive object={lineObj.line} />}
      {snapIndicator?.snapped && snapIndicator?.point && (
        <mesh position={worldToScene(snapIndicator.point, origin)}>
          <octahedronGeometry args={[3.5, 0]} />
          <meshStandardMaterial color="#30d158" emissive="#30d158" emissiveIntensity={0.6} />
        </mesh>
      )}
    </group>
  );
}

function MeasureLineOverlay({ points, origin }) {
  const lineObj = useMemo(() => {
    if (!points || points.length < 2) return null;
    const p0 = new THREE.Vector3(...worldToScene(points[0], origin));
    const p1 = new THREE.Vector3(...worldToScene(points[1], origin));
    const geom = new THREE.BufferGeometry().setFromPoints([p0, p1]);
    const mat = new THREE.LineBasicMaterial({ color: '#ff9f0a' });
    return { line: new THREE.Line(geom, mat), geom, mat };
  }, [points, origin]);

  useEffect(() => {
    return () => {
      lineObj?.geom?.dispose();
      lineObj?.mat?.dispose();
    };
  }, [lineObj]);

  return (
    <group>
      {points.map((pt, i) => (
        <mesh key={i} position={worldToScene(pt, origin)}>
          <sphereGeometry args={[3.0, 12, 12]} />
          <meshStandardMaterial color="#ff9f0a" />
        </mesh>
      ))}
      {lineObj && <primitive object={lineObj.line} />}
    </group>
  );
}

export default function Viewport3DPanel() {
  const { currentSiteId } = useSite();
  const { showToast } = useToast();
  const controlsRef = useRef(null);

  const layers = useWorkspaceStore((s) => s.layers);
  const cadTool = useWorkspaceStore((s) => s.cadTool);
  const snapMode = useWorkspaceStore((s) => s.snapMode);
  const displayMode = useWorkspaceStore((s) => s.displayMode);
  const colorBy = useWorkspaceStore((s) => s.colorBy);
  const cameraPreset = useWorkspaceStore((s) => s.cameraPreset);
  const setCameraPreset = useWorkspaceStore((s) => s.setCameraPreset);
  const verticalExaggeration = useWorkspaceStore((s) => s.verticalExaggeration);
  const setVerticalExaggeration = useWorkspaceStore((s) => s.setVerticalExaggeration);
  const showCoordinateGrid = useWorkspaceStore((s) => s.showCoordinateGrid);
  const toggleCoordinateGrid = useWorkspaceStore((s) => s.toggleCoordinateGrid);
  const showBoreholeLabels = useWorkspaceStore((s) => s.showBoreholeLabels);
  const toggleBoreholeLabels = useWorkspaceStore((s) => s.toggleBoreholeLabels);
  const showContours = useWorkspaceStore((s) => s.showContours);
  const activeContours = useWorkspaceStore((s) => s.activeContours);
  const clippingBox = useWorkspaceStore((s) => s.clippingBox);
  const setClippingBox = useWorkspaceStore((s) => s.setClippingBox);
  const setInspectedBoreholeId = useWorkspaceStore((s) => s.setInspectedBoreholeId);
  const setCursorCoords = useWorkspaceStore((s) => s.setCursorCoords);
  const worldOrigin = useWorkspaceStore((s) => s.worldOrigin);
  const setWorldOrigin = useWorkspaceStore((s) => s.setWorldOrigin);
  const setSectionLine = useWorkspaceStore((s) => s.setSectionLine);
  const measurePoints = useWorkspaceStore((s) => s.measurePoints);
  const addMeasurePoint = useWorkspaceStore((s) => s.addMeasurePoint);
  const clearMeasurePoints = useWorkspaceStore((s) => s.clearMeasurePoints);
  const draftStringPoints = useWorkspaceStore((s) => s.draftStringPoints);
  const draftStringType = useWorkspaceStore((s) => s.draftStringType);
  const draftClosed = useWorkspaceStore((s) => s.draftClosed);
  const addDraftPoint = useWorkspaceStore((s) => s.addDraftPoint);
  const clearDraftPoints = useWorkspaceStore((s) => s.clearDraftPoints);
  const snapIndicator = useWorkspaceStore((s) => s.snapIndicator);
  const setSnapIndicator = useWorkspaceStore((s) => s.setSnapIndicator);
  const selectedEntity = useWorkspaceStore((s) => s.selectedEntity);
  const setSelectedEntity = useWorkspaceStore((s) => s.setSelectedEntity);
  const sceneRevision = useWorkspaceStore((s) => s.sceneRevision);
  const bumpSceneRevision = useWorkspaceStore((s) => s.bumpSceneRevision);
  const activeScheduleVersionId = useWorkspaceStore((s) => s.activeScheduleVersionId);
  const activePeriodIndex = useWorkspaceStore((s) => s.activePeriodIndex);
  const setActivePeriodIndex = useWorkspaceStore((s) => s.setActivePeriodIndex);
  const isPlaying = useWorkspaceStore((s) => s.isPlaying);
  const setIsPlaying = useWorkspaceStore((s) => s.setIsPlaying);

  const [sceneData, setSceneData] = useState({
    areas: [],
    boreholePack: null,
    surfaces: [],
    rasters: [],
    stockpiles: [],
    cadStrings: [],
    blocks: [],
    blockModels: [],
    blockSize: { x: 10, y: 10, z: 5 },
    scheduledAreaPeriod: {},
  });
  const [loading, setLoading] = useState(false);
  const [drapedState, setDrapedState] = useState({ rasterId: null, texture: null });
  const [hudTelemetry, setHudTelemetry] = useState({ azimuthDeg: 45, pxPerMeter: 0.08 });

  // Slice Bench & Pit Design HUD state
  const [selectedStringId, setSelectedStringId] = useState('');
  const [stripWidth, setStripWidth] = useState(200);
  const [blockLength, setBlockLength] = useState(300);
  const [topRL, setTopRL] = useState(1120);
  const [bottomRL, setBottomRL] = useState(1095);
  const [numBenches, setNumBenches] = useState(4);
  const [batterDeg, setBatterDeg] = useState(65);
  const [bermWidth, setBermWidth] = useState(8);
  const [sectionClicks, setSectionClicks] = useState([]);
  const [fitSignal, setFitSignal] = useState(0);

  useEffect(() => {
    if (!currentSiteId) return undefined;
    let cancelled = false;
    Promise.resolve().then(() => {
      if (!cancelled) setLoading(true);
    });
    Promise.allSettled([
      configAPI.getActivityAreas(currentSiteId),
      boreholeAPI.getScenePack(currentSiteId),
      surfaceAPI.listBySite(currentSiteId),
      rasterAPI.listBySite(currentSiteId),
      stockpileAPI.list(currentSiteId),
      cadStringAPI.listBySite(currentSiteId),
      blockModelAPI.listBySite(currentSiteId),
      calendarAPI.getCalendars(currentSiteId),
      activeScheduleVersionId ? scheduleAPI.getTasks(activeScheduleVersionId) : Promise.resolve([]),
    ])
      .then(async ([areasRes, packRes, surfRes, rasRes, spRes, strRes, bmRes, calRes, tasksRes]) => {
        if (cancelled) return;
        const surfList = surfRes.status === 'fulfilled' && Array.isArray(surfRes.value) ? surfRes.value : [];
        const detailedSurfaces = await Promise.all(
          surfList.slice(0, 18).map((s) => surfaceAPI.get(s.surface_id).catch(() => null))
        );

        const bmList = bmRes.status === 'fulfilled' && Array.isArray(bmRes.value) ? bmRes.value : [];
        let blocks = [];
        let blockSize = { x: 10, y: 10, z: 5 };
        if (bmList.length > 0) {
          blockSize = bmList[0].block_size || blockSize;
          blocks = await blockModelAPI.getVisualization(bmList[0].model_id).catch(() => []);
        }

        const cals = calRes.status === 'fulfilled' && Array.isArray(calRes.value) ? calRes.value : [];
        const periodIdxMap = {};
        if (cals.length > 0) {
          const perList = await calendarAPI.getPeriods(cals[0].calendar_id).catch(() => []);
          if (Array.isArray(perList)) {
            perList.forEach((p, i) => {
              periodIdxMap[p.period_id] = i;
            });
          }
        }
        const scheduledAreaPeriod = {};
        const taskList = tasksRes.status === 'fulfilled' && Array.isArray(tasksRes.value) ? tasksRes.value : [];
        for (const t of taskList) {
          if (!t.activity_area_id || !t.period_id) continue;
          const pIdx = periodIdxMap[t.period_id];
          if (pIdx === undefined) continue;
          if (!scheduledAreaPeriod[t.activity_area_id]) {
            scheduledAreaPeriod[t.activity_area_id] = new Set();
          }
          scheduledAreaPeriod[t.activity_area_id].add(pIdx);
        }

        const nextData = {
          areas: areasRes.status === 'fulfilled' && Array.isArray(areasRes.value) ? areasRes.value : [],
          boreholePack: packRes.status === 'fulfilled' ? packRes.value : null,
          surfaces: detailedSurfaces.filter(Boolean),
          rasters: rasRes.status === 'fulfilled' && Array.isArray(rasRes.value) ? rasRes.value : [],
          stockpiles: spRes.status === 'fulfilled' && Array.isArray(spRes.value) ? spRes.value : [],
          cadStrings: strRes.status === 'fulfilled' && Array.isArray(strRes.value) ? strRes.value : [],
          blocks: Array.isArray(blocks) ? blocks : [],
          blockModels: bmList,
          blockSize,
          scheduledAreaPeriod,
        };
        if (cancelled) return;
        const origin = computeWorldOrigin(nextData);
        setWorldOrigin(origin);
        setSceneData(nextData);

        // Initialize 2D Section Line to actual site UTM corridor when missing
        const b = nextData.boreholePack?.bounds;
        if (b && b.max_e > b.min_e && !useWorkspaceStore.getState().sectionLine) {
          const midN = 0.5 * (b.min_n + b.max_n);
          setSectionLine({
            start: [b.min_e + (b.max_e - b.min_e) * 0.1, midN],
            end: [b.max_e - (b.max_e - b.min_e) * 0.1, midN],
            swathWidth: 250,
          });
        }

        if (nextData.cadStrings.length > 0) {
          setSelectedStringId((prev) =>
            nextData.cadStrings.some((s) => s.string_id === prev)
              ? prev
              : nextData.cadStrings[0].string_id
          );
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [currentSiteId, sceneRevision, activeScheduleVersionId, setWorldOrigin, setSectionLine]);

  // Load primary aerial raster texture once to drape onto the 3D Topography TIN
  const primaryRaster = sceneData.rasters?.[0] || null;
  const drapedTexture =
    primaryRaster?.raster_id && drapedState.rasterId === primaryRaster.raster_id
      ? drapedState.texture
      : null;

  useEffect(() => {
    const rid = primaryRaster?.raster_id;
    if (!rid) return undefined;
    let active = true;
    let objUrl = null;
    let loadedTex = null;
    const token = typeof window !== 'undefined' ? localStorage.getItem('token') : null;
    fetch(rasterAPI.imageUrl(rid), {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    })
      .then((res) => (res.ok ? res.blob() : null))
      .then((blob) => {
        if (!active || !blob) return;
        objUrl = URL.createObjectURL(blob);
        new THREE.TextureLoader().load(objUrl, (tex) => {
          if (!active) {
            tex.dispose();
            return;
          }
          tex.colorSpace = THREE.SRGBColorSpace;
          loadedTex = tex;
          setDrapedState({ rasterId: rid, texture: tex });
        });
      })
      .catch(() => {});

    return () => {
      active = false;
      if (loadedTex) loadedTex.dispose();
      if (objUrl) URL.revokeObjectURL(objUrl);
    };
  }, [primaryRaster?.raster_id]);

  const activeSceneData = useMemo(
    () =>
      currentSiteId
        ? sceneData
        : {
            areas: [],
            boreholePack: null,
            surfaces: [],
            rasters: [],
            stockpiles: [],
            cadStrings: [],
            blocks: [],
            blockModels: [],
            blockSize: { x: 10, y: 10, z: 5 },
            scheduledAreaPeriod: {},
          },
    [currentSiteId, sceneData]
  );

  const hasTerrainSurface = useMemo(
    () => activeSceneData.surfaces.some((s) => (s.surface_type || 'terrain') === 'terrain'),
    [activeSceneData.surfaces]
  );

  const sceneBounds = useMemo(() => {
    const bp = activeSceneData.boreholePack?.bounds;
    if (bp && bp.max_e > bp.min_e) return bp;
    let min_e = Infinity;
    let max_e = -Infinity;
    let min_n = Infinity;
    let max_n = -Infinity;
    let min_rl = Infinity;
    let max_rl = -Infinity;
    for (const s of activeSceneData.surfaces || []) {
      for (const v of s.vertices || []) {
        if (v[0] < min_e) min_e = v[0];
        if (v[0] > max_e) max_e = v[0];
        if (v[1] < min_n) min_n = v[1];
        if (v[1] > max_n) max_n = v[1];
        if (v[2] < min_rl) min_rl = v[2];
        if (v[2] > max_rl) max_rl = v[2];
      }
    }
    if (Number.isFinite(min_e)) return { min_e, max_e, min_n, max_n, min_rl, max_rl };
    return {
      min_e: worldOrigin.x - 300,
      max_e: worldOrigin.x + 300,
      min_n: worldOrigin.y - 300,
      max_n: worldOrigin.y + 300,
      min_rl: worldOrigin.z - 60,
      max_rl: worldOrigin.z + 60,
    };
  }, [activeSceneData.boreholePack?.bounds, activeSceneData.surfaces, worldOrigin]);

  const terrainElevRange = useMemo(() => {
    let min_rl = Infinity;
    let max_rl = -Infinity;
    for (const s of activeSceneData.surfaces || []) {
      if ((s.surface_type || 'terrain') !== 'terrain') continue;
      for (const v of s.vertices || []) {
        if (v[2] < min_rl) min_rl = v[2];
        if (v[2] > max_rl) max_rl = v[2];
      }
    }
    if (Number.isFinite(min_rl) && Number.isFinite(max_rl)) {
      return { min_rl, max_rl };
    }
    return sceneBounds;
  }, [activeSceneData.surfaces, sceneBounds]);

  const snapTargets = useMemo(() => {
    const vertices = [];
    const segments = [];
    const pack = activeSceneData.boreholePack;
    if (pack?.collars_xyz) {
      for (let i = 0; i < pack.count; i++) {
        vertices.push({
          x: pack.collars_xyz[i * 3],
          y: pack.collars_xyz[i * 3 + 1],
          z: pack.collars_xyz[i * 3 + 2],
        });
      }
    }
    for (const s of activeSceneData.cadStrings || []) {
      const verts = s.vertices || s.vertex_data || [];
      for (let k = 0; k < verts.length; k++) {
        const pt = { x: verts[k][0], y: verts[k][1], z: verts[k][2] || 0 };
        vertices.push(pt);
        if (k + 1 < verts.length) {
          segments.push([pt, { x: verts[k + 1][0], y: verts[k + 1][1], z: verts[k + 1][2] || 0 }]);
        }
      }
    }
    return { vertices, segments };
  }, [activeSceneData]);

  const sceneRadius = useMemo(
    () => computeSceneRadius(activeSceneData, worldOrigin),
    [activeSceneData, worldOrigin]
  );

  // Live 3D Section Clipping Planes (parallel corridor slice in E-W, N-S, or Bench RL)
  const clippingPlanes = useMemo(() => {
    if (!clippingBox?.enabled) return null;
    const pct = Math.max(0.05, Math.min(0.95, (clippingBox.positionPct ?? 50) / 100));
    const halfThick = Math.max(20, (clippingBox.thicknessM ?? 250) * 0.5);
    if (clippingBox.mode === 'ns') {
      const spanE = Math.max(100, sceneBounds.max_e - sceneBounds.min_e);
      const centerE = sceneBounds.min_e + pct * spanE - worldOrigin.x;
      return [
        new THREE.Plane(new THREE.Vector3(1, 0, 0), -(centerE - halfThick)),
        new THREE.Plane(new THREE.Vector3(-1, 0, 0), centerE + halfThick),
      ];
    }
    if (clippingBox.mode === 'z') {
      const spanZ = Math.max(20, sceneBounds.max_rl - sceneBounds.min_rl);
      const cutY = (sceneBounds.min_rl + pct * spanZ - worldOrigin.z) * verticalExaggeration;
      return [new THREE.Plane(new THREE.Vector3(0, -1, 0), cutY)];
    }
    // Default E-W corridor across Northing
    const spanN = Math.max(100, sceneBounds.max_n - sceneBounds.min_n);
    const centerN = sceneBounds.min_n + pct * spanN - worldOrigin.y;
    return [
      new THREE.Plane(new THREE.Vector3(0, 0, 1), -(centerN - halfThick)),
      new THREE.Plane(new THREE.Vector3(0, 0, -1), centerN + halfThick),
    ];
  }, [clippingBox, sceneBounds, worldOrigin, verticalExaggeration]);

  useEffect(() => {
    if (!isPlaying) return undefined;
    const timer = setInterval(() => {
      setActivePeriodIndex((activePeriodIndex + 1) % 14);
    }, 1000);
    return () => clearInterval(timer);
  }, [isPlaying, activePeriodIndex, setActivePeriodIndex]);

  const handleCommitDraft = useCallback(async () => {
    if (!currentSiteId || draftStringPoints.length < 2) return;
    try {
      const st = await cadStringAPI.create({
        site_id: currentSiteId,
        name: `CAD_${draftStringType}_${activeSceneData.cadStrings.length + 1}`,
        vertices: draftStringPoints,
        string_type: draftStringType,
        is_closed: draftClosed && draftStringPoints.length >= 3,
      });
      clearDraftPoints();
      setSelectedStringId(st.string_id);
      bumpSceneRevision();
      showToast(`Saved "${st.name}" (${st.vertex_count} vertices)`, 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Failed to save CAD string', 'error');
    }
  }, [
    currentSiteId,
    draftStringPoints,
    draftStringType,
    draftClosed,
    activeSceneData.cadStrings.length,
    clearDraftPoints,
    bumpSceneRevision,
    showToast,
  ]);

  const unscaleScenePt = useCallback(
    (scenePt) => ({
      x: scenePt.x,
      y: scenePt.y / Math.max(1, verticalExaggeration),
      z: scenePt.z,
    }),
    [verticalExaggeration]
  );

  const handleScenePointerMove = (scenePt) => {
    const rawWorld = sceneToWorld(unscaleScenePt(scenePt), worldOrigin);
    const snapRes = findBestSnap(rawWorld, snapMode, snapTargets, 12.0);
    setCursorCoords(snapRes.point);
    setSnapIndicator(snapRes.snapped ? snapRes : null);
  };

  const handleScenePointClick = (scenePt) => {
    const rawWorld = sceneToWorld(unscaleScenePt(scenePt), worldOrigin);
    const snapRes = findBestSnap(rawWorld, snapMode, snapTargets, 12.0);
    const wp = snapRes.point;

    if (cadTool === 'draw-string') {
      addDraftPoint([wp.x, wp.y, wp.z]);
      return true;
    }
    if (cadTool === 'measure') {
      addMeasurePoint(wp);
      return true;
    }
    if (cadTool === 'section') {
      if (sectionClicks.length === 0) {
        setSectionClicks([[wp.x, wp.y]]);
      } else {
        setSectionLine({
          start: sectionClicks[0],
          end: [wp.x, wp.y],
          swathWidth: 250,
        });
        setSectionClicks([]);
        showToast('2D Cross-Section updated — open "2D Cross-Section" tab below', 'info');
      }
      return true;
    }
    return false;
  };

  const handleSyncSectionFromSlicer = () => {
    const pct = Math.max(0.05, Math.min(0.95, (clippingBox.positionPct ?? 50) / 100));
    if (clippingBox.mode === 'ns') {
      const e = sceneBounds.min_e + pct * (sceneBounds.max_e - sceneBounds.min_e);
      setSectionLine({ start: [e, sceneBounds.min_n], end: [e, sceneBounds.max_n], swathWidth: 250 });
    } else {
      const n = sceneBounds.min_n + pct * (sceneBounds.max_n - sceneBounds.min_n);
      setSectionLine({ start: [sceneBounds.min_e, n], end: [sceneBounds.max_e, n], swathWidth: 250 });
    }
    showToast('2D Cross-Section synced to 3D slicer plane', 'success');
  };

  const handleSlicePolygon = async () => {
    const strObj = activeSceneData.cadStrings.find((s) => s.string_id === selectedStringId);
    const verts = strObj?.vertices || strObj?.vertex_data;
    if (!currentSiteId || !verts || verts.length < 3) {
      showToast('Select a closed CAD boundary string with >= 3 vertices first', 'warning');
      return;
    }
    try {
      const res = await pitDesignAPI.sliceBlocks({
        site_id: currentSiteId,
        boundary_vertices: verts,
        strip_width_m: Number(stripWidth),
        block_length_m: Number(blockLength),
        top_rl: Number(topRL),
        bottom_rl: Number(bottomRL),
        block_model_id: activeSceneData.blockModels?.[0]?.model_id || null,
      });
      bumpSceneRevision();
      showToast(`Sliced ${res.blocks_created} blocks (${res.total_tonnes?.toLocaleString()} t)`, 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Slice Bench failed', 'error');
    }
  };

  const handleProjectPit = async () => {
    const strObj = activeSceneData.cadStrings.find((s) => s.string_id === selectedStringId);
    const verts = strObj?.vertices || strObj?.vertex_data;
    if (!currentSiteId || !verts || verts.length < 3) {
      showToast('Select a closed CAD toe polygon first', 'warning');
      return;
    }
    try {
      const res = await pitDesignAPI.projectPit({
        site_id: currentSiteId,
        base_vertices: verts,
        num_benches: Number(numBenches),
        bench_height_m: Math.max(1, Number(topRL) - Number(bottomRL)),
        batter_angle_deg: Number(batterDeg),
        berm_width_m: Number(bermWidth),
      });
      bumpSceneRevision();
      showToast(`Projected ${res.benches_projected}-bench pit shell (${res.triangle_count} tris)`, 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Pit shell projection failed', 'error');
    }
  };

  const wireframe = displayMode === 'wireframe';
  const bhCount = activeSceneData.boreholePack?.count || 0;
  const totalEntities =
    activeSceneData.areas.length +
    bhCount +
    activeSceneData.surfaces.length +
    activeSceneData.stockpiles.length +
    activeSceneData.cadStrings.length +
    activeSceneData.blocks.length;

  const measureStats = useMemo(() => {
    if (measurePoints.length !== 2) return null;
    return computeSegmentMetrics(measurePoints[0], measurePoints[1]);
  }, [measurePoints]);

  return (
    <div className="relative flex h-full w-full flex-col bg-[var(--viewport-bg)] overflow-hidden">
      {/* Top-Left ViewCube, Fit All & Engineering View Toggles */}
      <div className="pointer-events-auto absolute left-3 top-3 z-10 flex flex-wrap items-center gap-1 rounded-lg border border-[var(--border-strong)] bg-[var(--surface-1)]/90 backdrop-blur-md p-1 text-[11px] shadow-md">
        {['iso', 'plan', 'north', 'east'].map((p) => (
          <button
            key={p}
            type="button"
            onClick={() => setCameraPreset(p)}
            className={`rounded px-2 py-0.5 uppercase font-medium transition-colors ${
              cameraPreset === p
                ? 'bg-[var(--accent-primary)] text-white'
                : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
            }`}
          >
            {p}
          </button>
        ))}
        <button
          type="button"
          onClick={() => setFitSignal((s) => s + 1)}
          title="Fit all mine data in viewport"
          className="ml-0.5 inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-medium text-[var(--text-secondary)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
        >
          <Maximize2 className="h-3 w-3" /> Fit All
        </button>
        <div className="h-3.5 w-px bg-[var(--border-hairline)] mx-0.5" />
        <button
          type="button"
          onClick={toggleCoordinateGrid}
          title="Toggle 3D UTM Coordinate Grid Cage"
          className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-medium ${
            showCoordinateGrid
              ? 'bg-[var(--accent-primary)]/18 text-[var(--accent-primary)]'
              : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
          }`}
        >
          <Box className="h-3 w-3" /> Grid
        </button>
        <button
          type="button"
          onClick={toggleBoreholeLabels}
          title="Toggle Borehole Collar ID Labels"
          className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-medium ${
            showBoreholeLabels
              ? 'bg-[var(--accent-primary)]/18 text-[var(--accent-primary)]'
              : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
          }`}
        >
          <Tag className="h-3 w-3" /> IDs
        </button>
        <button
          type="button"
          onClick={() => setClippingBox({ enabled: !clippingBox?.enabled })}
          title="Toggle 3D Live Section Clipping Slicer"
          className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-medium ${
            clippingBox?.enabled
              ? 'bg-[var(--accent-primary)]/18 text-[var(--accent-primary)]'
              : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
          }`}
        >
          <SlidersHorizontal className="h-3 w-3" /> Slice
        </button>
        <button
          type="button"
          onClick={bumpSceneRevision}
          title="Refresh 3D spatial layers"
          className="rounded p-1 text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
        >
          <RefreshCw className={`h-3 w-3 ${loading ? 'animate-spin' : ''}`} />
        </button>
      </div>

      {/* Top-Right Scene Telemetry Pill */}
      <div className="pointer-events-none absolute right-3 top-3 z-10 rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-1)]/88 backdrop-blur-md px-2.5 py-1 text-[11px] text-[var(--text-secondary)] tabular-nums shadow">
        {currentSiteId
          ? `Blocks: ${activeSceneData.blocks.length} · Areas: ${activeSceneData.areas.length} · BH: ${bhCount} · Surfaces: ${activeSceneData.surfaces.length}`
          : 'No active site selected'}
      </div>

      {/* Interactive Section Plane Controls */}
      {cadTool === 'section' && (
        <div className="pointer-events-auto absolute left-3 top-12 z-10 flex items-center gap-2 rounded-lg border border-[var(--border-strong)] bg-[var(--surface-1)]/92 backdrop-blur-md px-3 py-1.5 text-[11px] shadow-md">
          <label className="flex items-center gap-1.5 font-medium">
            <input
              type="checkbox"
              checked={clippingBox.enabled}
              onChange={(e) => setClippingBox({ enabled: e.target.checked })}
              className="accent-[var(--accent-primary)]"
            />
            Section Slice
          </label>
          <span className="tabular-nums text-[var(--text-muted)]">
            {sectionClicks.length === 1 ? 'Click endpoint for 2D slice…' : 'Click 2 pts in 3D for 2D section'}
          </span>
        </div>
      )}

      {/* Interactive Slice Bench & Pit Projection HUD */}
      {cadTool === 'slice-bench' && (
        <div className="pointer-events-auto absolute left-3 top-12 z-10 flex flex-wrap items-center gap-2 rounded-lg border border-[var(--border-strong)] bg-[var(--surface-1)]/95 backdrop-blur-md px-3 py-2 text-[11px] shadow-xl max-w-2xl">
          <span className="font-semibold text-[var(--accent-primary)] flex items-center gap-1">
            <Scissors className="h-3.5 w-3.5" /> Slice Bench &amp; Pit Shell
          </span>
          <select
            aria-label="Target Boundary String"
            value={selectedStringId}
            onChange={(e) => setSelectedStringId(e.target.value)}
            className="h-6 rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-1.5"
          >
            {activeSceneData.cadStrings.length === 0 ? (
              <option value="">Draw/Import Polygon First</option>
            ) : (
              activeSceneData.cadStrings.map((s) => (
                <option key={s.string_id} value={s.string_id}>
                  {s.name} ({(s.vertices || s.vertex_data || []).length} pts)
                </option>
              ))
            )}
          </select>
          <label className="flex items-center gap-1">W:<input type="number" value={stripWidth} onChange={(e) => setStripWidth(e.target.value)} className="h-6 w-12 rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-1 tabular-nums" /></label>
          <label className="flex items-center gap-1">L:<input type="number" value={blockLength} onChange={(e) => setBlockLength(e.target.value)} className="h-6 w-12 rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-1 tabular-nums" /></label>
          <label className="flex items-center gap-1">Top:<input type="number" value={topRL} onChange={(e) => setTopRL(e.target.value)} className="h-6 w-12 rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-1 tabular-nums" /></label>
          <label className="flex items-center gap-1">Bot:<input type="number" value={bottomRL} onChange={(e) => setBottomRL(e.target.value)} className="h-6 w-12 rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-1 tabular-nums" /></label>
          <button type="button" onClick={handleSlicePolygon} className="inline-flex h-6 items-center gap-1 rounded bg-[var(--accent-primary)] px-2.5 font-medium text-white">
            Slice Blocks
          </button>
          <label className="flex items-center gap-1">Benches:<input type="number" value={numBenches} onChange={(e) => setNumBenches(e.target.value)} className="h-6 w-10 rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-1 tabular-nums" /></label>
          <label className="flex items-center gap-1">Batter°:<input type="number" value={batterDeg} onChange={(e) => setBatterDeg(e.target.value)} className="h-6 w-10 rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-1 tabular-nums" /></label>
          <label className="flex items-center gap-1">Berm:<input type="number" value={bermWidth} onChange={(e) => setBermWidth(e.target.value)} className="h-6 w-10 rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-1 tabular-nums" /></label>
          <button type="button" onClick={handleProjectPit} className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-strong)] bg-[var(--surface-2)] px-2 hover:bg-[var(--surface-3)]">
            <Layers className="h-3 w-3" /> Project Pit
          </button>
        </div>
      )}

      {/* Interactive Measure Tool HUD */}
      {cadTool === 'measure' && (
        <div className="pointer-events-auto absolute left-3 top-12 z-10 flex items-center gap-2 rounded-lg border border-[var(--border-strong)] bg-[var(--surface-1)]/92 backdrop-blur-md px-3 py-1.5 text-[11px] shadow-md tabular-nums">
          {measureStats ? (
            <>
              <span>
                3D: <strong>{measureStats.slope.toFixed(2)}m</strong> · Horiz:{' '}
                <strong>{measureStats.horiz.toFixed(2)}m</strong> · dZ:{' '}
                <strong>{measureStats.dz.toFixed(2)}m</strong> · Az:{' '}
                <strong>{measureStats.azimuthDeg.toFixed(1)}°</strong> · Grade:{' '}
                <strong>{measureStats.gradePct.toFixed(1)}%</strong>
              </span>
              <button type="button" onClick={clearMeasurePoints} className="text-[var(--text-muted)] hover:text-[var(--text-primary)]" aria-label="Clear measurement">
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </>
          ) : (
            <span className="text-[var(--text-secondary)]">
              Click 2 points in 3D space to measure ({measurePoints.length}/2)
            </span>
          )}
        </div>
      )}

      {/* Empty-Site Onboarding Overlay */}
      {!loading && currentSiteId && totalEntities === 0 && (
        <div className="pointer-events-none absolute inset-0 z-10 flex items-center justify-center">
          <div className="rounded-xl border border-[var(--border-strong)] bg-[var(--surface-1)]/90 backdrop-blur-md px-5 py-4 text-center max-w-sm shadow-lg">
            <div className="text-xs font-semibold text-[var(--text-primary)]">Empty Model Space</div>
            <p className="mt-1 text-[11px] text-[var(--text-secondary)] leading-relaxed">
              Use <strong>Import / Export</strong> in the top bar to load boreholes, DXF/Surpac strings, DTMs, and aerial imagery, or activate <strong>Draw String</strong> to sketch a pit boundary directly in 3D.
            </p>
          </div>
        </div>
      )}

      {/* 3D WebGL Canvas */}
      <div className="flex-1 min-h-0">
        <Canvas
          gl={{ localClippingEnabled: true }}
          camera={{ position: [1400, 1000, 1400], fov: 45, near: 1.0, far: 120000 }}
          onPointerMissed={() => setSelectedEntity(null)}
        >
          <CameraRig
            cameraPreset={cameraPreset}
            fitSignal={fitSignal}
            sceneRadius={sceneRadius}
            controlsRef={controlsRef}
          />
          <CameraTelemetryTracker controlsRef={controlsRef} onTelemetry={setHudTelemetry} />
          <ambientLight intensity={0.72} />
          <hemisphereLight args={['#f8fafc', '#1e293b', 0.68]} />
          <directionalLight
            position={[Math.max(500, sceneRadius * 1.2), Math.max(800, sceneRadius * 1.6), Math.max(400, sceneRadius * 0.8)]}
            intensity={1.0}
          />

          <Grid
            args={[Math.max(2000, Math.round(sceneRadius * 3.0)), Math.max(2000, Math.round(sceneRadius * 3.0))]}
            position={[0, (sceneBounds.min_rl - worldOrigin.z - 12) * verticalExaggeration, 0]}
            cellSize={sceneRadius > 1500 ? 250 : sceneRadius > 400 ? 100 : 25}
            cellThickness={0.5}
            sectionSize={sceneRadius > 1500 ? 1000 : sceneRadius > 400 ? 500 : 100}
            sectionThickness={1}
            fadeDistance={Math.max(4000, sceneRadius * 5.0)}
            cellColor="#1e293b"
            sectionColor="#334155"
          />

          <mesh
            rotation={[-Math.PI / 2, 0, 0]}
            position={[0, -0.5, 0]}
            onPointerMove={(e) => handleScenePointerMove(e.point)}
            onClick={(e) => {
              if (handleScenePointClick(e.point)) e.stopPropagation();
            }}
          >
            <planeGeometry args={[Math.max(12000, sceneRadius * 8), Math.max(12000, sceneRadius * 8)]} />
            <meshBasicMaterial transparent opacity={0} depthWrite={false} />
          </mesh>

          <group scale={[1, verticalExaggeration, 1]}>
            <CoordinateGridCage
              bounds={sceneBounds}
              origin={worldOrigin}
              visible={showCoordinateGrid}
              vex={verticalExaggeration}
            />

            {layers.topography?.visible &&
              activeSceneData.surfaces.map((surf) => (
                <TinSurfaceMesh
                  key={surf.surface_id}
                  surface={surf}
                  origin={worldOrigin}
                  wireframe={wireframe}
                  opacity={layers.topography.opacity}
                  drapedTexture={layers.aerialImagery?.visible ? drapedTexture : null}
                  drapedBounds={primaryRaster?.bounds}
                  clippingPlanes={clippingPlanes}
                  onSelect={setSelectedEntity}
                  onHover={handleScenePointerMove}
                  onSceneClick={handleScenePointClick}
                />
              ))}

            {!hasTerrainSurface &&
              layers.aerialImagery?.visible &&
              activeSceneData.rasters.map((r) => (
                <AerialRasterFallbackMesh
                  key={r.raster_id}
                  raster={r}
                  origin={worldOrigin}
                  terrainZ={sceneBounds.max_rl}
                  opacity={layers.aerialImagery.opacity}
                  onHover={handleScenePointerMove}
                  onSceneClick={handleScenePointClick}
                />
              ))}

            {showContours && (
              <ContourLines3D
                activeContours={activeContours}
                origin={worldOrigin}
                visible={showContours}
              />
            )}

            {layers.blockModel?.visible && (
              <InstancedBlockModel
                blocks={activeSceneData.blocks}
                blockSize={activeSceneData.blockSize}
                origin={worldOrigin}
                colorBy={colorBy}
                opacity={layers.blockModel.opacity}
                wireframe={wireframe}
                clippingPlanes={clippingPlanes}
                onSelect={setSelectedEntity}
              />
            )}

            {layers.miningBlocks?.visible &&
              activeSceneData.areas.map((area, idx) => {
                const pSet = activeSceneData.scheduledAreaPeriod?.[area.area_id];
                let playbackState = 'future';
                if (pSet && pSet.size > 0) {
                  if (pSet.has(activePeriodIndex)) {
                    playbackState = 'active';
                  } else if (Math.max(...pSet) < activePeriodIndex) {
                    playbackState = 'mined';
                  }
                }
                return (
                  <MiningBlockMesh
                    key={area.area_id || idx}
                    area={area}
                    idx={idx}
                    origin={worldOrigin}
                    selected={selectedEntity?.id === area.area_id}
                    playbackState={playbackState}
                    wireframe={wireframe}
                    opacity={layers.miningBlocks.opacity}
                    clippingPlanes={clippingPlanes}
                    onSelect={setSelectedEntity}
                    onHoverPoint={handleScenePointerMove}
                  />
                );
              })}

            {layers.boreholes?.visible && (
              <Borehole3DPack
                pack={activeSceneData.boreholePack}
                origin={worldOrigin}
                selectedId={selectedEntity?.id}
                collarRadius={Math.max(2.0, Math.min(22.0, sceneRadius * 0.0038))}
                sceneRadius={sceneRadius}
                colorBy={colorBy}
                opacity={layers.boreholes.opacity}
                showLabels={showBoreholeLabels}
                clippingPlanes={clippingPlanes}
                vex={verticalExaggeration}
                onSelect={setSelectedEntity}
                onInspectBorehole={setInspectedBoreholeId}
                onHover={handleScenePointerMove}
              />
            )}

            {layers.stockpiles?.visible &&
              activeSceneData.stockpiles.map((sp, idx) => (
                <StockpileMesh
                  key={sp.node_id || sp.config_id || idx}
                  pile={sp}
                  idx={idx}
                  origin={worldOrigin}
                  sceneRadius={sceneRadius}
                  selected={selectedEntity?.id === (sp.node_id || sp.config_id)}
                  wireframe={wireframe}
                  opacity={layers.stockpiles.opacity}
                  onSelect={setSelectedEntity}
                />
              ))}

            <CadStringLines
              cadStrings={activeSceneData.cadStrings}
              origin={worldOrigin}
              visible={layers.cadStrings?.visible}
              opacity={layers.cadStrings?.opacity ?? 1}
              selectedId={selectedEntity?.id}
              onSelect={setSelectedEntity}
            />

            <DraftStringOverlay
              points={draftStringPoints}
              closed={draftClosed}
              origin={worldOrigin}
              snapIndicator={snapIndicator}
            />

            <MeasureLineOverlay points={measurePoints} origin={worldOrigin} />
          </group>

          <OrbitControls
            ref={controlsRef}
            makeDefault
            enabled={cadTool !== 'draw-string'}
            enableDamping
            dampingFactor={0.08}
          />
        </Canvas>
      </div>

      <CadCommandBar onCommitDraft={handleCommitDraft} />

      <ViewportHudOverlay
        azimuthDeg={hudTelemetry.azimuthDeg}
        pxPerMeter={hudTelemetry.pxPerMeter}
        colorBy={colorBy}
        terrainBounds={terrainElevRange}
        activeContours={activeContours}
        vex={verticalExaggeration}
        onSetVex={setVerticalExaggeration}
        onSnapCamera={setCameraPreset}
        clippingBox={clippingBox}
        onChangeClipping={setClippingBox}
        onSyncSection2D={handleSyncSectionFromSlicer}
      />

      {/* Bottom Floating Period Playback Scrubber */}
      <div className="pointer-events-auto absolute bottom-3 left-1/2 z-10 -translate-x-1/2 flex items-center gap-2 rounded-full border border-[var(--border-strong)] bg-[var(--surface-1)]/92 backdrop-blur-md px-3 py-1.5 text-xs shadow-lg">
        <button type="button" onClick={() => setActivePeriodIndex(Math.max(0, activePeriodIndex - 1))} aria-label="Previous period" className="text-[var(--text-secondary)] hover:text-[var(--text-primary)]">
          <SkipBack className="h-3.5 w-3.5" />
        </button>
        <button type="button" onClick={() => setIsPlaying(!isPlaying)} aria-label={isPlaying ? 'Pause schedule playback' : 'Play schedule playback'} className="flex h-6 w-6 items-center justify-center rounded-full bg-[var(--accent-primary)] text-white hover:bg-[var(--accent-hover)]">
          {isPlaying ? <Pause className="h-3 w-3" /> : <Play className="h-3 w-3 ml-0.5" />}
        </button>
        <button type="button" onClick={() => setActivePeriodIndex(activePeriodIndex + 1)} aria-label="Next period" className="text-[var(--text-secondary)] hover:text-[var(--text-primary)]">
          <SkipForward className="h-3.5 w-3.5" />
        </button>
        <input
          type="range"
          aria-label="Schedule period scrubber"
          min={0}
          max={13}
          value={activePeriodIndex}
          onChange={(e) => setActivePeriodIndex(Number(e.target.value))}
          className="w-28 accent-[var(--accent-primary)]"
        />
        <span className="tabular-nums text-[11px] font-medium text-[var(--text-secondary)]">
          P{activePeriodIndex + 1}
        </span>
      </div>
    </div>
  );
}
