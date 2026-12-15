import React, { useEffect, useMemo, useRef, useState } from 'react';
import * as THREE from 'three';
import { Canvas } from '@react-three/fiber';
import { Grid, OrbitControls } from '@react-three/drei';
import { acceleratedRaycast, computeBoundsTree, disposeBoundsTree } from 'three-mesh-bvh';
import { Pause, Play, RefreshCw, SkipBack, SkipForward, Trash2 } from 'lucide-react';
import {
  blockModelAPI,
  boreholeAPI,
  cadStringAPI,
  calendarAPI,
  configAPI,
  scheduleAPI,
  stockpileAPI,
  surfaceAPI,
} from '../../../services/api';
import { useSite } from '../../../context/SiteContext';
import { useWorkspaceStore } from '../../../store/workspaceStore';

// Enable BVH accelerated raycasting once for CAD precision picking
THREE.BufferGeometry.prototype.computeBoundsTree = computeBoundsTree;
THREE.BufferGeometry.prototype.disposeBoundsTree = disposeBoundsTree;
THREE.Mesh.prototype.raycast = acceleratedRaycast;

const CAMERA_PRESETS = {
  iso: { position: [90, 70, 90], target: [0, 0, 0] },
  plan: { position: [0, 140, 0.01], target: [0, 0, 0] },
  north: { position: [0, 25, 130], target: [0, 0, 0] },
  east: { position: [130, 25, 0], target: [0, 0, 0] },
};

function valueToRampColor(val, minVal, maxVal, colorBy) {
  const span = maxVal - minVal || 1;
  const t = Math.max(0, Math.min(1, ((val ?? minVal) - minVal) / span));
  if (colorBy === 'ash') {
    // Low ash = clean green/teal -> high ash = amber/red
    return new THREE.Color().setHSL((1 - t) * 0.36, 0.72, 0.48);
  }
  if (colorBy === 'cv') {
    // Low CV = slate -> high CV = rich gold/emerald
    return new THREE.Color().setHSL(t * 0.33, 0.75, 0.46);
  }
  return new THREE.Color().setHSL(0.58 - t * 0.48, 0.55, 0.46);
}

function InstancedBlockModel({ blocks, blockSize, colorBy, opacity, wireframe, sectionPlane, onSelect }) {
  const meshRef = useRef(null);

  const filtered = useMemo(() => {
    if (!Array.isArray(blocks) || blocks.length === 0) return [];
    if (!sectionPlane?.enabled) return blocks;
    const axisKey = sectionPlane.axis === 'y' ? 'y' : sectionPlane.axis === 'x' ? 'x' : 'z';
    return blocks.filter((b) => (b[axisKey] ?? 0) <= sectionPlane.offset);
  }, [blocks, sectionPlane]);

  const stats = useMemo(() => {
    const vals = filtered.map((b) => b.value).filter((v) => typeof v === 'number');
    return {
      min: vals.length ? Math.min(...vals) : 0,
      max: vals.length ? Math.max(...vals) : 100,
    };
  }, [filtered]);

  useEffect(() => {
    const mesh = meshRef.current;
    if (!mesh || filtered.length === 0) return;
    const dummy = new THREE.Object3D();
    const sx = blockSize?.x || 10;
    const sy = blockSize?.y || 10;
    const sz = blockSize?.z || 5;

    filtered.forEach((b, idx) => {
      dummy.position.set(b.x, b.z, b.y);
      dummy.scale.set(sx * 0.96, sz * 0.96, sy * 0.96);
      dummy.updateMatrix();
      mesh.setMatrixAt(idx, dummy.matrix);
      mesh.setColorAt(idx, valueToRampColor(b.value, stats.min, stats.max, colorBy));
    });
    mesh.instanceMatrix.needsUpdate = true;
    if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true;
  }, [filtered, blockSize, stats.min, stats.max, colorBy]);

  if (filtered.length === 0) return null;

  return (
    <instancedMesh
      ref={meshRef}
      args={[null, null, filtered.length]}
      onClick={(e) => {
        e.stopPropagation();
        const b = filtered[e.instanceId];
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
      />
    </instancedMesh>
  );
}

function TinSurfaceMesh({ surface, wireframe, opacity, onSelect }) {
  const geometry = useMemo(() => {
    const verts = surface?.vertices || [];
    const tris = surface?.triangles || [];
    if (verts.length < 3 || tris.length < 1) return null;

    const positions = new Float32Array(verts.length * 3);
    for (let i = 0; i < verts.length; i++) {
      positions[i * 3] = verts[i][0] || 0;
      positions[i * 3 + 1] = verts[i][2] || 0;
      positions[i * 3 + 2] = verts[i][1] || 0;
    }
    const indices = new Uint32Array(tris.length * 3);
    for (let i = 0; i < tris.length; i++) {
      indices[i * 3] = tris[i][0];
      indices[i * 3 + 1] = tris[i][1];
      indices[i * 3 + 2] = tris[i][2];
    }
    const geom = new THREE.BufferGeometry();
    geom.setAttribute('position', new THREE.BufferAttribute(positions, 3));
    geom.setIndex(new THREE.BufferAttribute(indices, 1));
    geom.computeVertexNormals();
    return geom;
  }, [surface]);

  useEffect(() => {
    return () => {
      geometry?.dispose();
    };
  }, [geometry]);

  if (!geometry) return null;

  return (
    <mesh
      geometry={geometry}
      onClick={(e) => {
        e.stopPropagation();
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
        color={surface.surface_type === 'seam_roof' ? '#2d3748' : '#5e6b58'}
        wireframe={wireframe}
        transparent={opacity < 1}
        opacity={opacity}
        side={THREE.DoubleSide}
        roughness={0.85}
      />
    </mesh>
  );
}

function MiningBlockMesh({
  area,
  idx,
  selected,
  playbackState,
  wireframe,
  opacity,
  onSelect,
  onHoverPoint,
}) {
  const geom = area.geometry || {};
  const pos = Array.isArray(geom.position) ? geom.position : [(idx % 4) * 26 - 39, 0, Math.floor(idx / 4) * 26 - 26];
  const size = Array.isArray(geom.size) ? geom.size : [22, 8, 22];
  const elev = typeof area.elevation_rl === 'number' ? area.elevation_rl : pos[1];

  const meshColor = selected
    ? '#0a84ff'
    : playbackState === 'active'
      ? '#30d158'
      : playbackState === 'mined'
        ? '#475569'
        : area.is_locked
          ? '#6e7482'
          : idx % 3 === 0
            ? '#2d3748'
            : '#7c6f64';

  const effectiveOpacity = playbackState === 'mined' ? opacity * 0.25 : opacity;

  return (
    <mesh
      position={[pos[0], elev, pos[2]]}
      onClick={(e) => {
        e.stopPropagation();
        onSelect({
          type: 'Mining Block',
          id: area.area_id,
          label: area.name,
          data: {
            bench_level: area.bench_level,
            elevation_rl: area.elevation_rl,
            slices: area.slice_count,
            priority: area.priority,
            locked: area.is_locked,
          },
        });
      }}
      onPointerMove={(e) => {
        e.stopPropagation();
        onHoverPoint({ x: e.point.x, y: e.point.z, z: e.point.y });
      }}
    >
      <boxGeometry args={[size[0], size[1], size[2]]} />
      <meshStandardMaterial
        color={meshColor}
        wireframe={wireframe}
        transparent={effectiveOpacity < 1}
        opacity={effectiveOpacity}
        roughness={0.65}
        metalness={0.1}
      />
    </mesh>
  );
}

function BoreholeMesh({ collar, idx, selected, opacity, onSelect }) {
  const x = typeof collar.easting === 'number' ? collar.easting : (idx - 2) * 18;
  const z = typeof collar.northing === 'number' ? collar.northing : -45;
  const elev = typeof collar.elevation === 'number' ? collar.elevation : 0;
  const depth = Math.max(8, Math.min(120, collar.total_depth || 25));

  return (
    <group
      position={[x, elev, z]}
      onClick={(e) => {
        e.stopPropagation();
        onSelect({
          type: 'Borehole',
          id: collar.collar_id,
          label: collar.hole_id,
          data: {
            easting: collar.easting,
            northing: collar.northing,
            elevation: collar.elevation,
            total_depth_m: collar.total_depth,
          },
        });
      }}
    >
      <mesh position={[0, -depth / 2, 0]}>
        <cylinderGeometry args={[0.5, 0.5, depth, 10]} />
        <meshStandardMaterial
          color={selected ? '#0a84ff' : '#30d158'}
          transparent={opacity < 1}
          opacity={opacity}
        />
      </mesh>
      <mesh position={[0, 1.2, 0]}>
        <sphereGeometry args={[1.2, 12, 12]} />
        <meshStandardMaterial color={selected ? '#0a84ff' : '#f5f5f7'} />
      </mesh>
    </group>
  );
}

function StockpileMesh({ pile, idx, selected, wireframe, opacity, onSelect }) {
  const x = -65 + idx * 24;
  const z = 55;
  return (
    <mesh
      position={[x, 4, z]}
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
      <coneGeometry args={[10, 8, 16]} />
      <meshStandardMaterial
        color={selected ? '#0a84ff' : '#ff9f0a'}
        wireframe={wireframe}
        transparent={opacity < 1}
        opacity={opacity}
        roughness={0.8}
      />
    </mesh>
  );
}

function CadStringLines({ cadStrings, visible, opacity }) {
  const lines = useMemo(() => {
    if (!visible || !Array.isArray(cadStrings)) return [];
    return cadStrings
      .filter((s) => Array.isArray(s.vertex_data) && s.vertex_data.length >= 2)
      .map((s) => {
        const pts = s.vertex_data.map((v) => new THREE.Vector3(v[0] || 0, v[2] || 0, v[1] || 0));
        const geometry = new THREE.BufferGeometry().setFromPoints(pts);
        const material = new THREE.LineBasicMaterial({
          color: s.color || '#38bdf8',
          transparent: opacity < 1,
          opacity,
        });
        return { id: s.string_id, object: new THREE.Line(geometry, material), geometry, material };
      });
  }, [cadStrings, visible, opacity]);

  useEffect(() => {
    return () => {
      for (const l of lines) {
        l.geometry.dispose();
        l.material.dispose();
      }
    };
  }, [lines]);

  return (
    <group>
      {lines.map((l) => (
        <primitive key={l.id} object={l.object} />
      ))}
    </group>
  );
}

function MeasureLineOverlay({ points }) {
  const lineObj = useMemo(() => {
    if (points.length !== 2) return null;
    const p1 = new THREE.Vector3(points[0].x, points[0].z, points[0].y);
    const p2 = new THREE.Vector3(points[1].x, points[1].z, points[1].y);
    const geom = new THREE.BufferGeometry().setFromPoints([p1, p2]);
    const mat = new THREE.LineBasicMaterial({ color: '#ff9f0a' });
    return { line: new THREE.Line(geom, mat), geom, mat };
  }, [points]);

  useEffect(() => {
    return () => {
      lineObj?.geom?.dispose();
      lineObj?.mat?.dispose();
    };
  }, [lineObj]);

  return (
    <group>
      {points.map((pt, i) => (
        <mesh key={i} position={[pt.x, pt.z, pt.y]}>
          <sphereGeometry args={[1.1, 12, 12]} />
          <meshStandardMaterial color="#ff9f0a" />
        </mesh>
      ))}
      {lineObj && <primitive object={lineObj.line} />}
    </group>
  );
}

export default function Viewport3DPanel() {
  const { currentSiteId } = useSite();
  const controlsRef = useRef(null);

  const layers = useWorkspaceStore((s) => s.layers);
  const cadTool = useWorkspaceStore((s) => s.cadTool);
  const displayMode = useWorkspaceStore((s) => s.displayMode);
  const colorBy = useWorkspaceStore((s) => s.colorBy);
  const cameraPreset = useWorkspaceStore((s) => s.cameraPreset);
  const setCameraPreset = useWorkspaceStore((s) => s.setCameraPreset);
  const setCursorCoords = useWorkspaceStore((s) => s.setCursorCoords);
  const sectionPlane = useWorkspaceStore((s) => s.sectionPlane);
  const setSectionPlane = useWorkspaceStore((s) => s.setSectionPlane);
  const measurePoints = useWorkspaceStore((s) => s.measurePoints);
  const addMeasurePoint = useWorkspaceStore((s) => s.addMeasurePoint);
  const clearMeasurePoints = useWorkspaceStore((s) => s.clearMeasurePoints);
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
    boreholes: [],
    surfaces: [],
    stockpiles: [],
    cadStrings: [],
    blocks: [],
    blockSize: { x: 10, y: 10, z: 5 },
    scheduledAreaPeriod: {},
  });
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!currentSiteId) {
      return undefined;
    }
    let cancelled = false;
    Promise.resolve().then(() => {
      if (!cancelled) setLoading(true);
    });
    Promise.allSettled([
      configAPI.getActivityAreas(currentSiteId),
      boreholeAPI.list(currentSiteId),
      surfaceAPI.listBySite(currentSiteId),
      stockpileAPI.list(currentSiteId),
      cadStringAPI.listBySite(currentSiteId),
      blockModelAPI.listBySite(currentSiteId),
      calendarAPI.getCalendars(currentSiteId),
      activeScheduleVersionId ? scheduleAPI.getTasks(activeScheduleVersionId) : Promise.resolve([]),
    ])
      .then(async ([areasRes, bhRes, surfRes, spRes, strRes, bmRes, calRes, tasksRes]) => {
        if (cancelled) return;
        const surfList = surfRes.status === 'fulfilled' && Array.isArray(surfRes.value) ? surfRes.value : [];
        const detailedSurfaces = await Promise.all(
          surfList.slice(0, 4).map((s) => surfaceAPI.get(s.surface_id).catch(() => null))
        );

        const bmList = bmRes.status === 'fulfilled' && Array.isArray(bmRes.value) ? bmRes.value : [];
        let blocks = [];
        let blockSize = { x: 10, y: 10, z: 5 };
        if (bmList.length > 0) {
          blockSize = bmList[0].block_size || blockSize;
          blocks = await blockModelAPI.getVisualization(bmList[0].model_id).catch(() => []);
        }

        const cals = calRes.status === 'fulfilled' && Array.isArray(calRes.value) ? calRes.value : [];
        let periodIdxMap = {};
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

        if (cancelled) return;
        setSceneData({
          areas: areasRes.status === 'fulfilled' && Array.isArray(areasRes.value) ? areasRes.value : [],
          boreholes: bhRes.status === 'fulfilled' && Array.isArray(bhRes.value) ? bhRes.value : [],
          surfaces: detailedSurfaces.filter(Boolean),
          stockpiles: spRes.status === 'fulfilled' && Array.isArray(spRes.value) ? spRes.value : [],
          cadStrings: strRes.status === 'fulfilled' && Array.isArray(strRes.value) ? strRes.value : [],
          blocks: Array.isArray(blocks) ? blocks : [],
          blockSize,
          scheduledAreaPeriod,
        });
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [currentSiteId, sceneRevision, activeScheduleVersionId]);

  const activeSceneData = currentSiteId
    ? sceneData
    : {
        areas: [],
        boreholes: [],
        surfaces: [],
        stockpiles: [],
        cadStrings: [],
        blocks: [],
        blockSize: { x: 10, y: 10, z: 5 },
        scheduledAreaPeriod: {},
      };

  useEffect(() => {
    const ctrl = controlsRef.current;
    const preset = CAMERA_PRESETS[cameraPreset];
    if (!ctrl || !preset) return;
    ctrl.object.position.set(...preset.position);
    ctrl.target.set(...preset.target);
    ctrl.update();
  }, [cameraPreset]);

  useEffect(() => {
    if (!isPlaying) return undefined;
    const timer = setInterval(() => {
      setActivePeriodIndex((activePeriodIndex + 1) % 14);
    }, 1000);
    return () => clearInterval(timer);
  }, [isPlaying, activePeriodIndex, setActivePeriodIndex]);

  const wireframe = displayMode === 'wireframe';
  const totalEntities =
    activeSceneData.areas.length +
    activeSceneData.boreholes.length +
    activeSceneData.surfaces.length +
    activeSceneData.stockpiles.length +
    activeSceneData.cadStrings.length +
    activeSceneData.blocks.length;

  const measureStats = useMemo(() => {
    if (measurePoints.length !== 2) return null;
    const [a, b] = measurePoints;
    const dx = b.x - a.x;
    const dy = b.y - a.y;
    const dz = b.z - a.z;
    const horiz = Math.hypot(dx, dy);
    const slope = Math.hypot(horiz, dz);
    return { horiz, slope, dz };
  }, [measurePoints]);

  const handleEntityOrMeasureSelect = (entity) => {
    if (cadTool === 'measure' && entity?.data) {
      const x = entity.data.easting_x ?? entity.data.easting ?? 0;
      const y = entity.data.northing_y ?? entity.data.northing ?? 0;
      const z = entity.data.elevation_z ?? entity.data.elevation_rl ?? entity.data.elevation ?? 0;
      addMeasurePoint({ x, y, z });
      return;
    }
    setSelectedEntity(entity);
  };

  return (
    <div className="relative flex h-full w-full flex-col bg-[var(--viewport-bg)] overflow-hidden">
      {/* Top-Left ViewCube & Preset Bar */}
      <div className="pointer-events-auto absolute left-3 top-3 z-10 flex items-center gap-1 rounded-lg border border-[var(--border-strong)] bg-[var(--surface-1)]/90 backdrop-blur-md p-1 text-[11px] shadow-md">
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
          onClick={bumpSceneRevision}
          title="Refresh 3D spatial layers"
          className="ml-1 rounded p-1 text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
        >
          <RefreshCw className={`h-3 w-3 ${loading ? 'animate-spin' : ''}`} />
        </button>
      </div>

      {/* Top-Right Scene Entity Summary */}
      <div className="pointer-events-none absolute right-3 top-3 z-10 rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-1)]/85 backdrop-blur-md px-2.5 py-1 text-[11px] text-[var(--text-secondary)] tabular-nums">
        {currentSiteId
          ? `Blocks: ${activeSceneData.blocks.length} · Areas: ${activeSceneData.areas.length} · BH: ${activeSceneData.boreholes.length} · Surfaces: ${activeSceneData.surfaces.length}`
          : 'No active site selected'}
      </div>

      {/* Interactive Section Plane Controls */}
      {cadTool === 'section' && (
        <div className="pointer-events-auto absolute left-3 top-12 z-10 flex items-center gap-2 rounded-lg border border-[var(--border-strong)] bg-[var(--surface-1)]/92 backdrop-blur-md px-3 py-1.5 text-[11px] shadow-md">
          <label className="flex items-center gap-1.5 font-medium">
            <input
              type="checkbox"
              checked={sectionPlane.enabled}
              onChange={(e) => setSectionPlane({ enabled: e.target.checked })}
              className="accent-[var(--accent-primary)]"
            />
            Section Slice
          </label>
          <select
            aria-label="Section axis"
            value={sectionPlane.axis}
            onChange={(e) => setSectionPlane({ axis: e.target.value })}
            className="h-5 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1 text-[11px]"
          >
            <option value="z">Z (Bench)</option>
            <option value="x">X (East)</option>
            <option value="y">Y (North)</option>
          </select>
          <input
            type="range"
            aria-label="Section offset"
            min={-500}
            max={2500}
            step={5}
            value={sectionPlane.offset}
            onChange={(e) => setSectionPlane({ offset: Number(e.target.value) })}
            className="w-24 accent-[var(--accent-primary)]"
          />
          <span className="tabular-nums text-[var(--text-secondary)]">{sectionPlane.offset}m</span>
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
                <strong>{measureStats.dz.toFixed(2)}m</strong>
              </span>
              <button
                type="button"
                onClick={clearMeasurePoints}
                className="text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                aria-label="Clear measurement"
              >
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
            <div className="text-xs font-semibold text-[var(--text-primary)]">
              Empty Model Space
            </div>
            <p className="mt-1 text-[11px] text-[var(--text-secondary)] leading-relaxed">
              This mine site has no spatial geometry loaded yet. Use the Geology & Block Model tray below to import boreholes, build a 3D block model, or run Kriging estimation.
            </p>
          </div>
        </div>
      )}

      {/* 3D WebGL Canvas */}
      <div className="flex-1 min-h-0">
        <Canvas
          camera={{ position: CAMERA_PRESETS.iso.position, fov: 45, near: 0.5, far: 8000 }}
          onPointerMissed={() => setSelectedEntity(null)}
        >
          <ambientLight intensity={0.65} />
          <hemisphereLight args={['#e2e8f0', '#1e293b', 0.55]} />
          <directionalLight position={[120, 200, 90]} intensity={0.95} />

          <Grid
            args={[400, 400]}
            cellSize={10}
            cellThickness={0.5}
            sectionSize={50}
            sectionThickness={1}
            fadeDistance={500}
            cellColor="#2a3140"
            sectionColor="#3f4a5e"
          />

          <mesh
            rotation={[-Math.PI / 2, 0, 0]}
            position={[0, -0.05, 0]}
            onPointerMove={(e) => setCursorCoords({ x: e.point.x, y: e.point.z, z: e.point.y })}
            onClick={(e) => {
              if (cadTool === 'measure') {
                e.stopPropagation();
                addMeasurePoint({ x: e.point.x, y: e.point.z, z: e.point.y });
              }
            }}
          >
            <planeGeometry args={[1200, 1200]} />
            <meshBasicMaterial transparent opacity={0} depthWrite={false} />
          </mesh>

          {layers.topography?.visible &&
            activeSceneData.surfaces.map((surf) => (
              <TinSurfaceMesh
                key={surf.surface_id}
                surface={surf}
                wireframe={wireframe}
                opacity={layers.topography.opacity}
                onSelect={handleEntityOrMeasureSelect}
              />
            ))}

          {layers.blockModel?.visible && (
            <InstancedBlockModel
              blocks={activeSceneData.blocks}
              blockSize={activeSceneData.blockSize}
              colorBy={colorBy}
              opacity={layers.blockModel.opacity}
              wireframe={wireframe}
              sectionPlane={sectionPlane}
              onSelect={handleEntityOrMeasureSelect}
            />
          )}

          {layers.miningBlocks?.visible &&
            activeSceneData.areas.map((area, idx) => {
              const pSet = activeSceneData.scheduledAreaPeriod?.[area.area_id];
              let playbackState = 'future';
              if (pSet && pSet.size > 0) {
                if (pSet.has(activePeriodIndex)) {
                  playbackState = 'active';
                } else {
                  const maxScheduled = Math.max(...pSet);
                  if (maxScheduled < activePeriodIndex) {
                    playbackState = 'mined';
                  }
                }
              }
              return (
                <MiningBlockMesh
                  key={area.area_id || idx}
                  area={area}
                  idx={idx}
                  selected={selectedEntity?.id === area.area_id}
                  playbackState={playbackState}
                  wireframe={wireframe}
                  opacity={layers.miningBlocks.opacity}
                  onSelect={handleEntityOrMeasureSelect}
                  onHoverPoint={setCursorCoords}
                />
              );
            })}

          {layers.boreholes?.visible &&
            activeSceneData.boreholes.map((bh, idx) => (
              <BoreholeMesh
                key={bh.collar_id || idx}
                collar={bh}
                idx={idx}
                selected={selectedEntity?.id === bh.collar_id}
                opacity={layers.boreholes.opacity}
                onSelect={handleEntityOrMeasureSelect}
              />
            ))}

          {layers.stockpiles?.visible &&
            activeSceneData.stockpiles.map((sp, idx) => (
              <StockpileMesh
                key={sp.node_id || sp.config_id || idx}
                pile={sp}
                idx={idx}
                selected={selectedEntity?.id === (sp.node_id || sp.config_id)}
                wireframe={wireframe}
                opacity={layers.stockpiles.opacity}
                onSelect={handleEntityOrMeasureSelect}
              />
            ))}

          <CadStringLines
            cadStrings={activeSceneData.cadStrings}
            visible={layers.cadStrings?.visible}
            opacity={layers.cadStrings?.opacity ?? 1}
          />

          <MeasureLineOverlay points={measurePoints} />

          <OrbitControls ref={controlsRef} makeDefault enableDamping dampingFactor={0.08} />
        </Canvas>
      </div>

      {/* Bottom Floating Period Playback Scrubber */}
      <div className="pointer-events-auto absolute bottom-3 left-1/2 z-10 -translate-x-1/2 flex items-center gap-2 rounded-full border border-[var(--border-strong)] bg-[var(--surface-1)]/92 backdrop-blur-md px-3 py-1.5 text-xs shadow-lg">
        <button
          type="button"
          onClick={() => setActivePeriodIndex(Math.max(0, activePeriodIndex - 1))}
          aria-label="Previous period"
          className="text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
        >
          <SkipBack className="h-3.5 w-3.5" />
        </button>
        <button
          type="button"
          onClick={() => setIsPlaying(!isPlaying)}
          aria-label={isPlaying ? 'Pause schedule playback' : 'Play schedule playback'}
          className="flex h-6 w-6 items-center justify-center rounded-full bg-[var(--accent-primary)] text-white hover:bg-[var(--accent-hover)]"
        >
          {isPlaying ? <Pause className="h-3 w-3" /> : <Play className="h-3 w-3 ml-0.5" />}
        </button>
        <button
          type="button"
          onClick={() => setActivePeriodIndex(activePeriodIndex + 1)}
          aria-label="Next period"
          className="text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
        >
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
