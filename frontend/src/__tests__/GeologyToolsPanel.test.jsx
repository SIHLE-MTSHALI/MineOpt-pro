import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import GeologyToolsPanel from '../components/workspace/panels/GeologyToolsPanel';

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
});
