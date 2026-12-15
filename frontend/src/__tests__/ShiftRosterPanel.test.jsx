import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import ShiftRosterPanel from '../components/workspace/panels/ShiftRosterPanel';
import { useWorkspaceStore } from '../store/workspaceStore';

const mockShowSuccess = jest.fn();
const mockShowError = jest.fn();
const mockSolve = jest.fn().mockResolvedValue({
  status: 'OPTIMAL',
  coverage_pct: 100.0,
  capacity_updates: 2,
});

jest.mock('../context/SiteContext', () => ({
  useSite: () => ({
    currentSiteId: 'site-1',
    currentSite: { site_id: 'site-1', name: 'Test Pit' },
  }),
}));

jest.mock('../context/ToastContext', () => ({
  useToast: () => ({ showSuccess: mockShowSuccess, showError: mockShowError }),
}));

jest.mock('../services/api', () => ({
  calendarAPI: {
    getCalendars: jest.fn().mockResolvedValue([
      { calendar_id: 'cal-1', name: '12h Shift Calendar' },
    ]),
  },
  shiftSchedulingAPI: {
    getRosterOverview: jest.fn().mockResolvedValue({
      site_id: 'site-1',
      calendar_id: 'cal-1',
      resources: [{ resource_id: 'res-1', name: 'EX600 Fleet', resource_type: 'Excavator' }],
      periods: [
        { period_id: 'p1', name: 'Day 1', duration_hours: 12 },
        { period_id: 'p2', name: 'Night 1', duration_hours: 12 },
      ],
      templates: [
        {
          template_id: 't1',
          name: '4-Panel 2D/2N/4O',
          cycle_length_days: 8,
          shift_duration_hours: 12,
          pattern: ['Day', 'Day', 'Night', 'Night', 'Off', 'Off', 'Off', 'Off'],
        },
      ],
      fatigue_rules: [],
      qualifications: [{ qualification_id: 'q1', code: 'EX600', name: 'Excavator' }],
      crews: [{ crew_id: 'c1', name: 'Panel A', cycle_offset_days: 0 }],
      personnel: [
        {
          personnel_id: 'op1',
          employee_code: 'OP-01',
          full_name: 'Sipho Dlamini',
          crew_id: 'c1',
          qualifications: [{ qualification_id: 'q1' }],
        },
      ],
      equipment_units: [
        {
          unit_id: 'u1',
          resource_id: 'res-1',
          unit_code: 'EX-01',
          name: 'Liebherr R996',
          min_operators_required: 1,
          rated_hours_per_shift: 11.5,
        },
      ],
      windows: [],
      assignments: [
        {
          assignment_id: 'a1',
          period_id: 'p1',
          equipment_unit_id: 'u1',
          personnel_id: 'op1',
          role: 'Operator',
          planned_productive_hours: 11.5,
          status: 'Assigned',
          conflict_flags: [],
        },
        {
          assignment_id: 'a2',
          period_id: 'p2',
          equipment_unit_id: 'u1',
          personnel_id: null,
          role: 'Maintenance',
          planned_productive_hours: 0,
          status: 'Maintenance',
          conflict_flags: ['MAINTENANCE_WINDOW'],
        },
      ],
      capacity_rollup: [
        {
          resource_id: 'res-1',
          resource_name: 'EX600 Fleet',
          period_id: 'p1',
          period_name: 'Day 1',
          availability_fraction: 1.0,
        },
      ],
    }),
    solve: (...args) => mockSolve(...args),
    createTemplate: jest.fn(),
    createCrew: jest.fn(),
    createPersonnel: jest.fn(),
    createEquipmentUnit: jest.fn(),
    createWindow: jest.fn(),
    removeWindow: jest.fn(),
  },
}));

describe('ShiftRosterPanel', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    act(() => {
      useWorkspaceStore.setState({ selectedEntity: null });
    });
  });

  test('renders roster matrix, triggers OR-Tools solve, and selects equipment unit', async () => {
    render(<ShiftRosterPanel />);

    expect(await screen.findByText('EX-01')).toBeInTheDocument();
    expect(screen.getByText('Sipho Dlamini')).toBeInTheDocument();
    expect(screen.getByText('PM')).toBeInTheDocument();
    expect(screen.getByText('EX600 Fleet')).toBeInTheDocument();
    expect(screen.getAllByText('100%').length).toBeGreaterThanOrEqual(2);

    fireEvent.click(screen.getByText('EX-01'));
    expect(useWorkspaceStore.getState().selectedEntity?.type).toBe('equipment_unit');
    expect(useWorkspaceStore.getState().selectedEntity?.id).toBe('u1');

    fireEvent.click(screen.getByRole('button', { name: /Solve Shift Roster/i }));
    await waitFor(() => expect(mockSolve).toHaveBeenCalledTimes(1));
    expect(mockShowSuccess).toHaveBeenCalledWith(expect.stringContaining('100% manned coverage'));
  });
});
