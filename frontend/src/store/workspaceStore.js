import { create } from 'zustand';

export const DEFAULT_LAYERS = {
  topography: { id: 'topography', label: 'Topography TIN', visible: true, opacity: 0.9, active: false, group: 'Geology' },
  aerialImagery: { id: 'aerialImagery', label: 'Aerial Orthophoto', visible: true, opacity: 0.88, active: false, group: 'Geology' },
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
  activeMode: 'geology', // 'geology' | 'schedule' | 'haulage' | 'flow' | 'shifts' | 'reconciliation' | 'admin'
  workflowStage: 'geomodel', // 'data' | 'geomodel' | 'design' | 'schedule' | 'ops'
  layoutPreset: 'split', // 'split' | 'cad-focus' | 'workbench-focus'
  cadTool: 'orbit', // 'select' | 'orbit' | 'measure' | 'section' | 'draw-string' | 'slice-bench'
  displayMode: 'solid', // 'solid' | 'wireframe' | 'shaded-edges'
  snapMode: 'vertex', // 'vertex' | 'edge' | 'grid' | 'off'
  colorBy: 'material', // 'material' | 'period' | 'ash' | 'cv' | 'resource'
  cameraPreset: 'iso', // 'iso' | 'plan' | 'north' | 'east'
  verticalExaggeration: 3, // 1..10x Z exaggeration
  showCoordinateGrid: true,
  showBoreholeLabels: true,
  showContours: true,
  activeContours: null, // { attribute, seam_name, unit, min_val, max_val, contours: [...] }
  clippingBox: { enabled: false, mode: 'ew', positionPct: 50, thicknessM: 250 },
  inspectedBoreholeId: null,
  cursorCoords: { x: 0, y: 0, z: 0 },
  worldOrigin: { x: 0, y: 0, z: 0 },
  sectionPlane: { enabled: false, axis: 'z', offset: 0 },
  sectionLine: null, // { start: [x,y], end: [x,y], swathWidth: 40 }
  draftStringPoints: [], // [[x,y,z], ...]
  draftStringType: 'pit_boundary',
  draftClosed: true,
  snapIndicator: null,
  measurePoints: [],
  sceneRevision: 0,
  undoStack: [],
  redoStack: [],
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
  setActiveMode: (activeMode) =>
    set((state) => {
      const modeToStage = {
        geology: state.workflowStage === 'data' ? 'data' : 'geomodel',
        design: 'design',
        schedule: 'schedule',
        haulage: 'schedule',
        flow: 'ops',
        shifts: 'ops',
        reconciliation: 'ops',
        admin: 'ops',
      };
      return { activeMode, workflowStage: modeToStage[activeMode] || 'geomodel' };
    }),
  setWorkflowStage: (workflowStage) => {
    const stageToMode = {
      data: 'geology',
      geomodel: 'geology',
      design: 'design',
      schedule: 'schedule',
      ops: 'flow',
    };
    set({ workflowStage, activeMode: stageToMode[workflowStage] || 'geology' });
  },
  setLayoutPreset: (layoutPreset) => set({ layoutPreset }),
  setVerticalExaggeration: (verticalExaggeration) =>
    set({ verticalExaggeration: Math.max(1, Math.min(10, Number(verticalExaggeration) || 1)) }),
  toggleCoordinateGrid: () => set((s) => ({ showCoordinateGrid: !s.showCoordinateGrid })),
  toggleBoreholeLabels: () => set((s) => ({ showBoreholeLabels: !s.showBoreholeLabels })),
  toggleContours: () => set((s) => ({ showContours: !s.showContours })),
  setActiveContours: (activeContours) => set({ activeContours }),
  setClippingBox: (patch) =>
    set((s) => ({ clippingBox: { ...s.clippingBox, ...patch } })),
  setInspectedBoreholeId: (inspectedBoreholeId) => set({ inspectedBoreholeId }),
  setCadTool: (cadTool) => set({ cadTool }),
  setDisplayMode: (displayMode) => set({ displayMode }),
  setSnapMode: (snapMode) => set({ snapMode }),
  setColorBy: (colorBy) => set({ colorBy }),
  setCameraPreset: (cameraPreset) => set({ cameraPreset }),
  setCursorCoords: (cursorCoords) => set({ cursorCoords }),
  setWorldOrigin: (worldOrigin) => set({ worldOrigin }),
  setSnapIndicator: (snapIndicator) => set({ snapIndicator }),
  setSectionLine: (sectionLine) => set({ sectionLine }),
  addDraftPoint: (pt) =>
    set((state) => ({ draftStringPoints: [...state.draftStringPoints, pt] })),
  popDraftPoint: () =>
    set((state) => ({ draftStringPoints: state.draftStringPoints.slice(0, -1) })),
  clearDraftPoints: () => set({ draftStringPoints: [] }),
  setDraftStringType: (draftStringType) => set({ draftStringType }),
  setDraftClosed: (draftClosed) => set({ draftClosed }),
  pushUndoAction: (entry) =>
    set((state) => ({ undoStack: [...state.undoStack.slice(-29), entry], redoStack: [] })),
  popUndoAction: () => {
    let entry = null;
    set((state) => {
      if (state.undoStack.length === 0) return state;
      entry = state.undoStack[state.undoStack.length - 1];
      return {
        undoStack: state.undoStack.slice(0, -1),
        redoStack: [...state.redoStack, entry],
      };
    });
    return entry;
  },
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
