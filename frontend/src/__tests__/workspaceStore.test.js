import { DEFAULT_LAYERS, useWorkspaceStore } from '../store/workspaceStore';

describe('workspaceStore', () => {
  beforeEach(() => {
    useWorkspaceStore.setState({
      theme: 'dark',
      activeMode: 'geology',
      cadTool: 'orbit',
      displayMode: 'solid',
      snapMode: 'vertex',
      colorBy: 'material',
      cameraPreset: 'iso',
      cursorCoords: { x: 0, y: 0, z: 0 },
      layers: DEFAULT_LAYERS,
      selectedEntity: null,
      activePeriodIndex: 0,
      isPlaying: false,
    });
  });

  test('toggles layer visibility and updates opacity', () => {
    const store = useWorkspaceStore.getState();
    expect(store.layers.boreholes.visible).toBe(true);

    store.toggleLayer('boreholes');
    expect(useWorkspaceStore.getState().layers.boreholes.visible).toBe(false);

    store.setLayerOpacity('boreholes', 0.45);
    expect(useWorkspaceStore.getState().layers.boreholes.opacity).toBe(0.45);
  });

  test('sets active drawing layer exclusively', () => {
    const store = useWorkspaceStore.getState();
    store.setActiveLayer('miningBlocks');
    const layers = useWorkspaceStore.getState().layers;
    expect(layers.miningBlocks.active).toBe(true);
    expect(layers.cadStrings.active).toBe(false);
  });

  test('tracks cross-highlighting selection and CAD cursor coordinates', () => {
    const store = useWorkspaceStore.getState();
    store.setCursorCoords({ x: 123.45, y: 678.9, z: 1450.25 });
    store.setSelectedEntity({ type: 'Mining Block', id: 'area-1', label: 'Block A1' });

    const next = useWorkspaceStore.getState();
    expect(next.cursorCoords).toEqual({ x: 123.45, y: 678.9, z: 1450.25 });
    expect(next.selectedEntity.id).toBe('area-1');
  });
});
