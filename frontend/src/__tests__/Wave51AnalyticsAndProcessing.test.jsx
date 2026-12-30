import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import MaterialFlowPanel from '../components/workspace/panels/MaterialFlowPanel';
import { flowAPI } from '../services/api';

const mockSite = {
  site_id: 'site-cr-51',
  name: 'Bushveld LG6',
  commodity_profile: 'chromite',
};

jest.mock('../context/SiteContext', () => ({
  useSite: () => ({
    currentSiteId: mockSite.site_id,
    currentSite: mockSite,
  }),
}));

jest.mock('../context/ToastContext', () => ({
  useToast: () => ({ showToast: jest.fn() }),
}));

jest.mock('@xyflow/react', () => ({
  ReactFlow: ({ children }) => <div data-testid="rf-mock">{children}</div>,
  Background: () => null,
  Controls: () => null,
  MiniMap: () => null,
  MarkerType: { ArrowClosed: 'arrowclosed' },
}));

jest.mock('../services/api', () => ({
  flowAPI: {
    listNetworks: jest.fn().mockResolvedValue([]),
    simulateProcessingCircuit: jest.fn().mockResolvedValue({
      yield_pct: 65.0,
      product_tonnes: 65000,
      reject_tonnes: 35000,
      mass_balance_error_t: 0.0,
    }),
  },
  washTableAPI: {
    list: jest.fn().mockResolvedValue([]),
    listTables: jest.fn().mockResolvedValue([]),
  },
}));

describe('Wave 51 — Generalized Processing Circuit Simulator UI', () => {
  test('renders chromite terminology and runs generalized circuit simulation', async () => {
    render(<MaterialFlowPanel />);

    // Open Wash Plant / Concentrator tab
    const tabBtn = await screen.findByRole('button', { name: /Wash Plant & Cutpoints/i });
    fireEvent.click(tabBtn);

    expect(
      await screen.findByText(/Concentrator — Generalized Processing Circuit Simulator/i)
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Run Generalized Circuit/i }));

    await waitFor(() => {
      expect(flowAPI.simulateProcessingCircuit).toHaveBeenCalledWith(
        expect.objectContaining({
          site_id: 'site-cr-51',
          circuit_type: 'grade_recovery_curve',
          feed_tonnes: 100000,
        })
      );
    });

    expect(await screen.findByText('65%')).toBeInTheDocument();
  });
});
