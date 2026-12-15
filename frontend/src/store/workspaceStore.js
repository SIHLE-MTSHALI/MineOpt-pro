import { create } from 'zustand';

export const DEFAULT_LAYERS = {
  topography: { id: 'topography', label: 'Topography TIN', visible: true, opacity: 0.9, active: false, group: 'Geology' },
  boreholes: { id: 'boreholes', label: 'Borehole Collars & Traces', visible: true, opacity: 1.0, active: false, group: 'Geology' },
  blockModel: { id: 'blockModel', label: '3D Block Model', visible: true, opacity: 0.85, active: false, group: 'Geology' },
  cadStrings: { id: 'cadStrings', label: 'CAD Strings & Polygons', visible: true, opacity: 1.0, active: true, group: 'Design' },
  miningBlocks: { id: 'miningBlocks', label: 'Mining Areas & Benches', visible: true, opacity: 0.95, active: false, group: 'Schedule' },
  stockpiles: { id: 'stockpiles', label: 'ROM & Product Stockpiles', visible: true, opacity: 1.0, active: false, group: 'Flow & Plant' },
};

const getInitialTheme = () => {
  if (typeof window !== 'undefined') {
    return localStorage.getItem('mineopt_theme') || 'dark';
  }
  return 'dark';
};

export const useWorkspaceStore = create((set) => ({
  theme: getInitialTheme(),
  activeMode: 'geology', // 'geology' | 'schedule' | 'flow' | 'shifts'
  cadTool: 'orbit', // 'select' | 'orbit' | 'measure' | 'section' | 'draw-string' | 'slice-bench'
  displayMode: 'solid', // 'solid' | 'wireframe' | 'shaded-edges'
  snapMode: 'vertex', // 'vertex' | 'edge' | 'grid' | 'off'
  colorBy: 'material', // 'material' | 'period' | 'ash' | 'cv' | 'resource'
  cameraPreset: 'iso', // 'iso' | 'plan' | 'north' | 'east'
  cursorCoords: { x: 0, y: 0, z: 0 },
  sectionPlane: { enabled: false, axis: 'z', offset: 0 },
  measurePoints: [],
  sceneRevision: 0,
  layers: DEFAULT_LAYERS,
  selectedEntity: null, // { type, id, label, data }
  activeScheduleVersionId: null,
  activePeriodIndex: 0,
  isPlaying: false,
  playbackSpeed: 1,

  setTheme: (theme) => {
    if (typeof window !== 'undefined') {
      localStorage.setItem('mineopt_theme', theme);
      document.documentElement.setAttribute('data-theme', theme);
    }
    set({ theme });
  },
  toggleTheme: () =>
    set((state) => {
      const next = state.theme === 'dark' ? 'light' : 'dark';
      if (typeof window !== 'undefined') {
        localStorage.setItem('mineopt_theme', next);
        document.documentElement.setAttribute('data-theme', next);
      }
      return { theme: next };
    }),
  setActiveMode: (activeMode) => set({ activeMode }),
  setCadTool: (cadTool) => set({ cadTool }),
  setDisplayMode: (displayMode) => set({ displayMode }),
  setSnapMode: (snapMode) => set({ snapMode }),
  setColorBy: (colorBy) => set({ colorBy }),
  setCameraPreset: (cameraPreset) => set({ cameraPreset }),
  setCursorCoords: (cursorCoords) => set({ cursorCoords }),
  setSectionPlane: (patch) =>
    set((state) => ({ sectionPlane: { ...state.sectionPlane, ...patch } })),
  toggleLayer: (layerId) =>
    set((state) => {
      const cur = state.layers[layerId];
      if (!cur) return state;
      return {
        layers: {
          ...state.layers,
          [layerId]: { ...cur, visible: !cur.visible },
        },
      };
    }),
  setLayerOpacity: (layerId, opacity) =>
    set((state) => {
      const cur = state.layers[layerId];
      if (!cur) return state;
      return {
        layers: {
          ...state.layers,
          [layerId]: { ...cur, opacity },
        },
      };
    }),
  setActiveLayer: (layerId) =>
    set((state) => {
      const next = {};
      for (const [k, v] of Object.entries(state.layers)) {
        next[k] = { ...v, active: k === layerId };
      }
      return { layers: next };
    }),
  setSelectedEntity: (selectedEntity) => set({ selectedEntity }),
  bumpSceneRevision: () => set((state) => ({ sceneRevision: state.sceneRevision + 1 })),
  addMeasurePoint: (pt) =>
    set((state) => ({
      measurePoints: state.measurePoints.length >= 2 ? [pt] : [...state.measurePoints, pt],
    })),
  clearMeasurePoints: () => set({ measurePoints: [] }),
  setActiveScheduleVersionId: (activeScheduleVersionId) => set({ activeScheduleVersionId }),
  setActivePeriodIndex: (activePeriodIndex) => set({ activePeriodIndex }),
  setIsPlaying: (isPlaying) => set({ isPlaying }),
  setPlaybackSpeed: (playbackSpeed) => set({ playbackSpeed }),
}));
