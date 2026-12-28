import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import * as THREE from 'three';
import { Canvas, useFrame, useThree } from '@react-three/fiber';
import { Grid, OrbitControls } from '@react-three/drei';
import { acceleratedRaycast, computeBoundsTree, disposeBoundsTree } from 'three-mesh-bvh';
import {
  Box,
  Calculator,
  Crosshair,
  Download,
  Eye,
  Flame,
  Globe,
  Layers,
  Maximize2,
  Mountain,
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
  geologyStudioAPI,
  getAccessToken,
  pitDesignAPI,
  rasterAPI,
  scheduleAPI,
  stockpileAPI,
  surfaceAPI,
} from '../../../services/api';
import { useAuth } from '../../../context/AuthContext';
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
import { resolvePointerWorldPoint } from '../../../cad/pointerTracker';
import {
  extractSiteSeams,
  normalizeActivityAreaGeometry,
  resolveAreaVisualStyle,
} from '../../../cad/miningGeometry';
import CadCommandBar from '../CadCommandBar';
import CoordinateGridCage from '../cad/CoordinateGridCage';
import Borehole3DPack from '../cad/Borehole3DPack';
import Fence3DPlane from '../cad/Fence3DPlane';
import ViewportHudOverlay, { ViewportCursorCoordsHud } from '../cad/ViewportHudOverlay';
import ScheduleExportModal from '../modals/ScheduleExportModal';

// Enable BVH accelerated raycasting once for CAD precision picking
THREE.BufferGeometry.prototype.computeBoundsTree = computeBoundsTree;
THREE.BufferGeometry.prototype.disposeBoundsTree = disposeBoundsTree;
THREE.Mesh.prototype.raycast = acceleratedRaycast;

function CameraRig({
  cameraPreset,
  fitSignal,
  cameraFocusRequest,
  pitFocus,
  sceneRadius,
  verticalExaggeration,
  worldOrigin,
  controlsRef,
}) {
  const { camera } = useThree();
  const focusKey = pitFocus ? `${Math.round(pitFocus.center[0])}:${Math.round(pitFocus.radius)}` : 'none';
  const reqSeq = cameraFocusRequest?.seq || 0;
  const reqMode = cameraFocusRequest?.mode || null;
  const reqPt = cameraFocusRequest?.point;
  const reqRadius = cameraFocusRequest?.radius;

  useEffect(() => {
    let tx = 0;
    let ty = 0;
    let tz = 0;
    let focusRadius = sceneRadius;

    if (reqMode === 'point' && Array.isArray(reqPt) && reqPt.length >= 2) {
      const [lx, ly, lz] = worldToScene([reqPt[0], reqPt[1], reqPt[2] ?? worldOrigin.z], worldOrigin);
      tx = lx;
      ty = ly * verticalExaggeration;
      tz = lz;
      focusRadius = Math.max(120, reqRadius || 320);
    } else if (reqMode === 'lease' || !pitFocus) {
      focusRadius = sceneRadius;
    } else {
      tx = pitFocus.center[0];
      ty = pitFocus.center[1] * verticalExaggeration;
      tz = pitFocus.center[2];
      focusRadius = Math.max(140, pitFocus.radius);
    }

    const dist = Math.max(120, focusRadius * 1.48);
    const dirMap = {
      iso: [dist * 0.78, dist * 0.56, dist * 0.78],
      plan: [0, dist * 1.65, 0.01],
      north: [0, dist * 0.36, dist * 1.38],
      east: [dist * 1.38, dist * 0.36, 0],
    };
    const off = dirMap[cameraPreset] || dirMap.iso;
    camera.position.set(tx + off[0], ty + off[1], tz + off[2]);
    camera.updateProjectionMatrix();
    const ctrl = controlsRef.current;
    if (ctrl) {
      ctrl.target.set(tx, ty, tz);
      ctrl.update();
    }
  }, [
    camera,
    cameraPreset,
    fitSignal,
    reqSeq,
    reqMode,
    reqPt,
    reqRadius,
    focusKey,
    pitFocus,
    sceneRadius,
    verticalExaggeration,
    worldOrigin,
    controlsRef,
  ]);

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

function isObjectAndAncestorsVisible(obj, stopAt) {
  let cur = obj;
  while (cur && cur !== stopAt) {
    if (!cur.visible) return false;
    cur = cur.parent;
  }
  return Boolean(cur === stopAt ? stopAt.visible : true);
}

const EMPTY_SCENE_DATA = {
  areas: [],
  boreholePack: null,
  surfaces: [],
  rasters: [],
  stockpiles: [],
  cadStrings: [],
  blocks: [],
  blockModels: [],
  blockSize: { x: 10, y: 10, z: 5 },
  periods: [],
  scheduledAreaPeriod: {},
};

export function PointerCoordinateTracker({
  sceneContentRef,
  controlsRef,
  worldOrigin,
  workingDatumRl,
  sceneRadius,
  verticalExaggeration,
  clippingPlanes,
  snapMode,
  snapTargets,
  invalidationKey,
  onCoordinateUpdate,
  onPointerLeave,
}) {
  const { camera, gl } = useThree();
  const pointerRef = useRef({ inside: false, ndcX: 0, ndcY: 0, dirty: false });
  const lastCamRef = useRef({ px: NaN, py: NaN, pz: NaN, qx: NaN, qy: NaN, qz: NaN, qw: NaN });
  const lastTickRef = useRef(0);
  const lastEmittedRef = useRef({ x: NaN, y: NaN, z: NaN, source: '', snapped: false, snapKind: null, inViewport: false });
  const raycasterRef = useRef(new THREE.Raycaster());
  const ndcVecRef = useRef(new THREE.Vector2());
  const camDirRef = useRef(new THREE.Vector3());

  useEffect(() => {
    if (pointerRef.current.inside) {
      pointerRef.current.dirty = true;
    }
  }, [
    invalidationKey,
    worldOrigin,
    workingDatumRl,
    sceneRadius,
    verticalExaggeration,
    clippingPlanes,
    snapMode,
    snapTargets,
  ]);

  useEffect(() => {
    const dom = gl?.domElement;
    if (!dom) return undefined;

    const updateNdc = (ev) => {
      const rect = dom.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) return;
      const nx = ((ev.clientX - rect.left) / rect.width) * 2 - 1;
      const ny = -((ev.clientY - rect.top) / rect.height) * 2 + 1;
      pointerRef.current.ndcX = nx;
      pointerRef.current.ndcY = ny;
      pointerRef.current.inside = true;
      pointerRef.current.dirty = true;
    };

    const handleLeave = () => {
      pointerRef.current.inside = false;
      pointerRef.current.dirty = false;
      if (lastEmittedRef.current.inViewport) {
        lastEmittedRef.current.inViewport = false;
        onPointerLeave();
      }
    };

    dom.addEventListener('pointerenter', updateNdc, { passive: true });
    dom.addEventListener('pointermove', updateNdc, { passive: true });
    dom.addEventListener('pointerleave', handleLeave, { passive: true });
    dom.addEventListener('pointercancel', handleLeave, { passive: true });

    return () => {
      dom.removeEventListener('pointerenter', updateNdc);
      dom.removeEventListener('pointermove', updateNdc);
      dom.removeEventListener('pointerleave', handleLeave);
      dom.removeEventListener('pointercancel', handleLeave);
    };
  }, [gl, onPointerLeave]);

  useFrame(() => {
    const ptr = pointerRef.current;
    if (!ptr.inside) return;

    const now = performance.now();
    if (now - lastTickRef.current < 16) return;

    const cp = camera.position;
    const cq = camera.quaternion;
    const lc = lastCamRef.current;
    const camChanged =
      Math.abs(cp.x - lc.px) > 1e-3 ||
      Math.abs(cp.y - lc.py) > 1e-3 ||
      Math.abs(cp.z - lc.pz) > 1e-3 ||
      Math.abs(cq.x - lc.qx) > 1e-4 ||
      Math.abs(cq.y - lc.qy) > 1e-4 ||
      Math.abs(cq.z - lc.qz) > 1e-4 ||
      Math.abs(cq.w - lc.qw) > 1e-4;

    if (!ptr.dirty && !camChanged) return;

    ptr.dirty = false;
    lastTickRef.current = now;
    lc.px = cp.x;
    lc.py = cp.y;
    lc.pz = cp.z;
    lc.qx = cq.x;
    lc.qy = cq.y;
    lc.qz = cq.z;
    lc.qw = cq.w;

    const raycaster = raycasterRef.current;
    ndcVecRef.current.set(ptr.ndcX, ptr.ndcY);
    raycaster.setFromCamera(ndcVecRef.current, camera);

    let hitPoint = null;
    let hitSource = null;
    const root = sceneContentRef.current;
    if (root && root.visible) {
      const pickables = [];
      root.traverse((obj) => {
        if (obj.isMesh && obj.userData?.pickSource && isObjectAndAncestorsVisible(obj, root)) {
          pickables.push(obj);
        }
      });
      if (pickables.length > 0) {
        const hits = raycaster.intersectObjects(pickables, false);
        for (let i = 0; i < hits.length; i++) {
          const h = hits[i];
          if (Array.isArray(clippingPlanes) && clippingPlanes.length > 0) {
            let clipped = false;
            for (let p = 0; p < clippingPlanes.length; p++) {
              if (clippingPlanes[p].distanceToPoint(h.point) < -1e-3) {
                clipped = true;
                break;
              }
            }
            if (clipped) continue;
          }
          hitPoint = h.point;
          hitSource = h.object?.userData?.pickSource || 'surface';
          break;
        }
      }
    }

    const safeVex = Math.max(1, Number(verticalExaggeration) || 1);
    const workingPlaneY = ((Number.isFinite(workingDatumRl) ? workingDatumRl : worldOrigin.z) - worldOrigin.z) * safeVex;
    camera.getWorldDirection(camDirRef.current);

    const resolved = resolvePointerWorldPoint({
      ray: raycaster.ray,
      hitPoint,
      hitSource,
      workingPlaneY,
      fallbackTarget: controlsRef.current?.target || null,
      cameraDirection: camDirRef.current,
      maxPlaneDistance: Math.max(25000, sceneRadius * 12),
      verticalExaggeration: safeVex,
      worldOrigin,
      snapMode,
      snapTargets,
      snapToleranceM: 12.0,
    });
    if (!resolved) return;

    const prev = lastEmittedRef.current;
    const changed =
      !prev.inViewport ||
      prev.source !== resolved.source ||
      prev.snapped !== resolved.snapped ||
      prev.snapKind !== resolved.snapKind ||
      Number.isNaN(prev.x) ||
      Math.abs(prev.x - resolved.x) > 0.005 ||
      Math.abs(prev.y - resolved.y) > 0.005 ||
      Math.abs(prev.z - resolved.z) > 0.005;

    if (changed) {
      lastEmittedRef.current = {
        x: resolved.x,
        y: resolved.y,
        z: resolved.z,
        source: resolved.source,
        snapped: resolved.snapped,
        snapKind: resolved.snapKind,
        inViewport: true,
      };
      onCoordinateUpdate(resolved);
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
      userData={{ pickSource: 'block' }}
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

const C_LOW = new THREE.Color('#10b981');
const C_MID = new THREE.Color('#f59e0b');
const C_HIGH = new THREE.Color('#ef4444');

function sampleHeatmapGrid(vx, vy, hm) {
  if (!hm?.values || !hm?.bounds || hm.nx < 2 || hm.ny < 2) return null;
  const [x0, y0, x1, y1] = hm.bounds;
  const fx = ((vx - x0) / Math.max(1, x1 - x0)) * (hm.nx - 1);
  const fy = ((vy - y0) / Math.max(1, y1 - y0)) * (hm.ny - 1);
  const ix0 = Math.max(0, Math.min(hm.nx - 2, Math.floor(fx)));
  const iy0 = Math.max(0, Math.min(hm.ny - 2, Math.floor(fy)));
  const tx = Math.max(0, Math.min(1, fx - ix0));
  const ty = Math.max(0, Math.min(1, fy - iy0));
  const vals = [
    hm.values[iy0]?.[ix0],
    hm.values[iy0]?.[ix0 + 1],
    hm.values[iy0 + 1]?.[ix0],
    hm.values[iy0 + 1]?.[ix0 + 1],
  ];
  const weights = [(1 - tx) * (1 - ty), tx * (1 - ty), (1 - tx) * ty, tx * ty];
  let sum = 0;
  let wSum = 0;
  for (let k = 0; k < 4; k++) {
    if (vals[k] != null && Number.isFinite(vals[k])) {
      sum += vals[k] * weights[k];
      wSum += weights[k];
    }
  }
  return wSum > 0.05 ? sum / wSum : null;
}

function writeHeatmapColor(targetCol, val, hm) {
  const p5 = Number.isFinite(hm.p5) ? hm.p5 : hm.min_val;
  const p95 = Number.isFinite(hm.p95) ? hm.p95 : hm.max_val;
  const span = Math.max(1e-6, p95 - p5);
  let t = Math.max(0, Math.min(1, (val - p5) / span));
  if (hm.attribute === 'thickness_m' || hm.attribute === 'cv_mj_kg') {
    t = 1 - t;
  }
  if (t <= 0.5) {
    targetCol.copy(C_LOW).lerp(C_MID, t * 2);
  } else {
    targetCol.copy(C_MID).lerp(C_HIGH, (t - 0.5) * 2);
  }
}

function TinSurfaceMesh({
  surface,
  origin,
  wireframe,
  shadedEdges,
  opacity,
  drapedTexture,
  drapedBounds,
  heatmapGrid,
  clippingPlanes,
  polygonOffset = false,
  onSelect,
  onSceneClick,
  onHover,
}) {
  const sType = surface?.surface_type || 'terrain';
  const useHeatmap = sType === 'terrain' && Boolean(heatmapGrid?.values);
  const useDraped =
    !useHeatmap &&
    sType === 'terrain' &&
    Boolean(drapedTexture) &&
    Array.isArray(drapedBounds) &&
    drapedBounds.length >= 4;

  const { geometry, edgesGeom } = useMemo(() => {
    const verts = surface?.vertices || [];
    const tris = surface?.triangles || [];
    if (verts.length < 3 || tris.length < 1) return { geometry: null, edgesGeom: null };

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
      if (useHeatmap) {
        const hv = sampleHeatmapGrid(vx, vy, heatmapGrid);
        if (hv != null) {
          writeHeatmapColor(tmpCol, hv, heatmapGrid);
        } else {
          tmpCol.set('#334155');
        }
      } else if (sType === 'pit_design') {
        tmpCol.setHSL(0.56, 0.56, 0.34 + t * 0.28);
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
    if (typeof geom.computeBoundsTree === 'function') {
      try {
        geom.computeBoundsTree();
      } catch {
        // Fallback cleanly to standard raycast if geometry is degenerate
      }
    }

    const edges =
      shadedEdges && sType === 'pit_design' ? new THREE.EdgesGeometry(geom, 14) : null;

    return { geometry: geom, edgesGeom: edges };
  }, [surface, origin, sType, drapedBounds, useHeatmap, heatmapGrid, shadedEdges]);

  useEffect(() => {
    return () => {
      if (geometry && typeof geometry.disposeBoundsTree === 'function') {
        try {
          geometry.disposeBoundsTree();
        } catch {
          // Ignore if no bounds tree was built
        }
      }
      geometry?.dispose();
      edgesGeom?.dispose();
    };
  }, [geometry, edgesGeom]);

  if (!geometry) return null;

  const isSeam = sType === 'seam_roof' || sType === 'seam_floor';
  const effectiveOpacity = isSeam ? Math.min(opacity, 0.62) : opacity;

  return (
    <group>
      <mesh
        geometry={geometry}
        userData={{ pickSource: 'surface' }}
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
          roughness={sType === 'pit_design' ? 0.68 : 0.84}
          metalness={sType === 'pit_design' ? 0.08 : 0.02}
          polygonOffset={Boolean(polygonOffset)}
          polygonOffsetFactor={polygonOffset ? -1 : 0}
          polygonOffsetUnits={polygonOffset ? -1 : 0}
          clippingPlanes={clippingPlanes}
        />
      </mesh>
      {edgesGeom && !wireframe && (
        <lineSegments geometry={edgesGeom}>
          <lineBasicMaterial color="#bae6fd" transparent opacity={0.78} clippingPlanes={clippingPlanes} />
        </lineSegments>
      )}
    </group>
  );
}

function AerialRasterFallbackMesh({ raster, origin, terrainZ, opacity, onHover, onSceneClick }) {
  const [texture, setTexture] = useState(null);
  const loadedTexRef = useRef(null);

  useEffect(() => {
    let active = true;
    let objUrl = null;
    const token = getAccessToken();
    fetch(rasterAPI.imageUrl(raster.raster_id), {
      credentials: 'include',
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    })
      .then((res) => (res.ok ? res.blob() : null))
      .then((blob) => {
        if (!active || !blob) return;
        objUrl = URL.createObjectURL(blob);
        new THREE.TextureLoader().load(
          objUrl,
          (tex) => {
            if (objUrl) {
              URL.revokeObjectURL(objUrl);
              objUrl = null;
            }
            if (!active) {
              tex.dispose();
              return;
            }
            tex.colorSpace = THREE.SRGBColorSpace;
            if (loadedTexRef.current && loadedTexRef.current !== tex) {
              loadedTexRef.current.dispose();
            }
            loadedTexRef.current = tex;
            setTexture(tex);
          },
          undefined,
          () => {
            if (objUrl) {
              URL.revokeObjectURL(objUrl);
              objUrl = null;
            }
          }
        );
      })
      .catch(() => {});

    return () => {
      active = false;
      if (objUrl) URL.revokeObjectURL(objUrl);
      if (loadedTexRef.current) {
        loadedTexRef.current.dispose();
        loadedTexRef.current = null;
      }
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
      userData={{ pickSource: 'raster' }}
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
  areaState,
  colorBy = 'progress',
  minedOutStyle = 'eop_void',
  maxPeriodIndex = 1,
  isolateActiveBench = false,
  activeBenchLevels = null,
  wireframe,
  shadedEdges,
  opacity,
  clippingPlanes,
  onSelect,
  onHoverPoint,
}) {
  const norm = useMemo(() => normalizeActivityAreaGeometry(area, idx), [area, idx]);
  const vis = useMemo(
    () =>
      resolveAreaVisualStyle({
        area,
        areaState,
        colorBy,
        minedOutStyle,
        maxPeriodIndex,
        selected,
        isolateActiveBench,
        activeBenchLevels,
        baseOpacity: opacity,
      }),
    [area, areaState, colorBy, minedOutStyle, maxPeriodIndex, selected, isolateActiveBench, activeBenchLevels, opacity]
  );

  const remH = Math.max(0.4, norm.height * (vis.remainingHeightFraction || 1));
  const voidH = Math.max(0.4, norm.height * (vis.cutVoidHeightFraction || 0));
  const floorH = Math.max(0.25, Math.min(0.9, norm.height * 0.08));

  const { remGeom, remEdges, voidGeom, voidEdges, floorGeom, floorEdges } = useMemo(() => {
    const buildPoly = (depth) => {
      const shape = new THREE.Shape();
      norm.polygon.forEach((pt, k) => {
        const lx = pt[0] - origin.x;
        const lz = -(pt[1] - origin.y);
        if (k === 0) shape.moveTo(lx, lz);
        else shape.lineTo(lx, lz);
      });
      shape.closePath();
      const g = new THREE.ExtrudeGeometry(shape, { depth, bevelEnabled: false });
      g.rotateX(-Math.PI / 2);
      return g;
    };

    const makeGeom = (depth) =>
      norm.polygon ? buildPoly(depth) : new THREE.BoxGeometry(norm.widthX, depth, norm.depthY);

    if (vis.renderMode === 'void_floor') {
      const fg = makeGeom(floorH);
      const fe = new THREE.EdgesGeometry(fg, 15);
      return { remGeom: null, remEdges: null, voidGeom: null, voidEdges: null, floorGeom: fg, floorEdges: fe };
    }

    if (vis.renderMode === 'partial') {
      const rg = makeGeom(remH);
      const re = shadedEdges ? new THREE.EdgesGeometry(rg, 15) : null;
      const vg = makeGeom(voidH);
      const ve = new THREE.EdgesGeometry(vg, 15);
      return { remGeom: rg, remEdges: re, voidGeom: vg, voidEdges: ve, floorGeom: null, floorEdges: null };
    }

    const solidH = vis.renderMode === 'ghost' ? norm.height : Math.max(0.4, norm.height);
    const rg = makeGeom(solidH);
    const re = shadedEdges || vis.renderMode === 'ghost' ? new THREE.EdgesGeometry(rg, 15) : null;
    return { remGeom: rg, remEdges: re, voidGeom: null, voidEdges: null, floorGeom: null, floorEdges: null };
  }, [norm, origin.x, origin.y, shadedEdges, vis.renderMode, remH, voidH, floorH]);

  useEffect(() => {
    return () => {
      remGeom?.dispose();
      remEdges?.dispose();
      voidGeom?.dispose();
      voidEdges?.dispose();
      floorGeom?.dispose();
      floorEdges?.dispose();
    };
  }, [remGeom, remEdges, voidGeom, voidEdges, floorGeom, floorEdges]);

  const commonHandlers = {
    userData: { pickSource: 'block' },
    onClick: (e) => {
      e.stopPropagation();
      onSelect({
        type: 'Mining Block',
        id: area.area_id,
        label: area.name,
        data: {
          excavation_state: vis.state,
          mined_pct: `${Math.round(vis.minedFraction * 100)}%`,
          material: vis.isCoal ? 'Coal' : 'Waste / Overburden',
          bench_level: norm.benchLevel,
          top_rl: norm.topRl,
          bottom_rl: norm.bottomRl,
          current_top_rl: areaState?.current_top_rl ?? norm.topRl,
          period_tonnes: areaState?.period_tonnes ?? 0,
          cum_mined_tonnes: areaState?.cum_mined_tonnes ?? 0,
          total_tonnes: areaState?.total_tonnes ?? null,
          ash_pct: areaState?.ash_pct ?? null,
          cv_mj_kg: areaState?.cv_mj_kg ?? null,
          resource: areaState?.resource_name ?? null,
          easting_x: norm.easting,
          northing_y: norm.northing,
          area_m2: area.geometry?.area_m2,
          volume_bcm: area.geometry?.volume_bcm,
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

  const botLocalY = norm.bottomRl - origin.z;
  const xOff = norm.polygon ? 0 : norm.easting - origin.x;
  const zOff = norm.polygon ? 0 : norm.northing - origin.y;
  const boxCenterY = (h) => (norm.polygon ? 0 : h * 0.5);

  if (vis.renderMode === 'void_floor' && floorGeom) {
    return (
      <group position={[xOff, botLocalY, zOff]}>
        <mesh geometry={floorGeom} position={[0, boxCenterY(floorH), 0]} {...commonHandlers}>
          <meshStandardMaterial
            color={vis.fillColor}
            transparent
            opacity={vis.opacity}
            roughness={0.95}
            metalness={0.05}
            depthWrite={false}
            clippingPlanes={clippingPlanes}
          />
        </mesh>
        {floorEdges && (
          <lineSegments geometry={floorEdges} position={[0, boxCenterY(floorH), 0]}>
            <lineBasicMaterial color={vis.edgeColor} transparent opacity={selected ? 1 : 0.72} clippingPlanes={clippingPlanes} />
          </lineSegments>
        )}
      </group>
    );
  }

  return (
    <group position={[xOff, botLocalY, zOff]}>
      {remGeom && (
        <mesh geometry={remGeom} position={[0, boxCenterY(vis.renderMode === 'partial' ? remH : norm.height), 0]} {...commonHandlers}>
          <meshStandardMaterial
            color={vis.fillColor}
            emissive={vis.emissiveColor}
            emissiveIntensity={vis.emissiveIntensity}
            wireframe={wireframe || vis.wireframeOverride}
            transparent={vis.opacity < 0.99}
            opacity={vis.opacity}
            depthWrite={vis.opacity > 0.55}
            roughness={vis.isCoal ? 0.42 : 0.72}
            metalness={vis.isCoal ? 0.18 : 0.05}
            clippingPlanes={clippingPlanes}
          />
        </mesh>
      )}
      {remEdges && !wireframe && (
        <lineSegments geometry={remEdges} position={[0, boxCenterY(vis.renderMode === 'partial' ? remH : norm.height), 0]}>
          <lineBasicMaterial
            color={vis.edgeColor}
            transparent
            opacity={selected ? 1 : vis.benchDimmed ? 0.18 : vis.renderMode === 'ghost' ? 0.45 : 0.88}
            clippingPlanes={clippingPlanes}
          />
        </lineSegments>
      )}
      {voidGeom && (
        <>
          <mesh geometry={voidGeom} position={[0, remH + boxCenterY(voidH), 0]}>
            <meshStandardMaterial
              color="#ef4444"
              transparent
              opacity={vis.benchDimmed ? 0.04 : 0.16}
              depthWrite={false}
              roughness={0.85}
              clippingPlanes={clippingPlanes}
            />
          </mesh>
          {voidEdges && (
            <lineSegments geometry={voidEdges} position={[0, remH + boxCenterY(voidH), 0]}>
              <lineBasicMaterial color="#fca5a5" transparent opacity={vis.benchDimmed ? 0.1 : 0.68} clippingPlanes={clippingPlanes} />
            </lineSegments>
          )}
        </>
      )}
    </group>
  );
}

function StockpileMesh({ pile, balance = null, idx, origin, sceneRadius = 120, selected, wireframe, opacity, onSelect }) {
  const geomPos = pile.location_geometry?.position;
  const baseScale = Math.max(1, Math.min(3.2, sceneRadius / 550));
  const cap = Number(balance?.capacity_tonnes ?? pile.capacity_tonnes) || 0;
  const cur = Number(balance?.closing_tonnes ?? pile.current_tonnes) || 0;
  const fillFrac = cap > 0 ? Math.max(0.18, Math.min(1.25, cur / cap)) : 0.65;
  const r = 14 * baseScale * Math.pow(fillFrac, 0.33);
  const h = 11 * baseScale * Math.max(0.25, fillFrac);
  const [x, y, z] =
    Array.isArray(geomPos) && geomPos.length >= 2
      ? worldToScene([geomPos[0], geomPos[1], geomPos[2] ?? origin.z + 5], origin)
      : [-(sceneRadius * 0.42) + idx * 42 * baseScale, h * 0.5, sceneRadius * 0.35];
  const utilPct = balance?.utilization_pct ?? (cap > 0 ? Math.round((cur / cap) * 100) : null);
  const spColor = selected
    ? '#0a84ff'
    : utilPct !== null && utilPct >= 90
      ? '#ef4444'
      : utilPct !== null && utilPct >= 70
        ? '#f59e0b'
        : '#fb923c';
  return (
    <mesh
      position={[x, y, z]}
      userData={{ pickSource: 'stockpile' }}
      onClick={(e) => {
        e.stopPropagation();
        onSelect({
          type: 'Stockpile',
          id: pile.node_id || pile.config_id || String(idx),
          label: pile.name || `Stockpile ${idx + 1}`,
          data: {
            capacity_tonnes: cap || pile.capacity_tonnes,
            closing_tonnes: cur,
            utilization_pct: utilPct,
            reclaim_method: pile.reclaim_method,
          },
        });
      }}
    >
      <coneGeometry args={[r, h, 18]} />
      <meshStandardMaterial color={spColor} wireframe={wireframe} transparent={opacity < 1} opacity={opacity} roughness={0.8} />
    </mesh>
  );
}

function CadStringLines({ cadStrings, origin, sceneRadius = 1200, visible, opacity, selectedId, onSelect }) {
  const { lines, tubes } = useMemo(() => {
    if (!visible || !Array.isArray(cadStrings)) return { lines: [], tubes: [] };
    const lineList = [];
    const tubeList = [];
    const tubeR = Math.max(4.5, Math.min(11, sceneRadius * 0.004));

    for (const s of cadStrings) {
      const verts = s.vertices || s.vertex_data;
      if (!Array.isArray(verts) || verts.length < 2) continue;
      const pts = verts.map((v) => new THREE.Vector3(...worldToScene(v, origin)));
      const isRamp = s.string_type === 'haul_road' || /ramp|haul/i.test(s.name || '');
      const isSel = s.string_id === selectedId;

      if (isRamp && pts.length >= 2) {
        const curve = new THREE.CatmullRomCurve3(pts);
        const tubeGeom = new THREE.TubeGeometry(curve, Math.max(16, pts.length * 3), tubeR, 6, false);
        tubeList.push({
          id: s.string_id,
          name: s.name,
          string_type: s.string_type,
          vertex_count: verts.length,
          isClosed: Boolean(s.is_closed),
          vertices: verts,
          isSel,
          color: isSel ? '#facc15' : s.color || '#f59e0b',
          geometry: tubeGeom,
        });
      } else {
        if (s.is_closed && verts.length >= 3) {
          pts.push(new THREE.Vector3(...worldToScene(verts[0], origin)));
        }
        const geometry = new THREE.BufferGeometry().setFromPoints(pts);
        const material = new THREE.LineBasicMaterial({
          color: isSel ? '#facc15' : s.color || '#38bdf8',
          transparent: opacity < 1,
          opacity,
        });
        lineList.push({
          id: s.string_id,
          name: s.name,
          string_type: s.string_type,
          vertex_count: verts.length,
          isClosed: Boolean(s.is_closed),
          vertices: verts,
          line: new THREE.Line(geometry, material),
          geometry,
          material,
        });
      }
    }
    return { lines: lineList, tubes: tubeList };
  }, [visible, cadStrings, origin, sceneRadius, opacity, selectedId]);

  useEffect(() => {
    return () => {
      lines.forEach((l) => {
        l.geometry?.dispose();
        l.material?.dispose();
      });
      tubes.forEach((t) => {
        t.geometry?.dispose();
      });
    };
  }, [lines, tubes]);

  return (
    <group>
      {tubes.map((t) => (
        <mesh
          key={t.id}
          geometry={t.geometry}
          userData={{ pickSource: 'string' }}
          onClick={(e) => {
            e.stopPropagation();
            onSelect({
              type: 'CAD String',
              id: t.id,
              label: t.name,
              data: {
                string_type: t.string_type,
                vertices: t.vertex_count,
                is_closed: t.isClosed,
                raw_vertices: t.vertices,
              },
            });
          }}
        >
          <meshStandardMaterial
            color={t.color}
            emissive="#d97706"
            emissiveIntensity={t.isSel ? 0.55 : 0.25}
            roughness={0.5}
          />
        </mesh>
      ))}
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
              data: {
                string_type: item.string_type,
                vertices: item.vertex_count,
                is_closed: item.isClosed,
                raw_vertices: item.vertices,
              },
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

function BlastHolesOverlay({ holes, origin }) {
  const segObj = useMemo(() => {
    if (!holes || holes.length === 0) return null;
    const pts = [];
    for (const h of holes.slice(0, 1200)) {
      const pTop = worldToScene([h.x, h.y, h.collar_z], origin);
      const pBot = worldToScene([h.x, h.y, h.toe_z], origin);
      pts.push(new THREE.Vector3(...pTop), new THREE.Vector3(...pBot));
    }
    const geom = new THREE.BufferGeometry().setFromPoints(pts);
    const mat = new THREE.LineBasicMaterial({ color: '#f59e0b' });
    return { segs: new THREE.LineSegments(geom, mat), geom, mat };
  }, [holes, origin]);

  useEffect(() => {
    return () => {
      segObj?.geom?.dispose();
      segObj?.mat?.dispose();
    };
  }, [segObj]);

  if (!segObj) return null;
  return <primitive object={segObj.segs} />;
}

export default function Viewport3DPanel() {
  const { user } = useAuth();
  const { currentSiteId } = useSite();
  const { showToast } = useToast();
  const controlsRef = useRef(null);
  const sceneContentRef = useRef(null);
  const userIdentityKey = user
    ? `${user.user_id || user.username || 'user'}:${
        Array.isArray(user.roles) ? [...user.roles].sort().join(',') : user.role || ''
      }`
    : 'anon';

  const layers = useWorkspaceStore((s) => s.layers);
  const cadTool = useWorkspaceStore((s) => s.cadTool);
  const snapMode = useWorkspaceStore((s) => s.snapMode);
  const displayMode = useWorkspaceStore((s) => s.displayMode);
  const colorBy = useWorkspaceStore((s) => s.colorBy);
  const setColorBy = useWorkspaceStore((s) => s.setColorBy);
  const minedOutStyle = useWorkspaceStore((s) => s.minedOutStyle);
  const setMinedOutStyle = useWorkspaceStore((s) => s.setMinedOutStyle);
  const isolateActiveBench = useWorkspaceStore((s) => s.isolateActiveBench);
  const toggleIsolateActiveBench = useWorkspaceStore((s) => s.toggleIsolateActiveBench);
  const showEopSurface = useWorkspaceStore((s) => s.showEopSurface);
  const toggleShowEopSurface = useWorkspaceStore((s) => s.toggleShowEopSurface);
  const playbackSpeed = useWorkspaceStore((s) => s.playbackSpeed);
  const setPlaybackSpeed = useWorkspaceStore((s) => s.setPlaybackSpeed);
  const cameraPreset = useWorkspaceStore((s) => s.cameraPreset);
  const setCameraPreset = useWorkspaceStore((s) => s.setCameraPreset);
  const viewMode = useWorkspaceStore((s) => s.viewMode);
  const setViewMode = useWorkspaceStore((s) => s.setViewMode);
  const heatmapAttribute = useWorkspaceStore((s) => s.heatmapAttribute);
  const setHeatmapAttribute = useWorkspaceStore((s) => s.setHeatmapAttribute);
  const show3DFence = useWorkspaceStore((s) => s.show3DFence);
  const hiddenSurfaceIds = useWorkspaceStore((s) => s.hiddenSurfaceIds);
  const setSurfaceHidden = useWorkspaceStore((s) => s.setSurfaceHidden);
  const surfaceOpacities = useWorkspaceStore((s) => s.surfaceOpacities);
  const setHiddenSurfaceIdsMap = useWorkspaceStore((s) => s.setHiddenSurfaceIdsMap);
  const setSceneCatalog = useWorkspaceStore((s) => s.setSceneCatalog);
  const cameraFocusRequest = useWorkspaceStore((s) => s.cameraFocusRequest);
  const requestCameraFocus = useWorkspaceStore((s) => s.requestCameraFocus);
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
  const setCursorMeta = useWorkspaceStore((s) => s.setCursorMeta);
  const sectionPlane = useWorkspaceStore((s) => s.sectionPlane);
  const sectionLine = useWorkspaceStore((s) => s.sectionLine);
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
  const activePeriodId = useWorkspaceStore((s) => s.activePeriodId);
  const setActivePeriodIndex = useWorkspaceStore((s) => s.setActivePeriodIndex);
  const setActivePeriodId = useWorkspaceStore((s) => s.setActivePeriodId);
  const setActivePeriodSelection = useWorkspaceStore((s) => s.setActivePeriodSelection);
  const setActiveScheduleVersionId = useWorkspaceStore((s) => s.setActiveScheduleVersionId);
  const setLayerOpacity = useWorkspaceStore((s) => s.setLayerOpacity);
  const setLayerVisible = useWorkspaceStore((s) => s.setLayerVisible);
  const isPlaying = useWorkspaceStore((s) => s.isPlaying);
  const setIsPlaying = useWorkspaceStore((s) => s.setIsPlaying);
  const blastPreviewHoles = useWorkspaceStore((s) => s.blastPreviewHoles);
  const customHeatmapData = useWorkspaceStore((s) => s.customHeatmapData);

  const [sceneData, setSceneData] = useState(EMPTY_SCENE_DATA);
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
  const [heatmapData, setHeatmapData] = useState(null);
  const [fence3DData, setFence3DData] = useState(null);
  const [polyReserveResult, setPolyReserveResult] = useState(null);
  const [playback4D, setPlayback4D] = useState(null);
  const [eopSurface, setEopSurface] = useState(null);
  const [exportModalOpen, setExportModalOpen] = useState(false);
  const initSiteRef = useRef(null);

  // Immediately clear all local 3D viewport state when site or user/role changes
  useEffect(() => {
    let cancelled = false;
    initSiteRef.current = null;
    setSectionLine(null);
    setCursorMeta({ inViewport: false, source: 'idle', snapped: false, snapKind: null, hasValue: false });
    Promise.resolve().then(() => {
      if (cancelled) return;
      setSceneData(EMPTY_SCENE_DATA);
      setDrapedState({ rasterId: null, texture: null });
      setSelectedStringId('');
      setSectionClicks([]);
      setHeatmapData(null);
      setFence3DData(null);
      setPolyReserveResult(null);
      setPlayback4D(null);
      setEopSurface(null);
    });
    return () => {
      cancelled = true;
    };
  }, [currentSiteId, userIdentityKey, setSectionLine, setCursorMeta]);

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
        const surfMetaById = {};
        for (const s of surfList) surfMetaById[s.surface_id] = s;
        const detailedRaw = await Promise.all(
          surfList.slice(0, 18).map((s) => surfaceAPI.get(s.surface_id).catch(() => null))
        );
        const detailedSurfaces = detailedRaw
          .filter(Boolean)
          .map((ds) => ({ ...(surfMetaById[ds.surface_id] || {}), ...ds }));

        const bmList = bmRes.status === 'fulfilled' && Array.isArray(bmRes.value) ? bmRes.value : [];
        let blocks = [];
        let blockSize = { x: 10, y: 10, z: 5 };
        if (bmList.length > 0) {
          blockSize = bmList[0].block_size || blockSize;
          blocks = await blockModelAPI.getVisualization(bmList[0].model_id).catch(() => []);
        }

        const cals = calRes.status === 'fulfilled' && Array.isArray(calRes.value) ? calRes.value : [];
        const periodIdxMap = {};
        let perList = [];
        if (cals.length > 0) {
          const fetchedPeriods = await calendarAPI.getPeriods(cals[0].calendar_id).catch(() => []);
          if (Array.isArray(fetchedPeriods)) {
            perList = fetchedPeriods;
            perList.forEach((p, i) => {
              periodIdxMap[p.period_id] = i;
            });
          }
        }
        let taskList = tasksRes.status === 'fulfilled' && Array.isArray(tasksRes.value) ? tasksRes.value : [];
        if (!activeScheduleVersionId) {
          const versions = await scheduleAPI.listVersions(currentSiteId).catch(() => []);
          if (Array.isArray(versions) && versions.length > 0) {
            const prefVer = versions.find((v) => /draft|operational/i.test(v.name || '')) || versions[0];
            setActiveScheduleVersionId(prefVer.version_id);
            taskList = await scheduleAPI.getTasks(prefVer.version_id).catch(() => []);
          }
        }
        const scheduledAreaPeriod = {};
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
          surfaces: detailedSurfaces,
          rasters: rasRes.status === 'fulfilled' && Array.isArray(rasRes.value) ? rasRes.value : [],
          stockpiles: spRes.status === 'fulfilled' && Array.isArray(spRes.value) ? spRes.value : [],
          cadStrings: strRes.status === 'fulfilled' && Array.isArray(strRes.value) ? strRes.value : [],
          blocks: Array.isArray(blocks) ? blocks : [],
          blockModels: bmList,
          blockSize,
          periods: perList,
          scheduledAreaPeriod,
        };
        if (cancelled) return;
        const origin = computeWorldOrigin(nextData);
        setWorldOrigin(origin);
        setSceneData(nextData);

        const bp = nextData.boreholePack?.bounds;
        let tMinZ = Infinity;
        let tMaxZ = -Infinity;
        for (const sf of detailedSurfaces) {
          if ((sf.surface_type || 'terrain') !== 'terrain') continue;
          for (const v of sf.vertices || []) {
            if (Number.isFinite(v[2])) {
              if (v[2] < tMinZ) tMinZ = v[2];
              if (v[2] > tMaxZ) tMaxZ = v[2];
            }
          }
        }
        const reliefM =
          Number.isFinite(tMinZ) && Number.isFinite(tMaxZ)
            ? Math.max(0, tMaxZ - tMinZ)
            : bp && Number.isFinite(bp.max_rl) && Number.isFinite(bp.min_rl)
              ? Math.max(0, bp.max_rl - bp.min_rl)
              : 0;
        const catalogSurfaces = detailedSurfaces.map((sf) => {
          const vs = sf.vertices || [];
          let sx = 0;
          let sy = 0;
          let sz = 0;
          let mnE = Infinity;
          let mxE = -Infinity;
          let mnN = Infinity;
          let mxN = -Infinity;
          for (let k = 0; k < vs.length; k++) {
            sx += vs[k][0];
            sy += vs[k][1];
            sz += vs[k][2] ?? 0;
            if (vs[k][0] < mnE) mnE = vs[k][0];
            if (vs[k][0] > mxE) mxE = vs[k][0];
            if (vs[k][1] < mnN) mnN = vs[k][1];
            if (vs[k][1] > mxN) mxN = vs[k][1];
          }
          const cnt = vs.length || 1;
          return {
            surface_id: sf.surface_id,
            name: sf.name,
            surface_type: sf.surface_type,
            source_type: sf.source_type,
            seam_name: sf.seam_name,
            triangle_count: sf.triangle_count,
            center: vs.length ? [sx / cnt, sy / cnt, sz / cnt] : null,
            radius: vs.length ? Math.max(250, 0.55 * Math.hypot(mxE - mnE, mxN - mnN)) : 800,
          };
        });
        setSceneCatalog({
          surfaces: catalogSurfaces,
          counts: {
            boreholes: nextData.boreholePack?.count || 0,
            areas: nextData.areas.length,
            blocks: nextData.blocks.length,
            surfaces: detailedSurfaces.length,
            reliefM,
          },
        });

        // Initialize smart per-surface visibility & mid-campaign translucent blocks once per site load
        if (initSiteRef.current !== currentSiteId) {
          initSiteRef.current = currentSiteId;
          const hasCarved = detailedSurfaces.some(
            (s) => s.source_type === 'pit_carved' || /excavated/i.test(s.name || '')
          );
          const curView = useWorkspaceStore.getState().viewMode;
          const initHidden = {};
          for (const s of detailedSurfaces) {
            const st = s.surface_type || 'terrain';
            const isCarved = s.source_type === 'pit_carved' || /excavated/i.test(s.name || '');
            if (st === 'terrain' && hasCarved && !isCarved) {
              initHidden[s.surface_id] = true;
            } else if (st === 'seam_roof') {
              initHidden[s.surface_id] = curView !== 'xray';
            } else if (st === 'seam_floor') {
              initHidden[s.surface_id] = true;
            }
          }
          setHiddenSurfaceIdsMap(initHidden);
          if (curView === 'pit') {
            setLayerOpacity('miningBlocks', 0.55);
            setLayerVisible('blockModel', false);
          }
          if (useWorkspaceStore.getState().activePeriodIndex === 0) {
            const perList = Array.isArray(nextData.periods) ? nextData.periods : [];
            const initIdx = perList.length > 0 ? Math.min(3, perList.length - 1) : 0;
            const initPid = perList[initIdx]?.period_id ?? null;
            if (setActivePeriodSelection) {
              setActivePeriodSelection(initIdx, initPid);
            } else {
              setActivePeriodIndex(initIdx);
              setActivePeriodId?.(initPid);
            }
          }
        }

        // Initialize 2D Section Line to actual site UTM corridor when missing
        if (bp && bp.max_e > bp.min_e && !useWorkspaceStore.getState().sectionLine) {
          const midN = 0.5 * (bp.min_n + bp.max_n);
          setSectionLine({
            start: [bp.min_e + (bp.max_e - bp.min_e) * 0.1, midN],
            end: [bp.max_e - (bp.max_e - bp.min_e) * 0.1, midN],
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
  }, [
    currentSiteId,
    sceneRevision,
    activeScheduleVersionId,
    setWorldOrigin,
    setSectionLine,
    setSceneCatalog,
    setHiddenSurfaceIdsMap,
    setActiveScheduleVersionId,
    setActivePeriodIndex,
    setActivePeriodId,
    setActivePeriodSelection,
    setLayerOpacity,
    setLayerVisible,
  ]);

  // Fetch live gridded heatmap when Heatmap viewMode is active
  useEffect(() => {
    if (!currentSiteId || viewMode !== 'heatmap') return undefined;
    let cancelled = false;
    geologyStudioAPI
      .getSurfaceHeatmap(currentSiteId, heatmapAttribute)
      .then((res) => {
        if (!cancelled) setHeatmapData(res);
      })
      .catch(() => {
        if (!cancelled) setHeatmapData(null);
      });
    return () => {
      cancelled = true;
    };
  }, [currentSiteId, viewMode, heatmapAttribute, sceneRevision]);

  // Load primary aerial raster texture once to drape onto the 3D Topography TIN
  const primaryRaster = sceneData.rasters?.[0] || null;
  const drapedTexture =
    primaryRaster?.raster_id && drapedState.rasterId === primaryRaster.raster_id
      ? drapedState.texture
      : null;

  useEffect(() => {
    const rid = primaryRaster?.raster_id;
    if (!rid) {
      return undefined;
    }
    let active = true;
    let objUrl = null;
    let loadedTex = null;
    const token = getAccessToken();
    fetch(rasterAPI.imageUrl(rid), {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
      credentials: 'include',
    })
      .then((res) => (res.ok ? res.blob() : null))
      .then((blob) => {
        if (!active || !blob) return;
        objUrl = URL.createObjectURL(blob);
        new THREE.TextureLoader().load(
          objUrl,
          (tex) => {
            if (objUrl) {
              URL.revokeObjectURL(objUrl);
              objUrl = null;
            }
            if (!active) {
              tex.dispose();
              return;
            }
            tex.colorSpace = THREE.SRGBColorSpace;
            if (loadedTex && loadedTex !== tex) loadedTex.dispose();
            loadedTex = tex;
            setDrapedState({ rasterId: rid, texture: tex });
          },
          undefined,
          () => {
            if (objUrl) {
              URL.revokeObjectURL(objUrl);
              objUrl = null;
            }
          }
        );
      })
      .catch(() => {});

    return () => {
      active = false;
      if (loadedTex) {
        const texToDispose = loadedTex;
        loadedTex = null;
        // Clear state before disposing GPU texture so a transient R1 -> null -> R1 toggle never reuses a disposed texture
        setDrapedState((prev) => (prev.texture === texToDispose ? { rasterId: null, texture: null } : prev));
        texToDispose.dispose();
      }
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
            periods: [],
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

  // Tight open-cast pit focus bounds for Pit-First default framing & local UTM cage
  const pitFocus = useMemo(() => {
    let minE = Infinity;
    let maxE = -Infinity;
    let minN = Infinity;
    let maxN = -Infinity;
    let minZ = Infinity;
    let maxZ = -Infinity;
    const absorb = (x, y, z) => {
      if (!Number.isFinite(x) || !Number.isFinite(y)) return;
      if (x < minE) minE = x;
      if (x > maxE) maxE = x;
      if (y < minN) minN = y;
      if (y > maxN) maxN = y;
      if (Number.isFinite(z)) {
        if (z < minZ) minZ = z;
        if (z > maxZ) maxZ = z;
      }
    };

    const pitSurf = activeSceneData.surfaces.find((s) => s.surface_type === 'pit_design');
    if (pitSurf?.vertices?.length >= 3) {
      for (const v of pitSurf.vertices) absorb(v[0], v[1], v[2]);
    } else if (activeSceneData.areas.length > 0) {
      for (const a of activeSceneData.areas) {
        const poly = a.geometry?.polygon;
        if (Array.isArray(poly)) {
          for (const p of poly) absorb(p[0], p[1], a.elevation_rl);
        }
      }
    }
    if (!Number.isFinite(minE)) return null;
    if (!Number.isFinite(minZ)) {
      minZ = sceneBounds.min_rl;
      maxZ = sceneBounds.max_rl;
    }
    const cx = 0.5 * (minE + maxE);
    const cy = 0.5 * (minN + maxN);
    const cz = 0.5 * (minZ + maxZ);
    const span = Math.hypot(maxE - minE, maxN - minN, maxZ - minZ);
    const radius = Math.max(220, span * 0.56);
    const pad = Math.max(450, radius * 0.65);
    return {
      center: worldToScene([cx, cy, cz], worldOrigin),
      worldCenter: [cx, cy, cz],
      radius,
      cageBounds: {
        min_e: minE - pad,
        max_e: maxE + pad,
        min_n: minN - pad,
        max_n: maxN + pad,
        min_rl: Math.min(minZ - 35, sceneBounds.min_rl),
        max_rl: Math.max(maxZ + 35, terrainElevRange.max_rl),
      },
    };
  }, [activeSceneData.surfaces, activeSceneData.areas, worldOrigin, sceneBounds.min_rl, sceneBounds.max_rl, terrainElevRange.max_rl]);

  // Fetch live 3D Fence Curtain crossing pit when 3D Fence mode is active
  useEffect(() => {
    if (!currentSiteId || !show3DFence) return undefined;
    const pack = activeSceneData.boreholePack;
    if (!pack?.count || !pack.collars_xyz) return undefined;
    let cancelled = false;

    const focusW = pitFocus?.worldCenter || [worldOrigin.x, worldOrigin.y, worldOrigin.z];
    const req = {
      site_id: currentSiteId,
      start: [focusW[0] - 950, focusW[1]],
      end: [focusW[0] + 950, focusW[1]],
      swath_width_m: 650,
      max_holes: 10,
    };

    boreholeAPI
      .fenceCorrelation(req)
      .then((res) => {
        if (!cancelled) setFence3DData(res);
      })
      .catch(() => {
        if (!cancelled) setFence3DData(null);
      });

    return () => {
      cancelled = true;
    };
  }, [currentSiteId, show3DFence, activeSceneData.boreholePack, pitFocus, worldOrigin]);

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

  // Fetch structured 4D excavation playback frames whenever active schedule version changes
  useEffect(() => {
    if (!activeScheduleVersionId || !currentSiteId) return undefined;
    let cancelled = false;
    scheduleAPI
      .getPlayback4D(activeScheduleVersionId)
      .then((res) => {
        if (!cancelled && res && Array.isArray(res.period_frames)) {
          setPlayback4D(res);
        }
      })
      .catch(() => {
        if (!cancelled) setPlayback4D(null);
      });
    return () => {
      cancelled = true;
    };
  }, [activeScheduleVersionId, currentSiteId, sceneRevision]);

  const effectivePlayback4D =
    activeScheduleVersionId && currentSiteId && playback4D?.schedule_version_id === activeScheduleVersionId
      ? playback4D
      : null;

  const activePeriods = useMemo(() => {
    if (Array.isArray(effectivePlayback4D?.periods) && effectivePlayback4D.periods.length > 0) {
      return effectivePlayback4D.periods;
    }
    return Array.isArray(activeSceneData.periods) ? activeSceneData.periods : [];
  }, [effectivePlayback4D, activeSceneData.periods]);

  const maxPeriodIndex = Math.max(0, activePeriods.length - 1);
  const clampedPeriodIndex = useMemo(() => {
    if (activePeriodId && activePeriods.length > 0) {
      const matchIdx = activePeriods.findIndex((p) => p.period_id === activePeriodId);
      if (matchIdx >= 0) return matchIdx;
    }
    return Math.max(0, Math.min(activePeriodIndex, maxPeriodIndex));
  }, [activePeriodId, activePeriods, activePeriodIndex, maxPeriodIndex]);
  const activePeriodObj = activePeriods[clampedPeriodIndex] || null;
  const activeFrame = useMemo(() => {
    if (!effectivePlayback4D?.period_frames?.length) return null;
    return effectivePlayback4D.period_frames[Math.min(clampedPeriodIndex, effectivePlayback4D.period_frames.length - 1)] || null;
  }, [effectivePlayback4D, clampedPeriodIndex]);

  const activeBenchLevels = useMemo(() => {
    const benches = activeFrame?.kpis?.active_benches;
    return Array.isArray(benches) ? new Set(benches) : new Set();
  }, [activeFrame]);

  const siteSeams = useMemo(
    () => extractSiteSeams(activeSceneData.surfaces, activeSceneData.boreholePack),
    [activeSceneData.surfaces, activeSceneData.boreholePack]
  );

  // Fetch EOP excavated pit surface when toggle is active (EXP-7-07: guard by version + period + sceneRevision)
  useEffect(() => {
    if (!showEopSurface || !activeScheduleVersionId || !activePeriodObj?.period_id) {
      return undefined;
    }
    let cancelled = false;
    scheduleAPI
      .getEopSurface(activeScheduleVersionId, activePeriodObj.period_id)
      .then((res) => {
        if (!cancelled && res) {
          setEopSurface({
            ...res,
            schedule_version_id: res.schedule_version_id || activeScheduleVersionId,
            scene_revision: sceneRevision,
          });
        } else if (!cancelled) {
          setEopSurface(null);
        }
      })
      .catch(() => {
        if (!cancelled) setEopSurface(null);
      });
    return () => {
      cancelled = true;
    };
  }, [showEopSurface, activeScheduleVersionId, activePeriodObj?.period_id, sceneRevision]);

  const effectiveEopSurface =
    showEopSurface &&
    activeScheduleVersionId &&
    activePeriodObj?.period_id &&
    eopSurface?.schedule_version_id === activeScheduleVersionId &&
    eopSurface?.period_id === activePeriodObj.period_id &&
    eopSurface?.scene_revision === sceneRevision
      ? eopSurface
      : null;

  useEffect(() => {
    if (!isPlaying) return undefined;
    const periodCount = Math.max(1, activePeriods.length || 1);
    const delayMs = Math.max(200, Math.round(1100 / Math.max(0.25, Number(playbackSpeed) || 1)));
    const timer = setInterval(() => {
      const nextIdx = (clampedPeriodIndex + 1) % periodCount;
      const nextPid = activePeriods[nextIdx]?.period_id ?? null;
      if (setActivePeriodSelection) {
        setActivePeriodSelection(nextIdx, nextPid);
      } else {
        setActivePeriodIndex(nextIdx);
        setActivePeriodId?.(nextPid);
      }
    }, delayMs);
    return () => clearInterval(timer);
  }, [isPlaying, clampedPeriodIndex, activePeriods, playbackSpeed, setActivePeriodSelection, setActivePeriodIndex, setActivePeriodId]);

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

  const handleCoordinateUpdate = useCallback(
    (resolved) => {
      setCursorCoords({ x: resolved.x, y: resolved.y, z: resolved.z });
      setCursorMeta({
        inViewport: true,
        source: resolved.source || 'space',
        snapped: Boolean(resolved.snapped),
        snapKind: resolved.snapKind || null,
        hasValue: true,
      });
      setSnapIndicator(
        resolved.snapped
          ? {
              point: { x: resolved.x, y: resolved.y, z: resolved.z },
              snapped: true,
              kind: resolved.snapKind,
            }
          : null
      );
    },
    [setCursorCoords, setCursorMeta, setSnapIndicator]
  );

  const handlePointerLeave = useCallback(() => {
    const prev = useWorkspaceStore.getState().cursorMeta;
    setCursorMeta({
      ...prev,
      inViewport: false,
    });
    setSnapIndicator(null);
  }, [setCursorMeta, setSnapIndicator]);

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
      if (!verts || verts.length < 3 || !strObj?.is_closed) {
        showToast('Select a closed CAD polygon (toe or crest) first', 'warning');
        return;
      }
    try {
      const benchCount = Math.max(1, Number(numBenches) || 1);
      const perBenchHeight = Math.max(
        1.0,
        Math.min(50, Math.abs(Number(topRL) - Number(bottomRL)) / benchCount)
      );
      const terrainSurf =
        (activeSceneData.surfaces || []).find(
          (s) =>
            String(s.surface_type || '').toLowerCase() === 'terrain' &&
            !hiddenSurfaceIds[s.surface_id] &&
            !String(s.name || '').toLowerCase().includes('carved')
        ) ||
        (activeSceneData.surfaces || []).find(
          (s) =>
            String(s.surface_type || '').toLowerCase() === 'terrain' &&
            !String(s.name || '').toLowerCase().includes('carved')
        );
      const stLower = String(strObj?.string_type || '').toLowerCase();
      const projDir = stLower === 'pit_toe' ? 'up' : 'down';
      const res = await pitDesignAPI.projectPit({
        site_id: currentSiteId,
        base_vertices: verts,
        num_benches: benchCount,
        bench_height_m: perBenchHeight,
        batter_angle_deg: Number(batterDeg),
        berm_width_m: Number(bermWidth),
        direction: projDir,
        clip_to_surface_id: terrainSurf?.surface_id || null,
        carve_into_surface_id: terrainSurf?.surface_id || null,
      });
      if (res?.carved_surface_id && terrainSurf?.surface_id) {
        setSurfaceHidden?.(terrainSurf.surface_id, true);
        setSurfaceHidden?.(res.carved_surface_id, false);
      }
      bumpSceneRevision();
      showToast(`Projected ${res.benches_projected}-bench pit shell (${res.triangle_count} tris)`, 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Pit shell projection failed', 'error');
    }
  };

  const wireframe = displayMode === 'wireframe';
  const shadedEdges = displayMode !== 'solid' && displayMode !== 'wireframe';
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

  const handleEvaluateSelectedPolygon = async () => {
    const verts = selectedEntity?.data?.raw_vertices;
    if (!currentSiteId || !Array.isArray(verts) || verts.length < 3) return;
    try {
      const res = await geologyStudioAPI.evaluatePolygonReserves({
        site_id: currentSiteId,
        vertices: verts,
      });
      setPolyReserveResult({ label: selectedEntity.label, ...res });
      showToast(`Evaluated ${selectedEntity.label}: ${(res.rom_tonnes / 1e6).toFixed(2)} Mt ROM`, 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Build Stratigraphy before evaluating reserves', 'warning');
    }
  };

  const activeCageBounds =
    viewMode !== 'lease' && pitFocus?.cageBounds ? pitFocus.cageBounds : sceneBounds;
  const workingDatumRl = pitFocus?.worldCenter?.[2] ?? worldOrigin.z;
  const workingPlaneY = (workingDatumRl - worldOrigin.z) * Math.max(1, verticalExaggeration);

  return (
    <div className="relative flex h-full w-full flex-col bg-[var(--viewport-bg)] overflow-hidden">
      {/* Top-Left 2-Row Engineering View Modes + Camera Preset Bar */}
      <div className="pointer-events-auto absolute left-3 top-3 z-10 flex flex-col gap-1.5 items-start max-w-[calc(100%-260px)]">
        <div className="flex flex-wrap items-center gap-1 rounded-lg border border-[var(--border-strong)] bg-[var(--surface-1)]/92 backdrop-blur-md p-1 text-[11px] shadow-md">
          {[
            { id: 'pit', label: 'Carved Pit', icon: Mountain },
            { id: 'xray', label: 'Subsurface X-Ray', icon: Eye },
            { id: 'heatmap', label: 'Strip Ratio', icon: Flame },
            { id: 'fence', label: '3D Fence', icon: Layers },
            { id: 'lease', label: 'Full Lease', icon: Globe },
          ].map((m) => {
            const Icon = m.icon;
            const active = viewMode === m.id;
            return (
              <button
                key={m.id}
                type="button"
                onClick={() => setViewMode(m.id)}
                className={`inline-flex items-center gap-1 rounded px-2 py-0.5 font-medium transition-colors ${
                  active
                    ? 'bg-[var(--accent-primary)] text-white shadow-sm'
                    : 'text-[var(--text-secondary)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]'
                }`}
              >
                <Icon className="h-3 w-3" />
                {m.label}
              </button>
            );
          })}

          {viewMode === 'heatmap' && (
            <select
              aria-label="Heatmap attribute"
              value={heatmapAttribute}
              onChange={(e) => setHeatmapAttribute(e.target.value)}
              className="ml-1 h-5 rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-1.5 text-[10px] font-medium text-[var(--text-primary)]"
            >
              <option value="strip_ratio">Strip Ratio (BCM/t)</option>
              <option value="overburden_m">Cover Depth (m)</option>
              <option value="thickness_m">Coal Thickness (m)</option>
              <option value="ash_pct">ROM Ash (% ADB)</option>
              <option value="cv_mj_kg">ROM CV (MJ/kg)</option>
            </select>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-1 rounded-lg border border-[var(--border-strong)] bg-[var(--surface-1)]/90 backdrop-blur-md p-1 text-[11px] shadow-md">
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
            onClick={() => requestCameraFocus({ mode: viewMode === 'lease' ? 'lease' : 'pit' })}
            title="Fit active open-cast focus in viewport"
            className="ml-0.5 inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-medium text-[var(--text-secondary)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
          >
            <Maximize2 className="h-3 w-3" /> Fit Pit
          </button>
          <button
            type="button"
            onClick={() => {
              requestCameraFocus({ mode: 'lease' });
              setFitSignal((s) => s + 1);
            }}
            title="Fit full USGS lease"
            className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-medium text-[var(--text-secondary)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
          >
            All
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
          <div className="h-3.5 w-px bg-[var(--border-hairline)] mx-0.5" />
          <select
            aria-label="4D color theme"
            value={colorBy}
            onChange={(e) => setColorBy(e.target.value)}
            className="h-5 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1.5 text-[10px] font-medium text-[var(--text-primary)]"
          >
            <option value="progress">Theme: 4D Progress</option>
            <option value="material">Theme: Material</option>
            <option value="period">Theme: Period Wave</option>
            <option value="ash">Theme: Ash %</option>
            <option value="cv">Theme: CV (MJ/kg)</option>
            <option value="resource">Theme: Fleet/Resource</option>
          </select>
          <select
            aria-label="Mined-out display style"
            value={minedOutStyle}
            onChange={(e) => setMinedOutStyle(e.target.value)}
            className="h-5 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1.5 text-[10px] font-medium text-[var(--text-primary)]"
          >
            <option value="eop_void">Mined: EOP Void</option>
            <option value="ghost">Mined: Ghost</option>
            <option value="sequence_wave">Mined: Seq Wave</option>
          </select>
          <button
            type="button"
            onClick={toggleIsolateActiveBench}
            title="Dim non-active benches to inspect current excavation face"
            className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-medium ${
              isolateActiveBench
                ? 'bg-amber-500/20 text-amber-300'
                : 'text-[var(--text-secondary)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]'
            }`}
          >
            Isolate Bench
          </button>
          <button
            type="button"
            onClick={toggleShowEopSurface}
            title="Toggle dynamic End-of-Period excavated pit terrain"
            className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-medium ${
              showEopSurface
                ? 'bg-cyan-500/20 text-cyan-300'
                : 'text-[var(--text-secondary)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]'
            }`}
          >
            EOP Surface
          </button>
          <button
            type="button"
            onClick={() => setExportModalOpen(true)}
            disabled={!activeScheduleVersionId}
            title="Export schedule stakeholder pack, 3D snapshot, storyboard or timelapse"
            className="inline-flex items-center gap-1 rounded bg-[var(--accent-primary)]/18 px-1.5 py-0.5 text-[10px] font-medium text-[var(--accent-primary)] hover:bg-[var(--accent-primary)]/28 disabled:opacity-40"
          >
            <Download className="h-3 w-3" /> Export Pack
          </button>
        </div>

        {/* Live 4D Period Telemetry Banner */}
        {activeFrame?.kpis && (
          <div
            data-testid="telemetry-4d-banner"
            className="flex flex-wrap items-center gap-3 rounded-lg border border-[var(--border-strong)] bg-[var(--surface-1)]/92 backdrop-blur-md px-3 py-1.5 text-[10px] shadow-md tabular-nums"
          >
            <span className="font-semibold text-[var(--accent-primary)]">
              P{clampedPeriodIndex + 1}/{activePeriods.length} · {activePeriodObj?.name || 'Period'}
            </span>
            <span>
              Coal: <strong className="text-amber-400">{(activeFrame.kpis.period_coal_t / 1000).toFixed(1)} kt</strong>
            </span>
            <span>
              Waste: <strong className="text-cyan-400">{(activeFrame.kpis.period_waste_t / 1000).toFixed(1)} kt</strong>
            </span>
            <span>
              SR: <strong>{activeFrame.kpis.period_strip_ratio != null ? activeFrame.kpis.period_strip_ratio.toFixed(2) : '—'}</strong>
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span>{activeFrame.kpis.pct_complete.toFixed(0)}%</span>
              <span className="h-1.5 w-16 overflow-hidden rounded-full bg-[var(--surface-3)]">
                <span
                  className="block h-full bg-emerald-400 transition-all duration-300"
                  style={{ width: `${Math.max(0, Math.min(100, activeFrame.kpis.pct_complete))}%` }}
                />
              </span>
            </span>
            <span className="text-[var(--text-muted)]">
              A:{activeFrame.kpis.active_area_count} · P:{activeFrame.kpis.partial_area_count} · M:{activeFrame.kpis.mined_area_count}
            </span>
          </div>
        )}

        {/* Selected Closed Polygon Quick Stratigraphic Reserve Evaluator */}
        {selectedEntity?.type === 'CAD String' &&
          Array.isArray(selectedEntity?.data?.raw_vertices) &&
          selectedEntity.data.raw_vertices.length >= 3 && (
            <div className="flex items-center gap-2 rounded-lg border border-[var(--accent-primary)]/40 bg-[var(--surface-1)]/95 backdrop-blur-md px-2.5 py-1 text-[11px] shadow-lg">
              <span className="font-medium text-[var(--text-primary)] truncate max-w-[160px]">
                {selectedEntity.label}
              </span>
              <button
                type="button"
                onClick={handleEvaluateSelectedPolygon}
                className="inline-flex items-center gap-1 rounded bg-[var(--accent-primary)] px-2 py-0.5 text-[10px] font-medium text-white hover:opacity-90"
              >
                <Calculator className="h-3 w-3" /> Eval Polygon Reserves
              </button>
              <button
                type="button"
                onClick={() =>
                  requestCameraFocus({
                    mode: 'point',
                    point: selectedEntity.data.raw_vertices[0],
                    radius: 850,
                  })
                }
                className="inline-flex items-center gap-1 rounded border border-[var(--border-strong)] px-1.5 py-0.5 text-[10px] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
              >
                <Crosshair className="h-3 w-3" /> Zoom
              </button>
            </div>
          )}

        {polyReserveResult && (
          <div className="flex items-center gap-3 rounded-lg border border-emerald-500/40 bg-[var(--surface-1)]/95 backdrop-blur-md px-3 py-1.5 text-[10px] shadow-lg tabular-nums">
            <span className="font-semibold text-emerald-400">{polyReserveResult.label}</span>
            <span>Area: <strong>{polyReserveResult.polygon_area_ha} ha</strong></span>
            <span>ROM: <strong>{(polyReserveResult.rom_tonnes / 1e6).toFixed(2)} Mt</strong></span>
            <span>Waste: <strong>{(polyReserveResult.waste_bcm / 1e6).toFixed(2)} Mbcm</strong></span>
            <span>SR: <strong>{polyReserveResult.strip_ratio_bcm_t} BCM/t</strong></span>
            <button
              type="button"
              onClick={() => setPolyReserveResult(null)}
              className="text-[var(--text-muted)] hover:text-[var(--text-primary)] ml-1"
            >
              ✕
            </button>
          </div>
        )}
      </div>

      {/* Top-Right Scene Telemetry Pill + Always-Visible 3D Pointer XYZ HUD */}
      <div className="pointer-events-none absolute right-3 top-3 z-10 flex flex-col items-end gap-1.5">
        <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-1)]/88 backdrop-blur-md px-2.5 py-1 text-[11px] text-[var(--text-secondary)] tabular-nums shadow">
          {currentSiteId
            ? `Blocks: ${activeSceneData.blocks.length} · Areas: ${activeSceneData.areas.length} · BH: ${bhCount} · Surfaces: ${activeSceneData.surfaces.length}`
            : 'No active site selected'}
        </div>
        <ViewportCursorCoordsHud />
      </div>

      {/* Interactive Section Plane Controls */}
      {cadTool === 'section' && (
        <div className="pointer-events-auto absolute left-3 top-24 z-10 flex items-center gap-2 rounded-lg border border-[var(--border-strong)] bg-[var(--surface-1)]/92 backdrop-blur-md px-3 py-1.5 text-[11px] shadow-md">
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
        <div className="pointer-events-auto absolute left-3 top-24 z-10 flex flex-wrap items-center gap-2 rounded-lg border border-[var(--border-strong)] bg-[var(--surface-1)]/95 backdrop-blur-md px-3 py-2 text-[11px] shadow-xl max-w-2xl">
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
        <div className="pointer-events-auto absolute left-3 top-24 z-10 flex items-center gap-2 rounded-lg border border-[var(--border-strong)] bg-[var(--surface-1)]/92 backdrop-blur-md px-3 py-1.5 text-[11px] shadow-md tabular-nums">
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
          gl={{ localClippingEnabled: true, antialias: true, preserveDrawingBuffer: true }}
          camera={{ position: [1400, 1000, 1400], fov: 45, near: 1.0, far: 120000 }}
          onCreated={({ gl }) => {
            gl?.domElement?.setAttribute('data-mineopt-viewport', 'true');
          }}
          onPointerMissed={() => setSelectedEntity(null)}
        >
          <color attach="background" args={['#0b1220']} />
          <fog attach="fog" args={['#0b1220', 12000, 55000]} />
          <CameraRig
            cameraPreset={cameraPreset}
            fitSignal={fitSignal}
            cameraFocusRequest={cameraFocusRequest}
            pitFocus={pitFocus}
            sceneRadius={sceneRadius}
            verticalExaggeration={verticalExaggeration}
            worldOrigin={worldOrigin}
            controlsRef={controlsRef}
          />
          <CameraTelemetryTracker controlsRef={controlsRef} onTelemetry={setHudTelemetry} />
          <PointerCoordinateTracker
            sceneContentRef={sceneContentRef}
            controlsRef={controlsRef}
            worldOrigin={worldOrigin}
            workingDatumRl={workingDatumRl}
            sceneRadius={sceneRadius}
            verticalExaggeration={verticalExaggeration}
            clippingPlanes={clippingPlanes}
            snapMode={snapMode}
            snapTargets={snapTargets}
            invalidationKey={[
              currentSiteId || '',
              userIdentityKey,
              sceneRevision,
              viewMode,
              Object.entries(layers || {}).map(([k, v]) => `${k}:${v?.visible ? 1 : 0}`).join(','),
              Object.keys(hiddenSurfaceIds || {}).filter((k) => hiddenSurfaceIds[k]).sort().join(','),
              clippingBox?.enabled ? `${clippingBox.mode}:${clippingBox.positionPct}:${clippingBox.thicknessM}` : 'clip0',
              sectionPlane?.enabled ? `${sectionPlane.axis}:${sectionPlane.offset}` : 'sec0',
              sectionLine ? `${sectionLine.start?.join(',')}-${sectionLine.end?.join(',')}` : 'sl0',
              snapMode,
              `${snapTargets.vertices.length}:${snapTargets.segments.length}`,
              showEopSurface ? `eop1:${effectiveEopSurface?.period_id || ''}:${effectiveEopSurface?.triangle_count || 0}` : 'eop0',
              show3DFence ? 'f1' : 'f0',
              `${clampedPeriodIndex}:${activePeriodObj?.period_id || ''}`,
              verticalExaggeration,
              sceneData.surfaces.length,
            ].join('|')}
            onCoordinateUpdate={handleCoordinateUpdate}
            onPointerLeave={handlePointerLeave}
          />
          <ambientLight intensity={0.62} />
          <hemisphereLight args={['#f8fafc', '#0f172a', 0.68]} />
          <directionalLight
            position={[Math.max(600, sceneRadius * 1.1), Math.max(900, sceneRadius * 1.6), Math.max(500, sceneRadius * 0.9)]}
            intensity={1.35}
          />
          <directionalLight
            position={[-Math.max(500, sceneRadius), Math.max(400, sceneRadius * 0.7), -Math.max(500, sceneRadius)]}
            intensity={0.42}
            color="#bae6fd"
          />

          <Grid
            args={[Math.max(2000, Math.round(sceneRadius * 3.0)), Math.max(2000, Math.round(sceneRadius * 3.0))]}
            position={[0, (sceneBounds.min_rl - worldOrigin.z - 14) * verticalExaggeration, 0]}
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
            position={[0, workingPlaneY, 0]}
            onClick={(e) => {
              if (handleScenePointClick(e.point)) e.stopPropagation();
            }}
          >
            <planeGeometry args={[Math.max(12000, sceneRadius * 8), Math.max(12000, sceneRadius * 8)]} />
            <meshBasicMaterial transparent opacity={0} depthWrite={false} side={THREE.DoubleSide} />
          </mesh>

          <group ref={sceneContentRef} scale={[1, verticalExaggeration, 1]}>
            <CoordinateGridCage
              bounds={activeCageBounds}
              origin={worldOrigin}
              visible={showCoordinateGrid}
              vex={verticalExaggeration}
            />

            {layers.topography?.visible &&
              activeSceneData.surfaces
                .filter((surf) => {
                  if (hiddenSurfaceIds[surf.surface_id]) return false;
                  // Suppress uncarved terrain lid while EOP excavated surface is active to avoid occlusion & z-fighting
                  if (
                    effectiveEopSurface?.vertices?.length >= 3 &&
                    String(surf.surface_type || '').toLowerCase() === 'terrain'
                  ) {
                    return false;
                  }
                  return true;
                })
                .map((surf) => (
                  <TinSurfaceMesh
                    key={surf.surface_id}
                    surface={surf}
                    origin={worldOrigin}
                    wireframe={wireframe}
                    shadedEdges={shadedEdges}
                    opacity={surfaceOpacities[surf.surface_id] ?? layers.topography.opacity}
                    drapedTexture={layers.aerialImagery?.visible ? drapedTexture : null}
                    drapedBounds={primaryRaster?.bounds}
                    heatmapGrid={viewMode === 'heatmap' ? (customHeatmapData || heatmapData) : null}
                    clippingPlanes={clippingPlanes}
                    onSelect={setSelectedEntity}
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

            {show3DFence && (
              <Fence3DPlane
                fenceData={fence3DData}
                origin={worldOrigin}
                visible={show3DFence}
                clippingPlanes={clippingPlanes}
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

            {effectiveEopSurface?.vertices?.length >= 3 && (
              <TinSurfaceMesh
                surface={{
                  ...effectiveEopSurface,
                  surface_id: `eop_${effectiveEopSurface.period_id}`,
                  surface_type: 'terrain',
                  name: `EOP Surface — ${effectiveEopSurface.period_name}`,
                }}
                origin={worldOrigin}
                wireframe={wireframe}
                shadedEdges={shadedEdges}
                opacity={0.94}
                drapedTexture={layers.aerialImagery?.visible ? drapedTexture : null}
                drapedBounds={primaryRaster?.bounds}
                heatmapGrid={viewMode === 'heatmap' ? (customHeatmapData || heatmapData) : null}
                clippingPlanes={clippingPlanes}
                onSelect={setSelectedEntity}
                onSceneClick={handleScenePointClick}
              />
            )}

            {layers.miningBlocks?.visible &&
              activeSceneData.areas.map((area, idx) => {
                let areaState = activeFrame?.area_states?.[area.area_id] || null;
                if (!areaState) {
                  const pSet = activeSceneData.scheduledAreaPeriod?.[area.area_id];
                  const isCoalHint = normalizeActivityAreaGeometry(area, idx).isCoal;
                  let fallbackState = 'future';
                  let frac = 0;
                  if (pSet && pSet.size > 0) {
                    const maxP = Math.max(...pSet);
                    const minP = Math.min(...pSet);
                    if (pSet.has(clampedPeriodIndex)) {
                      fallbackState = isCoalHint ? 'active_coal' : 'active_waste';
                      frac = minP < maxP ? Math.min(0.95, Math.max(0.15, (clampedPeriodIndex - minP + 1) / (maxP - minP + 1))) : 0.6;
                      if (minP < maxP && frac < 0.98) fallbackState = 'partial';
                    } else if (maxP < clampedPeriodIndex) {
                      fallbackState = 'mined';
                      frac = 1;
                    }
                    areaState = {
                      state: fallbackState,
                      mined_fraction: frac,
                      first_mined_period_idx: minP,
                      last_mined_period_idx: maxP,
                      is_coal: isCoalHint,
                    };
                  }
                }
                return (
                  <MiningBlockMesh
                    key={area.area_id || idx}
                    area={area}
                    idx={idx}
                    origin={worldOrigin}
                    selected={selectedEntity?.id === area.area_id}
                    areaState={areaState}
                    colorBy={colorBy}
                    minedOutStyle={minedOutStyle}
                    maxPeriodIndex={maxPeriodIndex}
                    isolateActiveBench={isolateActiveBench}
                    activeBenchLevels={activeBenchLevels}
                    wireframe={wireframe}
                    shadedEdges={shadedEdges}
                    opacity={layers.miningBlocks.opacity}
                    clippingPlanes={clippingPlanes}
                    onSelect={setSelectedEntity}
                  />
                );
              })}

            {layers.boreholes?.visible && (
              <Borehole3DPack
                pack={activeSceneData.boreholePack}
                origin={worldOrigin}
                selectedId={selectedEntity?.id}
                collarRadius={Math.max(2.0, Math.min(20.0, sceneRadius * 0.0034))}
                sceneRadius={sceneRadius}
                colorBy={colorBy}
                opacity={layers.boreholes.opacity}
                showLabels={showBoreholeLabels}
                clippingPlanes={clippingPlanes}
                vex={verticalExaggeration}
                onSelect={setSelectedEntity}
                onInspectBorehole={setInspectedBoreholeId}
              />
            )}

            {layers.stockpiles?.visible &&
              activeSceneData.stockpiles.map((sp, idx) => (
                <StockpileMesh
                  key={sp.node_id || sp.config_id || idx}
                  pile={sp}
                  balance={activeFrame?.stockpile_balances?.[sp.node_id] || null}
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
              sceneRadius={sceneRadius}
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
            <BlastHolesOverlay holes={blastPreviewHoles} origin={worldOrigin} />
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
        minedOutStyle={minedOutStyle}
        viewMode={viewMode}
        heatmapMeta={viewMode === 'heatmap' ? heatmapData : null}
        terrainBounds={terrainElevRange}
        activeContours={activeContours}
        siteSeams={siteSeams}
        periodLabel={activePeriodObj ? `P${clampedPeriodIndex + 1}/${activePeriods.length} · ${activePeriodObj.name}` : null}
        vex={verticalExaggeration}
        onSetVex={setVerticalExaggeration}
        onSnapCamera={setCameraPreset}
        clippingBox={clippingBox}
        onChangeClipping={setClippingBox}
        onSyncSection2D={handleSyncSectionFromSlicer}
      />

      {/* Bottom Floating Period Playback Scrubber */}
      <div className="pointer-events-auto absolute bottom-3 left-1/2 z-10 -translate-x-1/2 flex items-center gap-2 rounded-full border border-[var(--border-strong)] bg-[var(--surface-1)]/92 backdrop-blur-md px-3 py-1.5 text-xs shadow-lg max-w-[92vw]">
        <button type="button" onClick={() => {
          const prevIdx = Math.max(0, clampedPeriodIndex - 1);
          setActivePeriodIndex(prevIdx);
          setActivePeriodId?.(activePeriods[prevIdx]?.period_id ?? null);
        }} aria-label="Previous period" className="text-[var(--text-secondary)] hover:text-[var(--text-primary)]">
          <SkipBack className="h-3.5 w-3.5" />
        </button>
        <button type="button" onClick={() => setIsPlaying(!isPlaying)} aria-label={isPlaying ? 'Pause schedule playback' : 'Play schedule playback'} className="flex h-6 w-6 items-center justify-center rounded-full bg-[var(--accent-primary)] text-white hover:bg-[var(--accent-hover)]">
          {isPlaying ? <Pause className="h-3 w-3" /> : <Play className="h-3 w-3 ml-0.5" />}
        </button>
        <button type="button" onClick={() => {
          const nextIdx = Math.min(maxPeriodIndex, clampedPeriodIndex + 1);
          setActivePeriodIndex(nextIdx);
          setActivePeriodId?.(activePeriods[nextIdx]?.period_id ?? null);
        }} aria-label="Next period" className="text-[var(--text-secondary)] hover:text-[var(--text-primary)]">
          <SkipForward className="h-3.5 w-3.5" />
        </button>
        <input
          type="range"
          aria-label="Schedule period scrubber"
          min={0}
          max={maxPeriodIndex}
          disabled={maxPeriodIndex === 0}
          value={clampedPeriodIndex}
          onChange={(e) => {
            const nextIdx = Math.min(maxPeriodIndex, Number(e.target.value));
            setActivePeriodIndex(nextIdx);
            setActivePeriodId?.(activePeriods[nextIdx]?.period_id ?? null);
          }}
          className="w-32 accent-[var(--accent-primary)]"
        />
        <span data-testid="scrubber-period-label" className="tabular-nums text-[11px] font-medium text-[var(--text-secondary)] whitespace-nowrap">
          P{clampedPeriodIndex + 1}/{Math.max(1, activePeriods.length)}
          {activePeriodObj?.name ? ` · ${activePeriodObj.name}` : ''}
        </span>
        <select
          aria-label="Playback speed"
          value={playbackSpeed}
          onChange={(e) => setPlaybackSpeed(Number(e.target.value))}
          className="h-5 rounded-full border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1.5 text-[10px] font-medium text-[var(--text-primary)]"
        >
          <option value={0.5}>0.5×</option>
          <option value={1}>1×</option>
          <option value={2}>2×</option>
          <option value={4}>4×</option>
        </select>
      </div>

      <ScheduleExportModal
        open={exportModalOpen}
        onClose={() => setExportModalOpen(false)}
        versionId={activeScheduleVersionId}
        versionName={effectivePlayback4D?.schedule_version_name || 'Schedule'}
        periods={activePeriods}
      />
    </div>
  );
}
