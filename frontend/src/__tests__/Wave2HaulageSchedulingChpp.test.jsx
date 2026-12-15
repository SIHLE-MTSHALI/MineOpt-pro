import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import HaulagePanel from '../components/workspace/panels/HaulagePanel';
import ScheduleGanttPanel from '../components/workspace/panels/ScheduleGanttPanel';
import MaterialFlowPanel from '../components/workspace/panels/MaterialFlowPanel';
import { useWorkspaceStore } from '../store/workspaceStore';

const mockShowToast = jest.fn();
const mockEvaluateRoute = jest.fn().mockResolvedValue({
  truck_model: 'CAT_785D',
  truck_name: 'CAT 785D (136t Rigid)',
  cycle_time_min: 18.4,
  truck_productivity_tph: 376.5,
  fuel_liters_per_tonne: 0.48,
  haul_cost_per_tonne: 2.15,
  segments: [],
});
const mockFleetSizing = jest.fn().mockResolvedValue({
  route_name: 'Standard Pit-to-ROM',
  peak_trucks_required: 4,
  total_haulage_cost: 96750,
  periods: [
    { period_id: 'p1', period_name: 'M1', scheduled_tonnes: 45000, required_trucks: 4, exact_trucks: 3.6 },
  ],
});
const mockAutoGenerate = jest.fn().mockResolvedValue({ rules_created: 5, vertical_rules: 3, strip_rules: 2 });
const mockUpdateTask = jest.fn().mockResolvedValue({ task_id: 't1', status: 'Pinned' });
const mockCompareVersions = jest.fn().mockResolvedValue({
  baseline_version_id: 'v1',
  versions: [
    { version_id: 'v1', name: 'Base Plan', status: 'Draft', total_tonnes: 30000, coal_tonnes: 20000, waste_tonnes: 10000, stripping_ratio: 0.5, pinned_count: 1, delta_vs_baseline: { total_tonnes: 0 } },
  ],
});
const mockSimulateCircuit = jest.fn().mockResolvedValue({
  overall_dry_yield_pct: 78.4,
  product_tonnes_ar: 9408,
  blended_product_ash_pct: 12.6,
  blended_product_cv_mj_kg: 26.4,
  dry_mass_balance_error_tonnes: 0.0,
  stages: [
    { stage_name: 'Coarse DMC (50x16mm)', feed_share_pct: 48, yield_dry_pct: 82.0, product_ash_pct: 11.4, product_moisture_pct: 7.0 },
  ],
});

jest.mock('../context/SiteContext', () => ({
  useSite: () => ({ currentSiteId: 'site-1' }),
}));

jest.mock('../context/ToastContext', () => ({
  useToast: () => ({ showToast: mockShowToast }),
}));

jest.mock('../services/api', () => ({
  haulageAPI: {
    listTrucks: jest.fn().mockResolvedValue([
      { code: 'CAT_785D', name: 'CAT 785D (136t Rigid)', payload_tonnes: 136 },
    ]),
    evaluateRoute: (...args) => mockEvaluateRoute(...args),
    fleetSizing: (...args) => mockFleetSizing(...args),
  },
  scheduleAPI: {
    listVersions: jest.fn().mockResolvedValue([{ version_id: 'v1', name: 'Base Plan', status: 'Draft' }]),
    getTasks: jest.fn().mockResolvedValue([
      {
        task_id: 't1',
        period_id: 'p1',
        resource_id: 'r1',
        activity_area_id: 'a1',
        planned_quantity: 12500,
        status: 'Scheduled',
        kpi_tags: { area_name: 'Pit1-B100', is_coal: true, slice_index: 0 },
      },
    ]),
    getDiagnostics: jest.fn().mockResolvedValue({ decisions: [], bindingConstraints: [] }),
    updateTask: (...args) => mockUpdateTask(...args),
    compareVersions: (...args) => mockCompareVersions(...args),
  },
  resourcesAPI: {
    listBySite: jest.fn().mockResolvedValue([{ resource_id: 'r1', name: 'EX-01', resource_type: 'Excavator' }]),
  },
  configAPI: {
    getActivityAreas: jest.fn().mockResolvedValue([{ area_id: 'a1', name: 'Pit1-B100' }]),
  },
  calendarAPI: {
    getCalendars: jest.fn().mockResolvedValue([{ calendar_id: 'cal1' }]),
    getPeriods: jest.fn().mockResolvedValue([{ period_id: 'p1', name: 'M1' }]),
  },
  precedenceAPI: {
    autoGenerate: (...args) => mockAutoGenerate(...args),
  },
  optimizationAPI: {
    runFast: jest.fn(),
    runFull: jest.fn(),
    submitJob: jest.fn(),
    getJob: jest.fn(),
    cancelJob: jest.fn(),
  },
  flowAPI: {
    listNetworks: jest.fn().mockResolvedValue([{ network_id: 'net1', name: 'Coal Net' }]),
    getNetworkFull: jest.fn().mockResolvedValue({ network_id: 'net1', nodes: [], arcs: [] }),
    getFlowResults: jest.fn().mockResolvedValue({ flows: [], wash_plant_operating_points: [], inventory_balances: [] }),
    simulateCircuit: (...args) => mockSimulateCircuit(...args),
    optimizeFlow: jest.fn(),
  },
  washTableAPI: {
    listBySite: jest.fn().mockResolvedValue({ tables: [] }),
    getTable: jest.fn().mockResolvedValue(null),
  },
}));

describe('Wave 2 Frontend Workbenches (Haulage, Pinned Gantt, CHPP Circuit)', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    act(() => {
      useWorkspaceStore.setState({ activeScheduleVersionId: 'v1', activePeriodIndex: 0 });
    });
  });

  test('HaulagePanel evaluates rimpull cycle time and sizes site truck fleet', async () => {
    render(<HaulagePanel />);
    fireEvent.click(screen.getByRole('button', { name: /Evaluate Route/i }));
    await waitFor(() => expect(mockEvaluateRoute).toHaveBeenCalledTimes(1));
    expect(await screen.findByText(/18.4 min/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Size Site Fleet/i }));
    await waitFor(() => expect(mockFleetSizing).toHaveBeenCalledTimes(1));
    expect(await screen.findByText(/Peak Fleet: 4 trucks/)).toBeInTheDocument();
  });

  test('ScheduleGanttPanel triggers auto-precedence, pins task in table, and compares scenarios', async () => {
    render(<ScheduleGanttPanel />);
    await screen.findByText(/Pit1-B100/);

    fireEvent.click(screen.getByRole('button', { name: /Auto-Precedence/i }));
    await waitFor(() => expect(mockAutoGenerate).toHaveBeenCalledWith({ site_id: 'site-1', advance_azimuth_deg: 90.0 }));

    fireEvent.click(screen.getByRole('button', { name: /Task Table/i }));
    fireEvent.click(await screen.findByRole('button', { name: /^Pin$/i }));
    await waitFor(() => expect(mockUpdateTask).toHaveBeenCalledWith('t1', { status: 'Pinned' }));

    fireEvent.click(screen.getByRole('button', { name: /Compare/i }));
    await waitFor(() => expect(mockCompareVersions).toHaveBeenCalledWith(['v1']));
    expect(await screen.findByText(/Schedule Scenario Comparison/i)).toBeInTheDocument();
  });

  test('MaterialFlowPanel runs multi-stage CHPP circuit simulation', async () => {
    render(<MaterialFlowPanel />);
    fireEvent.click(screen.getByRole('button', { name: /Wash Plant & Cutpoints/i }));
    fireEvent.click(await screen.findByRole('button', { name: /Simulate Circuit/i }));
    await waitFor(() => expect(mockSimulateCircuit).toHaveBeenCalledTimes(1));
    expect(await screen.findByText(/78.4%/)).toBeInTheDocument();
    expect(screen.getByText(/Coarse DMC/)).toBeInTheDocument();
  });
});
