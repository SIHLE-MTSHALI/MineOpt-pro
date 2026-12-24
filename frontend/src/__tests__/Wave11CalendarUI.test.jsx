import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import ProjectSetupModal from '../components/workspace/modals/ProjectSetupModal';
import { calendarAPI } from '../services/api';

const mockShowToast = jest.fn();

jest.mock('../services/api', () => ({
  calendarAPI: {
    getCalendars: jest.fn(),
    getPeriods: jest.fn(),
    deleteCalendar: jest.fn(),
    updateCalendar: jest.fn(),
    generateCalendar: jest.fn(),
    updatePeriod: jest.fn(),
    splitPeriod: jest.fn(),
    mergePeriods: jest.fn(),
  },
  configAPI: {
    getMaterialTypes: jest.fn().mockResolvedValue([]),
    getQualityFields: jest.fn().mockResolvedValue([]),
  },
  crsAPI: {
    getSystems: jest.fn().mockResolvedValue([]),
  },
  resourcesAPI: {
    listBySite: jest.fn().mockResolvedValue([]),
  },
}));

jest.mock('../context/SiteContext', () => ({
  useSite: () => ({
    currentSiteId: 'site-1',
    currentSite: { site_id: 'site-1', name: 'Test Mine' },
    selectSite: jest.fn(),
    reloadSites: jest.fn(),
  }),
}));

jest.mock('../context/ToastContext', () => ({
  useToast: () => ({ showToast: mockShowToast }),
}));

jest.mock('../store/workspaceStore', () => ({
  useWorkspaceStore: (selector) => selector({ bumpSceneRevision: jest.fn() }),
}));

describe('Wave 11 Calendar UI (CAL-10 / UI-R3)', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    calendarAPI.getCalendars.mockResolvedValue([
      {
        calendar_id: 'cal-a',
        name: 'Cal A',
        period_granularity_type: 'Day',
        default_period_hours: 24,
        is_default: true,
      },
      {
        calendar_id: 'cal-b',
        name: 'Cal B',
        period_granularity_type: 'Week',
        default_period_hours: 168,
        is_default: false,
      },
    ]);
  });

  test('aborts stale period request when switching calendars and surfaces errors via toast', async () => {
    const signals = [];
    let resolveA;
    calendarAPI.getPeriods.mockImplementation((calId, opts) => {
      signals.push({ calId, signal: opts?.signal });
      if (calId === 'cal-a') {
        return new Promise((res) => { resolveA = res; });
      }
      return Promise.resolve([
        { period_id: 'pb-1', name: 'CalB-W1', duration_hours: 168, is_working_period: true, is_maintenance_window: false },
      ]);
    });

    render(<ProjectSetupModal isOpen onClose={jest.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: /Calendars/i }));
    await screen.findByText(/Cal A/);

    fireEvent.click(screen.getByText(/Cal A/));
    fireEvent.click(screen.getByText(/Cal B/));

    expect(signals[0].calId).toBe('cal-a');
    expect(signals[0].signal).toBeInstanceOf(AbortSignal);
    expect(signals[0].signal.aborted).toBe(true);

    await screen.findByText(/CalB-W1/);
    // Even if stale response A resolves late, it must NOT replace Cal B's rows
    resolveA([{ period_id: 'pa-1', name: 'StaleCalA', duration_hours: 24, is_working_period: true, is_maintenance_window: false }]);
    await waitFor(() => {
      expect(screen.queryByText(/StaleCalA/)).not.toBeInTheDocument();
      expect(screen.getByText(/CalB-W1/)).toBeInTheDocument();
    });

    // Real failure shows error toast
    calendarAPI.getPeriods.mockRejectedValueOnce(new Error('Network down'));
    fireEvent.click(screen.getByText(/Cal B/)); // collapse
    fireEvent.click(screen.getByText(/Cal B/)); // expand again
    await waitFor(() => {
      expect(mockShowToast).toHaveBeenCalledWith('Failed to load calendar periods', 'error');
    });
  });

  test('confirms before deleting default calendar and aborts when cancelled', async () => {
    const confirmSpy = jest.spyOn(window, 'confirm').mockReturnValue(false);
    render(<ProjectSetupModal isOpen onClose={jest.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: /Calendars/i }));
    await screen.findByText(/Cal A/);

    const delButtons = screen.getAllByTitle('Delete Calendar');
    fireEvent.click(delButtons[0]);

    expect(confirmSpy).toHaveBeenCalledTimes(1);
    expect(confirmSpy.mock.calls[0][0]).toMatch(/DEFAULT/i);
    expect(calendarAPI.deleteCalendar).not.toHaveBeenCalled();

    confirmSpy.mockReturnValue(true);
    calendarAPI.deleteCalendar.mockResolvedValueOnce({ deleted: true });
    fireEvent.click(delButtons[0]);
    await waitFor(() => {
      expect(calendarAPI.deleteCalendar).toHaveBeenCalledWith('cal-a');
    });
    confirmSpy.mockRestore();
  });
});
