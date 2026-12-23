import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import GeologyToolsPanel from '../components/workspace/panels/GeologyToolsPanel';
import { boreholeAPI, surfaceAPI } from '../services/api';
import { useWorkspaceStore } from '../store/workspaceStore';

const mockShowToast = jest.fn();
const mockEstimate = jest.fn().mockResolvedValue({ blocks_estimated: 120 });
const mockCreateAreas = jest.fn().mockResolvedValue({ count: 3 });

jest.mock('../context/SiteContext', () => ({
  useSite: () => ({ currentSiteId: 'site-1', currentSite: { site_id: 'site-1', name: 'Test Pit' } }),
}));

jest.mock('../context/ToastContext', () => ({
  useToast: () => ({ showToast: mockShowToast }),
}));

jest.mock('../services/api', () => ({
  boreholeAPI: {
    list: jest.fn().mockResolvedValue([{ collar_id: 'c1', hole_id: 'BH-01', elevation: 1500, total_depth: 80 }]),
    importFiles: jest.fn(),
  },
  blockModelAPI: {
    listBySite: jest.fn().mockResolvedValue([{ model_id: 'bm-1', name: 'Main Seam', block_count: 120 }]),
    create: jest.fn(),
    estimate: (...args) => mockEstimate(...args),
    createActivityAreas: (...args) => mockCreateAreas(...args),
  },
  surfaceAPI: {
    listBySite: jest.fn().mockResolvedValue([{ surface_id: 's1', name: 'Topo', triangle_count: 64 }]),
  },
}));

describe('GeologyToolsPanel', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  test('loads boreholes/models/surfaces and triggers 3D kriging + block area generation', async () => {
    render(<GeologyToolsPanel />);

    expect(await screen.findByText('BH-01')).toBeInTheDocument();
    expect(screen.getByText('Topo')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Run 3D Kriging/i }));
    await waitFor(() => expect(mockEstimate).toHaveBeenCalledTimes(1));
    expect(mockShowToast).toHaveBeenCalledWith(expect.stringContaining('120 blocks'), 'success');

    fireEvent.click(screen.getByRole('button', { name: /Generate Blocks/i }));
    await waitFor(() => expect(mockCreateAreas).toHaveBeenCalledTimes(1));
    expect(mockShowToast).toHaveBeenCalledWith(expect.stringContaining('3 mining areas'), 'success');
  });

  test('re-fetches boreholes and surfaces when sceneRevision increments', async () => {
    boreholeAPI.list.mockResolvedValueOnce([]);
    surfaceAPI.listBySite.mockResolvedValueOnce([]);

    render(<GeologyToolsPanel />);
    await waitFor(() => expect(boreholeAPI.list).toHaveBeenCalledTimes(1));
    expect(screen.getByText(/Borehole Collars \(0\)/i)).toBeInTheDocument();

    boreholeAPI.list.mockResolvedValueOnce([
      { collar_id: 'c2', hole_id: 'MPBH-0001', elevation: 1566.7, total_depth: 43.8 },
    ]);
    surfaceAPI.listBySite.mockResolvedValueOnce([
      { surface_id: 's2', name: 'topography_dtm', triangle_count: 5192 },
    ]);

    act(() => {
      useWorkspaceStore.getState().bumpSceneRevision();
    });

    expect(await screen.findByText('MPBH-0001')).toBeInTheDocument();
    expect(screen.getByText('topography_dtm')).toBeInTheDocument();
    expect(boreholeAPI.list).toHaveBeenCalledTimes(2);
    expect(surfaceAPI.listBySite).toHaveBeenCalledTimes(2);
  });
});
