import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import ScheduleGanttPanel from '../components/workspace/panels/ScheduleGanttPanel';
import BudgetingPanel from '../components/workspace/panels/BudgetingPanel';
import ReconciliationPanel from '../components/workspace/panels/ReconciliationPanel';
import ScheduleExportModal from '../components/workspace/modals/ScheduleExportModal';
import ShiftRosterPanel from '../components/workspace/panels/ShiftRosterPanel';
import { useWorkspaceStore } from '../store/workspaceStore';

const mockShowToast = jest.fn();
const mockShowSuccess = jest.fn();
const mockShowError = jest.fn();
let mockCurrentSiteId = 'site-A';

jest.mock('../context/SiteContext', () => ({
  useSite: () => ({
    currentSiteId: mockCurrentSiteId,
    currentSite: { site_id: mockCurrentSiteId, name: mockCurrentSiteId === 'site-A' ? 'Site Alpha' : 'Site Beta' },
  }),
}));

jest.mock('../context/ToastContext', () => ({
  useToast: () => ({
    showToast: mockShowToast,
    showSuccess: mockShowSuccess,
    showError: mockShowError,
  }),
}));

const deferred = () => {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
};

const mockBudgetList = jest.fn();
const mockBudgetEval = jest.fn();
const mockBudgetMc = jest.fn();
const mockBudgetUpdate = jest.fn();
const mockReconKpis = jest.fn();
const mockShiftListVersions = jest.fn();
const mockShiftOverview = jest.fn();
const mockShiftSolve = jest.fn();
const mockGetCalendars = jest.fn();
const mockGetPeriods = jest.fn();
const mockGetPlayback4D = jest.fn();

jest.mock('../services/api', () => ({
  scheduleAPI: {
    getVersions: jest.fn(),
    listVersions: (...args) => mockShiftListVersions(...args),
    getTasks: jest.fn(),
    getPeriods: (...args) => mockGetPeriods(...args),
    getPlayback4D: (...args) => mockGetPlayback4D(...args),
    getDiagnostics: jest.fn().mockResolvedValue(null),
    updateTask: jest.fn(),
  },
  calendarAPI: {
    getCalendars: (...args) => mockGetCalendars(...args),
    listCalendars: (...args) => mockGetCalendars(...args),
    getPeriods: (...args) => mockGetPeriods(...args),
  },
  resourcesAPI: { listBySite: jest.fn().mockResolvedValue([]) },
  configAPI: { getActivityAreas: jest.fn().mockResolvedValue([]) },
  surfaceAPI: { listBySite: jest.fn().mockResolvedValue([]) },
  resourceAPI: { list: jest.fn().mockResolvedValue([]) },
  activityAreaAPI: { list: jest.fn().mockResolvedValue([]) },
  materialTypeAPI: { list: jest.fn().mockResolvedValue([]) },
  precedenceAPI: { list: jest.fn().mockResolvedValue([]) },
  flowAPI: { getFlowResults: jest.fn().mockResolvedValue(null) },
  budgetAPI: {
    listScenarios: (...args) => mockBudgetList(...args),
    evaluate: (...args) => mockBudgetEval(...args),
    runMonteCarlo: (...args) => mockBudgetMc(...args),
    updateScenario: (...args) => mockBudgetUpdate(...args),
    createScenario: jest.fn(),
    deleteScenario: jest.fn(),
    exportReport: jest.fn(),
    compareScenarios: jest.fn().mockResolvedValue({ scenarios: [] }),
  },
  reconciliationAPI: {
    getKpis: (...args) => mockReconKpis(...args),
    surveyDeplete: jest.fn(),
    importActualsCsv: jest.fn(),
    adjustStockpile: jest.fn(),
  },
  scheduleExportAPI: {
    listFormats: jest.fn().mockResolvedValue({ formats: [] }),
    downloadExport: jest.fn().mockResolvedValue('out.xlsx'),
    fetchExportBlob: jest.fn(),
  },
  shiftSchedulingAPI: {
    getRosterOverview: (...args) => mockShiftOverview(...args),
    solve: (...args) => mockShiftSolve(...args),
    createTemplate: jest.fn(),
    createCrew: jest.fn(),
    createPersonnel: jest.fn(),
    createEquipmentUnit: jest.fn(),
    createWindow: jest.fn(),
    removeWindow: jest.fn(),
  },
}));

describe('Wave 48 frontend state consistency & race guards', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockCurrentSiteId = 'site-A';
    act(() => {
      useWorkspaceStore.setState({
        activeScheduleVersionId: 'ver-1',
        activePeriodIndex: 0,
        activePeriodId: 'p-1',
      });
    });
  });

  test('EXP-9-02: ScheduleGanttPanel filters KPIs/tasks by selected calendar and supports All Calendars (Unified)', async () => {
    const { scheduleAPI } = require('../services/api');
    const p1 = { period_id: 'p1', calendar_id: 'cal-1', name: 'C1-P1', start_datetime: '2026-01-01T00:00:00', end_datetime: '2026-01-02T00:00:00', sequence: 1 };
    const p2 = { period_id: 'p2', calendar_id: 'cal-2', name: 'C2-P1', start_datetime: '2026-01-01T00:00:00', end_datetime: '2026-01-02T00:00:00', sequence: 1 };
    mockGetCalendars.mockResolvedValue([
      { calendar_id: 'cal-1', name: 'Cal 1', is_default: true },
      { calendar_id: 'cal-2', name: 'Cal 2' },
    ]);
    mockShiftListVersions.mockResolvedValue([{ version_id: 'ver-1', name: 'V1', status: 'Draft' }]);
    scheduleAPI.getVersions.mockResolvedValue([{ version_id: 'ver-1', name: 'V1', status: 'Draft' }]);
    mockGetPeriods.mockImplementation(async (calId) => {
      if (calId === 'cal-1') return [p1];
      if (calId === 'cal-2') return [p2];
      return [p1, p2];
    });
    mockGetPlayback4D.mockResolvedValue({
      schedule_version_id: 'ver-1',
      calendar_id: 'cal-1',
      periods: [p1, p2],
    });
    scheduleAPI.getTasks.mockResolvedValue([
      { task_id: 't1', period_id: 'p1', planned_quantity: 100, activity_area_id: 'a1', activity_name: 'Area 1', material_name: 'Coal' },
      { task_id: 't2', period_id: 'p2', planned_quantity: 200, activity_area_id: 'a2', activity_name: 'Area 2', material_name: 'Coal' },
    ]);

    render(<ScheduleGanttPanel />);

    await waitFor(() => expect(screen.getByRole('combobox', { name: /calendar/i })).toBeInTheDocument());
    const calSelect = screen.getByRole('combobox', { name: /calendar/i });
    await waitFor(() => expect(calSelect).toHaveValue('cal-1'));
    await waitFor(() => expect(screen.getAllByText(/100\s*t/).length).toBeGreaterThan(0));
    expect(screen.queryByText(/200\s*t/)).not.toBeInTheDocument();

    fireEvent.change(calSelect, { target: { value: 'cal-2' } });
    await waitFor(() => expect(screen.getAllByText(/200\s*t/).length).toBeGreaterThan(0));
    expect(screen.queryByText(/100\s*t/)).not.toBeInTheDocument();

    fireEvent.change(calSelect, { target: { value: '__ALL__' } });
    await waitFor(() => expect(screen.getAllByText(/300\s*t/).length).toBeGreaterThan(0));
  });

  test('EXP-9-03: BudgetingPanel aborts/clears stale MC results, saves Plan: Latest as null, keeps draft on 422 eval', async () => {
    const scenarioA = {
      scenario_id: 'sc-1',
      name: 'Base Case',
      schedule_version_id: 'ver-1',
      calendar_id: 'cal-1',
      updated_at: '2026-12-01T00:00:00Z',
    };
    mockGetCalendars.mockResolvedValue([{ calendar_id: 'cal-1', name: 'Cal 1' }]);
    mockShiftListVersions.mockResolvedValue([{ version_id: 'ver-1', name: 'V1' }]);
    mockBudgetList.mockResolvedValue([scenarioA]);
    mockBudgetEval.mockRejectedValueOnce({ response: { status: 422, data: { detail: 'No tasks in period' } } });
    mockBudgetUpdate.mockResolvedValue({ ...scenarioA, schedule_version_id: null });

    const mcDef = deferred();
    mockBudgetMc.mockReturnValueOnce(mcDef.promise);

    render(<BudgetingPanel />);
    await waitFor(() => expect(screen.getByDisplayValue('Base Case')).toBeInTheDocument());

    // 422 evaluate keeps scenarios & draft editable
    expect(screen.getByDisplayValue('Base Case')).toBeEnabled();

    // Saving "Plan: Latest" sends schedule_version_id: null (not activeScheduleVersionId)
    const planSelect = screen.getByLabelText(/budget schedule version/i);
    fireEvent.change(planSelect, { target: { value: '' } });
    fireEvent.click(screen.getByRole('button', { name: /save/i }));
    await waitFor(() => expect(mockBudgetUpdate).toHaveBeenCalled());
    expect(mockBudgetUpdate.mock.calls[0][1].schedule_version_id).toBeNull();

    // Switch to Sensitivity / Monte Carlo tab and start pending MC run
    fireEvent.click(screen.getByRole('button', { name: /sensitivity/i }));
    const mcBtn = await screen.findByRole('button', { name: /run monte carlo/i });
    fireEvent.click(mcBtn);
    await waitFor(() => expect(mockBudgetMc).toHaveBeenCalledTimes(1));

    // Change calendar/scenario context to abort & invalidate pending MC result
    const calSelect = screen.getByLabelText(/budget calendar/i);
    fireEvent.change(calSelect, { target: { value: '' } });
    await act(async () => {
      mcDef.resolve({ p10_npv: 999999, p50_npv: 1234567, p90_npv: 2000000, iterations: 1000 });
    });
    expect(screen.queryByText(/1[\s,\u00a0]?234[\s,\u00a0]?567/)).not.toBeInTheDocument();
  });

  test('EXP-9-04: ReconciliationPanel ignores stale KPI response after site switch', async () => {
    const defA = deferred();
    const defB = deferred();
    mockReconKpis
      .mockReturnValueOnce(defA.promise)
      .mockReturnValueOnce(defB.promise);

    const { rerender } = render(<ReconciliationPanel />);
    mockCurrentSiteId = 'site-B';
    rerender(<ReconciliationPanel />);

    await act(async () => {
      defB.resolve({ planned_tonnes: 2222, mine_actual_tonnes: 2000, entries: [] });
    });
    await waitFor(() => expect(screen.getByText(/2[\s,\u00a0]?222/)).toBeInTheDocument());

    await act(async () => {
      defA.resolve({ planned_tonnes: 9999, mine_actual_tonnes: 9000, entries: [] });
    });
    expect(screen.queryByText(/9[\s,\u00a0]?999/)).not.toBeInTheDocument();
    expect(screen.getByText(/2[\s,\u00a0]?222/)).toBeInTheDocument();
  });

  test('EXP-9-06: ScheduleExportModal restores captured period when closed mid-storyboard', async () => {
    jest.useFakeTimers();
    const canvas = document.createElement('canvas');
    canvas.setAttribute('data-mineopt-viewport', 'true');
    canvas.getContext = () => ({
      fillStyle: '',
      font: '',
      fillRect: jest.fn(),
      drawImage: jest.fn(),
      fillText: jest.fn(),
    });
    document.body.appendChild(canvas);

    const origCreate = document.createElement.bind(document);
    jest.spyOn(document, 'createElement').mockImplementation((tag) => {
      const el = origCreate(tag);
      if (tag === 'canvas') {
        el.getContext = () => ({
          fillStyle: '',
          font: '',
          fillRect: jest.fn(),
          drawImage: jest.fn(),
          fillText: jest.fn(),
        });
        el.toBlob = (cb) => cb(new Blob(['png'], { type: 'image/png' }));
      }
      return el;
    });

    const periods = [
      { period_id: 'p-1', name: 'P1' },
      { period_id: 'p-2', name: 'P2' },
      { period_id: 'p-3', name: 'P3' },
    ];
    act(() => {
      useWorkspaceStore.setState({ activePeriodIndex: 1, activePeriodId: 'p-2' });
    });

    const { rerender } = render(
      <ScheduleExportModal open={true} onClose={jest.fn()} versionId="ver-1" versionName="V1" periods={periods} />
    );

    fireEvent.click(screen.getByRole('button', { name: /multi-period storyboard/i }));
    await act(async () => {
      jest.advanceTimersByTime(50);
    });
    // Close modal mid-capture
    rerender(
      <ScheduleExportModal open={false} onClose={jest.fn()} versionId="ver-1" versionName="V1" periods={periods} />
    );

    expect(useWorkspaceStore.getState().activePeriodIndex).toBe(1);
    expect(useWorkspaceStore.getState().activePeriodId).toBe('p-2');

    document.body.removeChild(canvas);
    jest.restoreAllMocks();
    jest.useRealTimers();
  });

  test('ShiftRosterPanel exposes schedule version selector and forwards schedule_version_id', async () => {
    mockGetCalendars.mockResolvedValue([{ calendar_id: 'cal-1', name: 'Shift Cal' }]);
    mockShiftListVersions.mockResolvedValue([{ version_id: 'ver-2', name: 'Plan B', status: 'Draft' }]);
    mockShiftOverview.mockResolvedValue({
      calendar_id: 'cal-1',
      resources: [],
      periods: [{ period_id: 'p1', name: 'Day 1', duration_hours: 12 }],
      templates: [],
      crews: [],
      personnel: [],
      equipment_units: [],
      qualifications: [],
      windows: [],
      assignments: [],
      capacity_rollup: [],
    });
    mockShiftSolve.mockResolvedValue({ status: 'OPTIMAL', coverage_pct: 100, capacity_updates: 0 });

    render(<ShiftRosterPanel />);
    const verSelect = await screen.findByLabelText(/shift schedule version/i);
    await waitFor(() => expect(screen.getByRole('option', { name: /plan b/i })).toBeInTheDocument());
    fireEvent.change(verSelect, { target: { value: 'ver-2' } });

    await waitFor(() =>
      expect(mockShiftOverview).toHaveBeenCalledWith('site-A', 'cal-1', 'ver-2', expect.any(Object))
    );

    fireEvent.click(screen.getByRole('button', { name: /solve shift roster/i }));
    await waitFor(() =>
      expect(mockShiftSolve).toHaveBeenCalledWith(
        expect.objectContaining({ schedule_version_id: 'ver-2' })
      )
    );
  });

  test('Wave 48 R1-H2: ScheduleExportModal resets busyFmt when closed mid-download', async () => {
    const { scheduleExportAPI } = require('../services/api');
    const dlDef = deferred();
    scheduleExportAPI.downloadExport.mockReturnValueOnce(dlDef.promise);

    const { rerender } = render(
      <ScheduleExportModal
        open={true}
        onClose={jest.fn()}
        versionId="ver-1"
        versionName="V1"
        periods={[{ period_id: 'p-1', name: 'P1' }]}
      />
    );
    const dlBtns = screen.getAllByRole('button', { name: /download/i });
    fireEvent.click(dlBtns[0]);
    expect(dlBtns[0]).toBeDisabled();

    // Close and reopen while download is still pending
    rerender(
      <ScheduleExportModal
        open={false}
        onClose={jest.fn()}
        versionId="ver-1"
        versionName="V1"
        periods={[{ period_id: 'p-1', name: 'P1' }]}
      />
    );
    rerender(
      <ScheduleExportModal
        open={true}
        onClose={jest.fn()}
        versionId="ver-1"
        versionName="V1"
        periods={[{ period_id: 'p-1', name: 'P1' }]}
      />
    );
    const reopenedBtns = screen.getAllByRole('button', { name: /download/i });
    expect(reopenedBtns[0]).not.toBeDisabled();

    await act(async () => {
      dlDef.resolve('late.html');
    });
  });

  test('Wave 48 R1-M1: ShiftRosterPanel never sends Site A calendar_id against Site B on site switch', async () => {
    mockGetCalendars
      .mockResolvedValueOnce([{ calendar_id: 'cal-A', name: 'Cal A' }])
      .mockResolvedValueOnce([{ calendar_id: 'cal-B', name: 'Cal B' }]);
    mockShiftListVersions
      .mockResolvedValueOnce([{ version_id: 'ver-1', name: 'V1' }])
      .mockResolvedValueOnce([]);
    mockShiftOverview.mockImplementation(async (siteId) => ({
      calendar_id: siteId === 'site-A' ? 'cal-A' : 'cal-B',
      resources: [],
      periods: [],
      templates: [],
      crews: [],
      personnel: [],
      equipment_units: [],
      qualifications: [],
      windows: [],
      assignments: [],
      capacity_rollup: [],
    }));

    const { rerender } = render(<ShiftRosterPanel />);
    await waitFor(() =>
      expect(mockShiftOverview).toHaveBeenCalledWith('site-A', undefined, 'ver-1', expect.any(Object))
    );
    mockShiftOverview.mockClear();
    mockCurrentSiteId = 'site-B';
    rerender(<ShiftRosterPanel />);

    await waitFor(() => expect(mockShiftOverview).toHaveBeenCalled());
    for (const call of mockShiftOverview.mock.calls) {
      if (call[0] === 'site-B') {
        expect(call[1]).not.toBe('cal-A');
        expect(call[2]).not.toBe('ver-1');
      }
    }
  });
});
