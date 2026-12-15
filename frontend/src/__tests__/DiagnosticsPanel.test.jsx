import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import DiagnosticsPanel from '../components/workspace/panels/DiagnosticsPanel';
import { useWorkspaceStore } from '../store/workspaceStore';

const mockShowToast = jest.fn();
const mockExportReport = jest.fn().mockResolvedValue('{"summary":{}}');

jest.mock('../context/ToastContext', () => ({
  useToast: () => ({ showToast: mockShowToast }),
}));

jest.mock('../services/api', () => ({
  healthAPI: {
    ready: jest.fn().mockResolvedValue({ status: 'ready' }),
  },
  optimizationAPI: {
    getExplanations: jest.fn().mockResolvedValue({
      explanations: [
        {
          explanation_id: 'e1',
          decision_type: 'ResourceAssignment',
          summary: 'OR-Tools SCIP scheduled 2,000 t cleanly',
        },
      ],
    }),
  },
  reportingAPI: {
    exportReport: (...args) => mockExportReport(...args),
  },
}));

describe('DiagnosticsPanel', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    act(() => {
      useWorkspaceStore.setState({ activeScheduleVersionId: 'ver-1' });
    });
  });

  test('renders readiness, parses optimization explanations, and exports RC reports', async () => {
    render(<DiagnosticsPanel />);

    expect(await screen.findByText(/OR-Tools SCIP scheduled 2,000 t/i)).toBeInTheDocument();
    expect(screen.getByText(/API: ready/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /json/i }));
    await waitFor(() =>
      expect(mockExportReport).toHaveBeenCalledWith('json', 'daily_summary', {
        schedule_version_id: 'ver-1',
      })
    );
    expect(mockShowToast).toHaveBeenCalledWith(expect.stringContaining('Exported daily_summary as JSON'), 'success');
  });
});
