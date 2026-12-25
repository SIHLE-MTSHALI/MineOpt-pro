import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import ProjectSetupModal from '../components/workspace/modals/ProjectSetupModal';
import MineDesignPanel from '../components/workspace/panels/MineDesignPanel';
import { useWorkspaceStore } from '../store/workspaceStore';

const mockUpdateCalendar = jest.fn().mockResolvedValue({
  calendar_id: 'cal-1',
  timezone: 'Africa/Johannesburg',
  week_start_day: 6,
  fiscal_year_start_month: 7,
});
const mockGetPeriods = jest.fn().mockResolvedValue([
  {
    period_id: 'p-1',
    calendar_id: 'cal-1',
    name: 'Day 1',
    duration_hours: 24,
    group_quarter: '2027-Q1',
    is_working_period: true,
    is_maintenance_window: false,
  },
]);
const mockGetCalendars = jest.fn().mockResolvedValue([
  {
    calendar_id: 'cal-1',
    name: 'Main Cal',
    period_granularity_type: 'Day',
    default_period_hours: 24,
    timezone: 'UTC',
    week_start_day: 0,
    fiscal_year_start_month: 1,
    is_default: true,
  },
]);

const mockProjectPit = jest.fn().mockResolvedValue({
  surface_id: 'pit-1',
  carved_surface_id: 'topo-carved-1',
  benches_projected: 3,
  overall_slope_angle_deg: 50.0,
  excavation_volume_bcm: 120000,
  ramp_length_m: 150,
  ramp_gradient_pct: 10.0,
  geometry_audit: {
    vertices_above_terrain: 0,
    max_z_above_terrain_m: 0,
  },
});

const mockRunPitOptimizer = jest.fn().mockResolvedValue({
  optimal_shell_id: 'RF100',
  optimal_rf: 1.0,
  parameters: { bench_height_m: 15 },
  shells: [
    {
      shell_id: 'RF100',
      rf: 1.0,
      npv_usd: 1000000,
      strip_ratio: 2.5,
      coal_tonnes: 500000,
      waste_bcm: 1250000,
      bench_height_m: 15,
      num_benches: 4,
      base_rl: 940,
      crest_vertices: [
        [0, 0, 1000],
        [100, 0, 1000],
        [100, 100, 1000],
        [0, 100, 1000],
      ],
    },
  ],
});

const mockMaterializeShell = jest.fn().mockResolvedValue({
  carved_from_surface_id: 'topo-1',
  carved_surface_id: 'topo-carved-opt',
  pit_shell: {
    surface_id: 'opt-pit-1',
    carved_surface_id: 'topo-carved-opt',
  },
});

jest.mock('../context/SiteContext', () => ({
  useSite: () => ({
    currentSiteId: 'site-w22',
    currentSite: { site_id: 'site-w22', name: 'W22 Mine', time_zone: 'UTC' },
    selectSite: jest.fn(),
    reloadSites: jest.fn(),
  }),
}));

jest.mock('../context/ToastContext', () => ({
  useToast: () => ({ showToast: jest.fn() }),
}));

jest.mock('../services/api', () => ({
  calendarAPI: {
    getCalendars: (...args) => mockGetCalendars(...args),
    getPeriods: (...args) => mockGetPeriods(...args),
    updateCalendar: (...args) => mockUpdateCalendar(...args),
    generateCalendar: jest.fn(),
    deleteCalendar: jest.fn(),
    updatePeriod: jest.fn(),
    splitPeriod: jest.fn(),
    mergePeriods: jest.fn(),
  },
  configAPI: {
    getMaterialTypes: jest.fn().mockResolvedValue([]),
    getQualityFields: jest.fn().mockResolvedValue([]),
    createMaterialType: jest.fn(),
    createQualityField: jest.fn(),
  },
  crsAPI: {
    getSystems: jest.fn().mockResolvedValue([]),
  },
  resourcesAPI: {
    listBySite: jest.fn().mockResolvedValue([]),
  },
  cadStringAPI: {
    listBySite: jest.fn().mockResolvedValue([
      {
        string_id: 'str-1',
        name: 'Pit_Crest',
        vertices: [
          [0, 0, 100],
          [100, 0, 100],
          [100, 100, 100],
          [0, 100, 100],
        ],
      },
    ]),
  },
  surfaceAPI: {
    listBySite: jest.fn().mockResolvedValue([
      { surface_id: 'topo-1', name: 'Base Topo', surface_type: 'terrain' },
    ]),
  },
  geologyStudioAPI: {
    listSeams: jest.fn().mockResolvedValue([]),
  },
  pitDesignAPI: {
    projectPit: (...args) => mockProjectPit(...args),
    runPitOptimizer: (...args) => mockRunPitOptimizer(...args),
    materializePitShell: (...args) => mockMaterializeShell(...args),
    generateMiningModel: jest.fn(),
    cutFillVolume: jest.fn(),
    designDump: jest.fn(),
    calculateBlastPattern: jest.fn(),
    generatePushbacks: jest.fn(),
  },
}));

describe('Wave 22 — Fifth Audit Residual Polish', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    useWorkspaceStore.setState({ hiddenSurfaceIds: {} });
  });

  test('CAL-F11: ProjectSetupModal allows editing timezone, week start & FY start on existing calendar', async () => {
    render(<ProjectSetupModal isOpen onClose={jest.fn()} />);

    fireEvent.click(screen.getByRole('button', { name: /Calendars/i }));
    const calBtn = await screen.findByRole('button', { name: /Main Cal/i });
    expect(calBtn).toHaveTextContent('UTC');

    fireEvent.click(calBtn);
    await waitFor(() => expect(mockGetPeriods).toHaveBeenCalledWith('cal-1', expect.anything()));

    const tzInput = screen.getByLabelText('Edit calendar timezone');
    const weekSelect = screen.getByLabelText('Edit calendar week start');
    const fySelect = screen.getByLabelText('Edit calendar fiscal year start');

    fireEvent.change(tzInput, { target: { value: 'Africa/Johannesburg' } });
    fireEvent.change(weekSelect, { target: { value: '6' } });
    fireEvent.change(fySelect, { target: { value: '7' } });

    fireEvent.click(screen.getByRole('button', { name: /Save Settings/i }));

    await waitFor(() =>
      expect(mockUpdateCalendar).toHaveBeenCalledWith('cal-1', {
        timezone: 'Africa/Johannesburg',
        week_start_day: 6,
        fiscal_year_start_month: 7,
      })
    );
    await waitFor(() => expect(mockGetPeriods).toHaveBeenCalledTimes(2));
  });

  test('H-06: MineDesignPanel carves terrain and auto-swaps hiddenSurfaceIds after projectPit & materializePitShell', async () => {
    render(<MineDesignPanel />);
    await screen.findByText(/Pit_Crest/i);

    fireEvent.click(screen.getByRole('button', { name: /Project 3D Pit Shell & Ramp/i }));
    await waitFor(() =>
      expect(mockProjectPit).toHaveBeenCalledWith(
        expect.objectContaining({
          clip_to_surface_id: 'topo-1',
          carve_into_surface_id: 'topo-1',
        })
      )
    );
    await waitFor(() => {
      const hidden = useWorkspaceStore.getState().hiddenSurfaceIds;
      expect(hidden['topo-1']).toBe(true);
      expect(hidden['topo-carved-1']).toBe(false);
    });

    // Reset and verify optimizer materialization auto-swaps too.
    useWorkspaceStore.setState({ hiddenSurfaceIds: {} });
    fireEvent.click(screen.getByRole('button', { name: /Pit Optimizer \(RF\)/i }));
    fireEvent.click(screen.getByRole('button', { name: /Run Max-Flow Pit Optimizer/i }));
    await waitFor(() => expect(mockRunPitOptimizer).toHaveBeenCalledTimes(1));

    fireEvent.click(await screen.findByRole('button', { name: /Materialize RF 100 in 3D/i }));
    await waitFor(() => expect(mockMaterializeShell).toHaveBeenCalledTimes(1));
    await waitFor(() => {
      const hidden = useWorkspaceStore.getState().hiddenSurfaceIds;
      expect(hidden['topo-1']).toBe(true);
      expect(hidden['topo-carved-opt']).toBe(false);
    });
  });
});
