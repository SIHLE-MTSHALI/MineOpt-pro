import React, { useEffect, useMemo, useRef, useState } from 'react';
import * as THREE from 'three';
import { Canvas } from '@react-three/fiber';
import { Grid, OrbitControls } from '@react-three/drei';
import { acceleratedRaycast, computeBoundsTree, disposeBoundsTree } from 'three-mesh-bvh';
import { Pause, Play, RefreshCw, SkipBack, SkipForward } from 'lucide-react';
import {
  boreholeAPI,
  cadStringAPI,
  configAPI,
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

function MiningBlockMesh({ area, idx, selected, wireframe, opacity, onSelect, onHoverPoint }) {
  const geom = area.geometry || {};
  const pos = Array.isArray(geom.position) ? geom.position : [(idx % 4) * 26 - 39, 0, Math.floor(idx / 4) * 26 - 26];
  const size = Array.isArray(geom.size) ? geom.size : [22, 8, 22];
  const elev = typeof area.elevation_rl === 'number' ? area.elevation_rl * 0.1 : pos[1];

  const meshColor = selected
    ? '#0a84ff'
    : area.is_locked
      ? '#6e7482'
      : idx % 3 === 0
        ? '#2d3748'
        : '#7c6f64';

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
        transparent={opacity < 1}
        opacity={opacity}
        roughness={0.65}
        metalness={0.1}
      />
    </mesh>
  );
}

function BoreholeMesh({ collar, idx, selected, opacity, onSelect }) {
  const x = typeof collar.easting === 'number' ? (collar.easting % 200) - 100 : (idx - 2) * 18;
  const z = typeof collar.northing === 'number' ? (collar.northing % 200) - 100 : -45;
  const depth = Math.max(8, Math.min(40, (collar.total_depth || 25) * 0.6));

  return (
    <group
      position={[x, 0, z]}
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

export default function Viewport3DPanel() {
  const { currentSiteId } = useSite();
  const controlsRef = useRef(null);

  const layers = useWorkspaceStore((s) => s.layers);
  const displayMode = useWorkspaceStore((s) => s.displayMode);
  const cameraPreset = useWorkspaceStore((s) => s.cameraPreset);
  const setCameraPreset = useWorkspaceStore((s) => s.setCameraPreset);
  const setCursorCoords = useWorkspaceStore((s) => s.setCursorCoords);
  const selectedEntity = useWorkspaceStore((s) => s.selectedEntity);
  const setSelectedEntity = useWorkspaceStore((s) => s.setSelectedEntity);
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
  });
  const [loading, setLoading] = useState(false);
  const [reloadTick, setReloadTick] = useState(0);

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
    ])
      .then(([areasRes, bhRes, surfRes, spRes, strRes]) => {
        if (cancelled) return;
        setSceneData({
          areas: areasRes.status === 'fulfilled' && Array.isArray(areasRes.value) ? areasRes.value : [],
          boreholes: bhRes.status === 'fulfilled' && Array.isArray(bhRes.value) ? bhRes.value : [],
          surfaces: surfRes.status === 'fulfilled' && Array.isArray(surfRes.value) ? surfRes.value : [],
          stockpiles: spRes.status === 'fulfilled' && Array.isArray(spRes.value) ? spRes.value : [],
          cadStrings: strRes.status === 'fulfilled' && Array.isArray(strRes.value) ? strRes.value : [],
        });
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [currentSiteId, reloadTick]);

  const activeSceneData = currentSiteId
    ? sceneData
    : { areas: [], boreholes: [], surfaces: [], stockpiles: [], cadStrings: [] };

  // Apply camera preset transitions cleanly
  useEffect(() => {
    const ctrl = controlsRef.current;
    const preset = CAMERA_PRESETS[cameraPreset];
    if (!ctrl || !preset) return;
    ctrl.object.position.set(...preset.position);
    ctrl.target.set(...preset.target);
    ctrl.update();
  }, [cameraPreset]);

  // Period playback timer with strict cleanup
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
    activeSceneData.cadStrings.length;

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
          onClick={() => setReloadTick((t) => t + 1)}
          title="Refresh 3D spatial layers"
          className="ml-1 rounded p-1 text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
        >
          <RefreshCw className={`h-3 w-3 ${loading ? 'animate-spin' : ''}`} />
        </button>
      </div>

      {/* Top-Right Scene Entity Summary */}
      <div className="pointer-events-none absolute right-3 top-3 z-10 rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-1)]/85 backdrop-blur-md px-2.5 py-1 text-[11px] text-[var(--text-secondary)] tabular-nums">
        {currentSiteId
          ? `Blocks: ${activeSceneData.areas.length} · BH: ${activeSceneData.boreholes.length} · Surfaces: ${activeSceneData.surfaces.length} · Stockpiles: ${activeSceneData.stockpiles.length}`
          : 'No active site selected'}
      </div>

      {/* Empty-Site Onboarding Overlay (No Fake Demo Objects) */}
      {!loading && currentSiteId && totalEntities === 0 && (
        <div className="pointer-events-none absolute inset-0 z-10 flex items-center justify-center">
          <div className="rounded-xl border border-[var(--border-strong)] bg-[var(--surface-1)]/90 backdrop-blur-md px-5 py-4 text-center max-w-sm shadow-lg">
            <div className="text-xs font-semibold text-[var(--text-primary)]">
              Empty Model Space
            </div>
            <p className="mt-1 text-[11px] text-[var(--text-secondary)] leading-relaxed">
              This mine site has no spatial geometry loaded yet. Import boreholes, topography surfaces, or seed a site via the CLI to populate the 3D CAD viewport.
            </p>
          </div>
        </div>
      )}

      {/* 3D WebGL Canvas */}
      <div className="flex-1 min-h-0">
        <Canvas
          camera={{ position: CAMERA_PRESETS.iso.position, fov: 45, near: 0.5, far: 4000 }}
          onPointerMissed={() => setSelectedEntity(null)}
        >
          <ambientLight intensity={0.65} />
          <hemisphereLight args={['#e2e8f0', '#1e293b', 0.55]} />
          <directionalLight position={[80, 140, 60]} intensity={0.95} />

          {/* Ground CAD Reference Grid + Raycast Plane */}
          <Grid
            args={[300, 300]}
            cellSize={10}
            cellThickness={0.5}
            sectionSize={50}
            sectionThickness={1}
            fadeDistance={350}
            cellColor="#2a3140"
            sectionColor="#3f4a5e"
          />

          <mesh
            rotation={[-Math.PI / 2, 0, 0]}
            position={[0, -0.05, 0]}
            onPointerMove={(e) => setCursorCoords({ x: e.point.x, y: e.point.z, z: e.point.y })}
          >
            <planeGeometry args={[600, 600]} />
            <meshBasicMaterial transparent opacity={0} depthWrite={false} />
          </mesh>

          {layers.miningBlocks?.visible &&
            activeSceneData.areas.map((area, idx) => (
              <MiningBlockMesh
                key={area.area_id || idx}
                area={area}
                idx={idx}
                selected={selectedEntity?.id === area.area_id}
                wireframe={wireframe}
                opacity={layers.miningBlocks.opacity}
                onSelect={setSelectedEntity}
                onHoverPoint={setCursorCoords}
              />
            ))}

          {layers.boreholes?.visible &&
            activeSceneData.boreholes.map((bh, idx) => (
              <BoreholeMesh
                key={bh.collar_id || idx}
                collar={bh}
                idx={idx}
                selected={selectedEntity?.id === bh.collar_id}
                opacity={layers.boreholes.opacity}
                onSelect={setSelectedEntity}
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
                onSelect={setSelectedEntity}
              />
            ))}

          <CadStringLines
            cadStrings={activeSceneData.cadStrings}
            visible={layers.cadStrings?.visible}
            opacity={layers.cadStrings?.opacity ?? 1}
          />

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
