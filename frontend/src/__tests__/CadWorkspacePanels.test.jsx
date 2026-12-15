import React from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import LayerTreePanel from '../components/workspace/panels/LayerTreePanel';
import PropertiesInspectorPanel from '../components/workspace/panels/PropertiesInspectorPanel';
import CadStatusBar from '../components/workspace/CadStatusBar';
import { DEFAULT_LAYERS, useWorkspaceStore } from '../store/workspaceStore';

jest.mock('../context/SiteContext', () => ({
  useSite: () => ({
    currentSite: {
      site_id: 'site-1',
      name: 'Mpumalanga Colliery',
      time_zone: 'Africa/Johannesburg',
      unit_system: 'Metric',
      crs_epsg: 2052,
      crs_name: 'Hartebeesthoek94 / Lo27',
    },
    sites: [],
    currentSiteId: 'site-1',
  }),
}));

describe('CAD Workspace Panels', () => {
  beforeEach(() => {
    useWorkspaceStore.setState({
      layers: DEFAULT_LAYERS,
      selectedEntity: null,
      cursorCoords: { x: 284120.4, y: -2894510.2, z: 1485.0 },
      snapMode: 'vertex',
      displayMode: 'solid',
      cadTool: 'orbit',
      activePeriodIndex: 2,
    });
  });

  test('LayerTreePanel toggles visibility and active layer', () => {
    render(<LayerTreePanel />);
    expect(screen.getByText('Layer Control')).toBeInTheDocument();
    expect(screen.getByText('7/7 on')).toBeInTheDocument();

    fireEvent.click(screen.getByLabelText(/Toggle 3D Block Model visibility/i));
    expect(screen.getByText('6/7 on')).toBeInTheDocument();
  });

  test('PropertiesInspectorPanel renders site context and selected entity attributes', () => {
    render(<PropertiesInspectorPanel />);
    expect(screen.getByText('Mpumalanga Colliery')).toBeInTheDocument();

    act(() => {
      useWorkspaceStore.getState().setSelectedEntity({
        type: 'Mining Block',
        id: 'b-101',
        label: 'Seam-2 Bench-4',
        data: { elevation_rl: 1485, slices: 3 },
      });
    });

    expect(screen.getByText('Mining Block')).toBeInTheDocument();
    expect(screen.getByText('Seam-2 Bench-4')).toBeInTheDocument();
    expect(screen.getByText('1485')).toBeInTheDocument();

    fireEvent.click(screen.getByLabelText('Clear selection'));
    expect(useWorkspaceStore.getState().selectedEntity).toBeNull();
  });

  test('CadStatusBar displays live coordinates, CRS EPSG, and active period', () => {
    render(<CadStatusBar />);
    expect(screen.getByTestId('cad-coords')).toHaveTextContent('284120.40');
    expect(screen.getByText(/EPSG:2052/i)).toBeInTheDocument();
    expect(screen.getByText(/Period #3/i)).toBeInTheDocument();
  });
});
