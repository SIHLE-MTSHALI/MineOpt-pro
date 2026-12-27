import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import ScheduleGanttPanel from '../components/workspace/panels/ScheduleGanttPanel';
import BudgetingPanel from '../components/workspace/panels/BudgetingPanel';
import { useWorkspaceStore } from '../store/workspaceStore';

const mockRunFast = jest.fn().mockResolvedValue({ success: true, tasks_created: 1, total_tonnes: 100 });
const mockSubmitJob = jest.fn().mockResolvedValue({ job_id: 'job-1', status: 'completed', message: 'Done', result: {} });
const mockGetJob = jest.fn().mockResolvedValue({
  job_id: 'job-1',
  status: 'completed',
  message: 'Done',
  effective_params: { calendar_id: 'cal-alt', horizon_start_period_id: 'p-a1', horizon_end_period_id: 'p-a2' },
  result: { valuation_source: 'explicit_config', mass_conservation_verified: true, total_penalty: 0 },
});
const mockBudgetEval = jest.fn().mockResolvedValue({
  discount_rate_pct: 10,
  schedule_version_name: 'Base',
  kpis: { lom_revenue: 1e6, lom_opex: 4e5, lom_capex: 1e5, lom_ebitda: 6e5, ebitda_margin_pct: 60, npv: 4e5, irr_pct: 25, payback_period: 'P1', aisc_per_saleable_t: 40, breakeven_strip_ratio: 4.5 },
  periods: [],
  unit_cost_waterfall: [],
});

jest.mock('../context/SiteContext', () => ({
  useSite: () => ({ currentSiteId: 'site-w25' }),
}));

jest.mock('../context/ToastContext', () => ({
  useToast: () => ({ showToast: jest.fn() }),
}));

jest.mock('../services/api', () => ({
  scheduleAPI: {
    listVersions: jest.fn().mockResolvedValue([{ version_id: 'ver-1', name: 'Base Plan', status: 'Draft' }]),
    getTasks: jest.fn().mockResolvedValue([]),
    getDiagnostics: jest.fn().mockResolvedValue({ decisions: [], bindingConstraints: [] }),
  },
  optimizationAPI: {
    runFast: (...args) => mockRunFast(...args),
    runFull: jest.fn(),
    submitJob: (...args) => mockSubmitJob(...args),
    getJob: (...args) => mockGetJob(...args),
  },
  resourcesAPI: { listBySite: jest.fn().mockResolvedValue([]) },
  configAPI: { getActivityAreas: jest.fn().mockResolvedValue([]) },
  calendarAPI: {
    getCalendars: jest.fn().mockResolvedValue([
      { calendar_id: 'cal-def', name: 'Default Cal', is_default: true },
      { calendar_id: 'cal-alt', name: 'Quarterly Cal', is_default: false },
    ]),
    getPeriods: jest.fn((calId) =>
      Promise.resolve(
        calId === 'cal-alt'
          ? [
              { period_id: 'p-a1', name: 'Q1' },
              { period_id: 'p-a2', name: 'Q2' },
            ]
          : [{ period_id: 'p-d1', name: 'D1' }]
      )
    ),
  },
  budgetAPI: {
    listScenarios: jest.fn().mockResolvedValue([{ scenario_id: 'sc-1', site_id: 'site-w25', name: 'Base Case' }]),
    evaluate: (...args) => mockBudgetEval(...args),
    updateScenario: jest.fn(),
    createScenario: jest.fn(),
    runMonteCarlo: jest.fn(),
    compareScenarios: jest.fn(),
    exportReport: jest.fn(),
  },
}));

describe('Wave 25 SIX-18 calendar & horizon selectors', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    act(() => {
      useWorkspaceStore.setState({ activeScheduleVersionId: 'ver-1', activePeriodIndex: 0, selectedEntity: null });
    });
  });

  test('ScheduleGanttPanel forwards calendar_id and horizon bounds to sync and async optimize', async () => {
    render(<ScheduleGanttPanel />);
    const calSelect = await screen.findByLabelText('Optimization calendar');
    await waitFor(() => expect(calSelect.value).toBe('cal-def'));

    fireEvent.change(calSelect, { target: { value: 'cal-alt' } });
    const startSel = await screen.findByLabelText('Horizon start period');
    await waitFor(() => expect(screen.getAllByText('Q1').length).toBeGreaterThan(0));
    fireEvent.change(startSel, { target: { value: 'p-a1' } });
    fireEvent.change(screen.getByLabelText('Horizon end period'), { target: { value: 'p-a2' } });

    fireEvent.click(screen.getByText('Optimize Schedule'));
    await waitFor(() => expect(mockRunFast).toHaveBeenCalled());
    expect(mockRunFast).toHaveBeenCalledWith({
      site_id: 'site-w25',
      schedule_version_id: 'ver-1',
      calendar_id: 'cal-alt',
      horizon_start_period_id: 'p-a1',
      horizon_end_period_id: 'p-a2',
    });

    const asyncBtn = screen.getByRole('button', { name: 'Async Job' });
    await waitFor(() => expect(asyncBtn).not.toBeDisabled());
    fireEvent.click(asyncBtn);
    await waitFor(() => expect(mockSubmitJob).toHaveBeenCalled());
    expect(mockSubmitJob).toHaveBeenCalledWith({
      site_id: 'site-w25',
      schedule_version_id: 'ver-1',
      mode: 'fast',
      calendar_id: 'cal-alt',
      horizon_start_period_id: 'p-a1',
      horizon_end_period_id: 'p-a2',
    });
  });

  test('BudgetingPanel forwards selected calendar_id on evaluate', async () => {
    render(<BudgetingPanel />);
    const calSelect = await screen.findByLabelText('Budget calendar');
    await waitFor(() => expect(mockBudgetEval).toHaveBeenCalled());
    mockBudgetEval.mockClear();

    fireEvent.change(calSelect, { target: { value: 'cal-alt' } });
    await waitFor(() =>
      expect(mockBudgetEval).toHaveBeenCalledWith(
        'sc-1',
        expect.objectContaining({ params: { calendar_id: 'cal-alt' } })
      )
    );
  });
});
