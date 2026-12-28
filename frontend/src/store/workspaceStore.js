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

const savedViewsStorageKey = (userId = 'anon') =>
  `mineopt_saved_views:${String(userId || 'anon')}`;

const loadSavedViews = (userId = 'anon') => {
  if (typeof window === 'undefined') return {};
  try {
    // Purge legacy un-scoped global key to prevent cross-user leakage (UI-02)
    localStorage.removeItem('mineopt_saved_views');
    return JSON.parse(localStorage.getItem(savedViewsStorageKey(userId)) || '{}');
  } catch {
    return {};
  }
};

const cloneDefaultLayers = () =>
  Object.fromEntries(
    Object.entries(DEFAULT_LAYERS).map(([key, layer]) => [key, { ...layer }])
  );

export const createSiteScopedDefaults = () => ({
  activeSubTabIntent: null, // { mode, subTab, seq }
  blastPreviewHoles: [],
  customHeatmapData: null,
  cadTool: 'orbit', // 'select' | 'orbit' | 'measure' | 'section' | 'draw-string' | 'slice-bench'
  viewMode: 'pit', // 'pit' | 'xray' | 'heatmap' | 'fence' | 'lease'
  show3DFence: false,
  sceneCatalog: { surfaces: [], counts: { boreholes: 0, areas: 0, blocks: 0, surfaces: 0, reliefM: 0 } },
  hiddenSurfaceIds: {},
  surfaceOpacities: {},
  cameraFocusRequest: null,
  activeContours: null, // { attribute, seam_name, unit, min_val, max_val, contours: [...] }
  clippingBox: { enabled: false, mode: 'ew', positionPct: 50, thicknessM: 250 },
  inspectedBoreholeId: null,
  cursorCoords: { x: 0, y: 0, z: 0 },
  cursorMeta: { inViewport: false, source: 'idle', snapped: false, snapKind: null, hasValue: false },
  worldOrigin: { x: 0, y: 0, z: 0 },
  sectionPlane: { enabled: false, axis: 'z', offset: 0 },
  sectionLine: null, // { start: [x,y], end: [x,y], swathWidth: 40 }
  draftStringPoints: [], // [[x,y,z], ...]
  snapIndicator: null,
  measurePoints: [],
  undoStack: [],
  redoStack: [],
  layers: cloneDefaultLayers(),
  selectedEntity: null, // { type, id, label, data }
  activeScheduleVersionId: null,
  activeCalendarId: null,
  activePeriodIndex: 0,
  activePeriodId: null,
  isPlaying: false,
  minedOutStyle: 'eop_void', // 'eop_void' | 'ghost' | 'sequence_wave'
  isolateActiveBench: false,
  showEopSurface: false,
});

export const SITE_SCOPED_RESET_KEYS = Object.freeze(Object.keys(createSiteScopedDefaults()));

export const useWorkspaceStore = create((set) => ({
  theme: getInitialTheme(),
  activeMode: 'geology', // 'cad' | 'geology' | 'design' | 'schedule' | 'haulage' | 'flow' | 'budget' | 'shifts' | 'reconciliation' | 'admin'
  workflowStage: 'geomodel', // 'data' | 'geomodel' | 'design' | 'schedule' | 'plant' | 'budget' | 'ops'
  workflowGuideOpen: false,
  commandPaletteOpen: false,
  savedViewsUserId: 'anon',
  savedViewsBySite: {},
  layoutPreset: 'split', // 'split' | 'split-section' | 'cad-focus' | 'workbench-focus'
  displayMode: 'shaded-edges', // 'solid' | 'wireframe' | 'shaded-edges'
  snapMode: 'vertex', // 'vertex' | 'edge' | 'grid' | 'off'
  colorBy: 'progress', // 'progress' | 'material' | 'period' | 'ash' | 'cv' | 'resource'
  cameraPreset: 'iso', // 'iso' | 'plan' | 'north' | 'east'
  heatmapAttribute: 'strip_ratio', // 'strip_ratio' | 'overburden_m' | 'thickness_m' | 'ash_pct' | 'cv_mj_kg'
  verticalExaggeration: 3, // 1..10x Z exaggeration
  showCoordinateGrid: true,
  showBoreholeLabels: true,
  showContours: true,
  draftStringType: 'pit_boundary',
  draftClosed: true,
  sceneRevision: 0,
  playbackSpeed: 1,
  ...createSiteScopedDefaults(),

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
        cad: 'data',
        geology: state.workflowStage === 'data' ? 'data' : 'geomodel',
        design: 'design',
        schedule: 'schedule',
        haulage: 'schedule',
        flow: 'plant',
        budget: 'budget',
        shifts: 'ops',
        reconciliation: 'ops',
        admin: 'ops',
      };
      return { activeMode, workflowStage: modeToStage[activeMode] || 'geomodel' };
    }),
  setWorkflowStage: (workflowStage) => {
    const stageToMode = {
      data: 'cad',
      geomodel: 'geology',
      design: 'design',
      schedule: 'schedule',
      plant: 'flow',
      budget: 'budget',
      ops: 'reconciliation',
    };
    set({ workflowStage, activeMode: stageToMode[workflowStage] || 'geology' });
  },
  openPanelSubTab: (mode, subTab) =>
    set((state) => ({
      activeMode: mode,
      activeSubTabIntent: {
        mode,
        subTab,
        seq: (state.activeSubTabIntent?.seq || 0) + 1,
      },
    })),
  toggleWorkflowGuide: () => set((s) => ({ workflowGuideOpen: !s.workflowGuideOpen })),
  setWorkflowGuideOpen: (workflowGuideOpen) => set({ workflowGuideOpen: Boolean(workflowGuideOpen) }),
  toggleCommandPalette: () => set((s) => ({ commandPaletteOpen: !s.commandPaletteOpen })),
  setCommandPaletteOpen: (commandPaletteOpen) => set({ commandPaletteOpen: Boolean(commandPaletteOpen) }),
  setSavedViewsUser: (userId) =>
    set(() => {
      const uid = userId ? String(userId) : 'anon';
      return {
        savedViewsUserId: uid,
        savedViewsBySite: uid === 'anon' ? {} : loadSavedViews(uid),
      };
    }),
  clearSavedViewsSession: () =>
    set(() => ({ savedViewsUserId: 'anon', savedViewsBySite: {} })),
  saveCameraView: (siteId, view) =>
    set((state) => {
      if (!siteId || !view?.name) return state;
      const prev = state.savedViewsBySite[siteId] || [];
      const nextList = [
        ...prev.filter((v) => v.name !== view.name),
        { ...view, id: view.id || `view_${Date.now()}` },
      ];
      const nextMap = { ...state.savedViewsBySite, [siteId]: nextList };
      if (typeof window !== 'undefined') {
        localStorage.setItem(savedViewsStorageKey(state.savedViewsUserId), JSON.stringify(nextMap));
      }
      return { savedViewsBySite: nextMap };
    }),
  deleteCameraView: (siteId, viewId) =>
    set((state) => {
      const prev = state.savedViewsBySite[siteId] || [];
      const nextMap = {
        ...state.savedViewsBySite,
        [siteId]: prev.filter((v) => v.id !== viewId),
      };
      if (typeof window !== 'undefined') {
        localStorage.setItem(savedViewsStorageKey(state.savedViewsUserId), JSON.stringify(nextMap));
      }
      return { savedViewsBySite: nextMap };
    }),
  setBlastPreviewHoles: (blastPreviewHoles) =>
    set({ blastPreviewHoles: Array.isArray(blastPreviewHoles) ? blastPreviewHoles : [] }),
  setCustomHeatmapData: (customHeatmapData) => set({ customHeatmapData }),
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
  setMinedOutStyle: (minedOutStyle) => set({ minedOutStyle }),
  setIsolateActiveBench: (isolateActiveBench) => set({ isolateActiveBench: Boolean(isolateActiveBench) }),
  toggleIsolateActiveBench: () => set((s) => ({ isolateActiveBench: !s.isolateActiveBench })),
  setShowEopSurface: (showEopSurface) => set({ showEopSurface: Boolean(showEopSurface) }),
  toggleShowEopSurface: () => set((s) => ({ showEopSurface: !s.showEopSurface })),
  setCameraPreset: (cameraPreset) => set({ cameraPreset }),
  setViewMode: (viewMode) =>
    set((state) => {
      const next = { viewMode };
      const surfList = state.sceneCatalog?.surfaces || [];
      const hasCarved = surfList.some(
        (sf) => sf.source_type === 'pit_carved' || /excavated/i.test(sf.name || '')
      );
      if (surfList.length > 0) {
        const nextHidden = { ...state.hiddenSurfaceIds };
        for (const sf of surfList) {
          const st = sf.surface_type || 'terrain';
          const isCarved = sf.source_type === 'pit_carved' || /excavated/i.test(sf.name || '');
          if (st === 'terrain' && hasCarved && !isCarved) {
            nextHidden[sf.surface_id] = true;
          } else if (st === 'terrain' && isCarved) {
            nextHidden[sf.surface_id] = false;
          } else if (st === 'seam_roof') {
            nextHidden[sf.surface_id] = viewMode !== 'xray';
          } else if (st === 'seam_floor') {
            nextHidden[sf.surface_id] = true;
          }
        }
        next.hiddenSurfaceIds = nextHidden;
      }
      if (viewMode === 'xray') {
        next.show3DFence = false;
        next.layers = {
          ...state.layers,
          topography: { ...state.layers.topography, visible: true, opacity: 0.18 },
          boreholes: { ...state.layers.boreholes, visible: true, opacity: 1.0 },
          blockModel: { ...state.layers.blockModel, visible: false, opacity: 0.35 },
          miningBlocks: { ...state.layers.miningBlocks, visible: true, opacity: 0.22 },
        };
      } else if (viewMode === 'fence') {
        next.show3DFence = true;
        next.layers = {
          ...state.layers,
          topography: { ...state.layers.topography, visible: true, opacity: 0.18 },
          boreholes: { ...state.layers.boreholes, visible: true, opacity: 1.0 },
          blockModel: { ...state.layers.blockModel, visible: false, opacity: 0.35 },
          miningBlocks: { ...state.layers.miningBlocks, visible: false, opacity: 0.2 },
        };
      } else if (viewMode === 'pit' || viewMode === 'heatmap') {
        next.show3DFence = false;
        next.layers = {
          ...state.layers,
          topography: { ...state.layers.topography, visible: true, opacity: 0.94 },
          aerialImagery: { ...state.layers.aerialImagery, visible: viewMode === 'pit' },
          boreholes: { ...state.layers.boreholes, visible: true, opacity: 0.95 },
          blockModel: { ...state.layers.blockModel, visible: false, opacity: 0.5 },
          miningBlocks: { ...state.layers.miningBlocks, visible: true, opacity: 0.55 },
        };
      } else if (viewMode === 'lease') {
        next.show3DFence = false;
        next.layers = {
          ...state.layers,
          topography: { ...state.layers.topography, visible: true, opacity: 0.92 },
          aerialImagery: { ...state.layers.aerialImagery, visible: true },
          blockModel: { ...state.layers.blockModel, visible: false, opacity: 0.6 },
          miningBlocks: { ...state.layers.miningBlocks, visible: true, opacity: 0.75 },
        };
      }
      if (viewMode === 'pit' || viewMode === 'xray' || viewMode === 'fence' || viewMode === 'heatmap') {
        next.cameraFocusRequest = { seq: (state.cameraFocusRequest?.seq || 0) + 1, mode: 'pit' };
      } else if (viewMode === 'lease') {
        next.cameraFocusRequest = { seq: (state.cameraFocusRequest?.seq || 0) + 1, mode: 'lease' };
      }
      return next;
    }),
  setHeatmapAttribute: (heatmapAttribute) => set({ heatmapAttribute, viewMode: 'heatmap' }),
  toggle3DFence: () => set((s) => ({ show3DFence: !s.show3DFence })),
  setSceneCatalog: (sceneCatalog) => set({ sceneCatalog }),
  toggleSurfaceVisibility: (surfaceId) =>
    set((s) => ({
      hiddenSurfaceIds: {
        ...s.hiddenSurfaceIds,
        [surfaceId]: !s.hiddenSurfaceIds[surfaceId],
      },
    })),
  setSurfaceHidden: (surfaceId, hidden) =>
    set((s) => ({
      hiddenSurfaceIds: {
        ...s.hiddenSurfaceIds,
        [surfaceId]: Boolean(hidden),
      },
    })),
  setHiddenSurfaceIdsMap: (hiddenSurfaceIds) => set({ hiddenSurfaceIds }),
  setSurfaceOpacity: (surfaceId, opacity) =>
    set((s) => ({
      surfaceOpacities: {
        ...s.surfaceOpacities,
        [surfaceId]: opacity,
      },
    })),
  requestCameraFocus: (req) =>
    set((s) => ({
      cameraFocusRequest: { ...(req || {}), seq: (s.cameraFocusRequest?.seq || 0) + 1 },
    })),
  setCursorCoords: (cursorCoords) => set({ cursorCoords }),
  setCursorMeta: (cursorMeta) => set({ cursorMeta }),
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
  resetSiteScopedState: () => set(() => createSiteScopedDefaults()),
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
  setLayerVisible: (layerId, visible) =>
    set((state) => {
      const cur = state.layers[layerId];
      if (!cur) return state;
      return {
        layers: {
          ...state.layers,
          [layerId]: { ...cur, visible: Boolean(visible) },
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
  setActiveCalendarId: (activeCalendarId) => set({ activeCalendarId }),
  setActivePeriodIndex: (activePeriodIndex) => set({ activePeriodIndex }),
  setActivePeriodId: (activePeriodId) => set({ activePeriodId }),
  setActivePeriodSelection: (activePeriodIndex, activePeriodId = null) =>
    set({ activePeriodIndex, activePeriodId }),
  setIsPlaying: (isPlaying) => set({ isPlaying }),
  setPlaybackSpeed: (playbackSpeed) => set({ playbackSpeed }),
}));
