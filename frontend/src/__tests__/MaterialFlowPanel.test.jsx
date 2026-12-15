import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import MaterialFlowPanel from '../components/workspace/panels/MaterialFlowPanel';
import { useWorkspaceStore } from '../store/workspaceStore';

const mockShowToast = jest.fn();
const mockOptimizeFlow = jest.fn().mockResolvedValue({
  success: true,
  total_product_tonnes: 1450,
  total_reject_tonnes: 350,
  mass_balance_error_tonnes: 0.0,
});

jest.mock('../context/SiteContext', () => ({
  useSite: () => ({ currentSiteId: 'site-1' }),
}));

jest.mock('../context/ToastContext', () => ({
  useToast: () => ({ showToast: mockShowToast }),
}));

jest.mock('../services/api', () => ({
  flowAPI: {
    listNetworks: jest.fn().mockResolvedValue([
      { network_id: 'net-1', name: 'Main Coal Flow' },
    ]),
    getNetworkFull: jest.fn().mockResolvedValue({
      network_id: 'net-1',
      name: 'Main Coal Flow',
      nodes: [
        { node_id: 'n1', name: 'Pit Alpha', node_type: 'Source', position_x: 50, position_y: 80 },
        { node_id: 'n2', name: 'CHPP 01', node_type: 'WashPlant', position_x: 250, position_y: 80 },
      ],
      arcs: [
        { arc_id: 'a1', from_node_id: 'n1', to_node_id: 'n2', capacity_tonnes_per_period: 2000 },
      ],
    }),
    getFlowResults: jest.fn().mockResolvedValue({
      flows: [{ flow_result_id: 'f1', arc_id: 'a1', tonnes: 1800 }],
      wash_plant_operating_points: [
        {
          operating_point_id: 'op1',
          plant_name: 'CHPP 01',
          selected_rd_cutpoint: 1.55,
          yield_fraction: 0.805,
          feed_tonnes: 1800,
          product_tonnes: 1450,
          reject_tonnes: 350,
          product_quality_vector: { Ash: 11.4, CV: 26.2 },
        },
      ],
      inventory_balances: [
        {
          balance_id: 'ib1',
          node_name: 'ROM Pad',
          opening_tonnes: 0,
          additions_tonnes: 400,
          reclaim_tonnes: 100,
          closing_tonnes: 300,
          utilization_percent: 20,
          closing_quality_vector: { Ash: 14.0 },
        },
      ],
    }),
    optimizeFlow: (...args) => mockOptimizeFlow(...args),
    addNode: jest.fn(),
  },
}));

describe('MaterialFlowPanel', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    act(() => {
      useWorkspaceStore.setState({ activeScheduleVersionId: 'ver-1', selectedEntity: null });
    });
  });

  test('renders flow network, triggers OR-Tools flow/CHPP optimize, and switches to wash plant and stockpile tabs', async () => {
    render(<MaterialFlowPanel />);

    expect(await screen.findByText(/Pit Alpha/)).toBeInTheDocument();
    expect(screen.getByText(/CHPP 01/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Optimize Flow & CHPP/i }));
    await waitFor(() => expect(mockOptimizeFlow).toHaveBeenCalledWith(expect.objectContaining({
      site_id: 'site-1',
      schedule_version_id: 'ver-1',
    })));
    expect(mockShowToast).toHaveBeenCalledWith(expect.stringMatching(/1[, \u00a0]?450 t product/), 'success');

    fireEvent.click(screen.getByRole('button', { name: /Wash Plant & Cutpoints/i }));
    expect(await screen.findByText(/RD 1.55/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Stockpiles & Blend/i }));
    expect(await screen.findByText('ROM Pad')).toBeInTheDocument();
  });
});
