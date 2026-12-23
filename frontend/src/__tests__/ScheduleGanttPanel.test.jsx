import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import ScheduleGanttPanel from '../components/workspace/panels/ScheduleGanttPanel';
import { useWorkspaceStore } from '../store/workspaceStore';

const mockShowToast = jest.fn();
const mockRunFast = jest.fn().mockResolvedValue({
  success: true,
  tasks_created: 2,
  total_tonnes: 1400,
});
const mockForkVersion = jest.fn().mockResolvedValue({
  version_id: 'ver-forked',
  name: 'Copy of Base Plan',
  status: 'Draft',
});
const mockPublishVersion = jest.fn().mockResolvedValue({
  version_id: 'ver-1',
  status: 'Published',
  published_at: '2026-07-01T12:00:00',
});

jest.mock('../context/SiteContext', () => ({
  useSite: () => ({ currentSiteId: 'site-1' }),
}));

jest.mock('../context/ToastContext', () => ({
  useToast: () => ({ showToast: mockShowToast }),
}));

jest.mock('../services/api', () => ({
  scheduleAPI: {
    listVersions: jest.fn().mockResolvedValue([
      { version_id: 'ver-1', name: 'Base Plan', status: 'Draft' },
    ]),
    getTasks: jest.fn().mockResolvedValue([
      {
        task_id: 't-1',
        resource_id: 'res-1',
        period_id: 'p-1',
        activity_area_id: 'area-1',
        planned_quantity: 900,
        task_type: 'Mining',
        status: 'Scheduled',
        kpi_tags: { area_name: 'Seam Bench 1', is_coal: true, slice_index: 0 },
      },
      {
        task_id: 't-2',
        resource_id: 'res-1',
        period_id: 'p-2',
        activity_area_id: 'area-2',
        planned_quantity: 500,
        task_type: 'Mining',
        status: 'Scheduled',
        kpi_tags: { area_name: 'Waste Bench 2', is_coal: false, slice_index: 0 },
      },
    ]),
    getDiagnostics: jest.fn().mockResolvedValue({
      decisions: [
        {
          id: 'exp-1',
          decisionType: 'ResourceAssignment',
          summary: 'OR-Tools SCIP scheduled 1,400 t',
          totalPenalty: 0,
        },
      ],
      bindingConstraints: [],
    }),
    createVersion: jest.fn(),
    forkVersion: (...args) => mockForkVersion(...args),
    publishVersion: (...args) => mockPublishVersion(...args),
  },
  optimizationAPI: {
    runFast: (...args) => mockRunFast(...args),
    runFull: jest.fn(),
  },
  resourcesAPI: {
    listBySite: jest.fn().mockResolvedValue([
      { resource_id: 'res-1', name: 'EX600 Shovel', resource_type: 'Excavator' },
    ]),
  },
  configAPI: {
    getActivityAreas: jest.fn().mockResolvedValue([
      { area_id: 'area-1', name: 'Seam Bench 1' },
      { area_id: 'area-2', name: 'Waste Bench 2' },
    ]),
  },
  calendarAPI: {
    getCalendars: jest.fn().mockResolvedValue([{ calendar_id: 'cal-1', name: 'Main Cal' }]),
    getPeriods: jest.fn().mockResolvedValue([
      { period_id: 'p-1', name: 'Shift 1' },
      { period_id: 'p-2', name: 'Shift 2' },
    ]),
  },
}));

describe('ScheduleGanttPanel', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    act(() => {
      useWorkspaceStore.setState({
        activeScheduleVersionId: null,
        activePeriodIndex: 0,
        selectedEntity: null,
      });
    });
  });

  test('renders Gantt timeline bars, optimizes, forks, publishes, and syncs 3D period selection', async () => {
    render(<ScheduleGanttPanel />);

    expect(await screen.findByText('Seam Bench 1')).toBeInTheDocument();
    expect(screen.getByText('EX600 Shovel')).toBeInTheDocument();

    // Clicking a task bar in Shift 2 selects entity and updates activePeriodIndex to 1
    fireEvent.click(screen.getByText('Waste Bench 2'));
    expect(useWorkspaceStore.getState().activePeriodIndex).toBe(1);
    expect(useWorkspaceStore.getState().selectedEntity?.id).toBe('area-2');

    // Run Fast OR-Tools optimization
    fireEvent.click(screen.getByRole('button', { name: /Optimize Schedule/i }));
    await waitFor(() => expect(mockRunFast).toHaveBeenCalledTimes(1));

    // Publish makes version immutable and disables Optimize button
    fireEvent.click(screen.getByRole('button', { name: /Publish/i }));
    await waitFor(() => expect(mockPublishVersion).toHaveBeenCalledWith('ver-1'));
    expect(screen.getByRole('button', { name: /Optimize Schedule/i })).toBeDisabled();

    fireEvent.click(screen.getByRole('button', { name: /Quality & Blending/i }));
    expect(await screen.findByRole('img', { name: /Schedule Quality Blending Chart/i })).toBeInTheDocument();
    expect(await screen.findByText(/NO DATA/i)).toBeInTheDocument();
    expect(screen.queryByText(/Run OR-Tools optimization to inspect decision explanations/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Binding Constraints/i)).not.toBeInTheDocument();

    // Fork creates a new editable Draft
    fireEvent.click(screen.getByRole('button', { name: /Fork/i }));
    await waitFor(() => expect(mockForkVersion).toHaveBeenCalledWith('ver-1'));
  });
});
