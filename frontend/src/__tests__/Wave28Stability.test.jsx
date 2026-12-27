import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import BudgetingPanel from '../components/workspace/panels/BudgetingPanel';
import { createReloadableLazy } from '../utils/lazyWithRetry';
import { budgetAPI, calendarAPI, scheduleAPI } from '../services/api';

let mockCurrentSite = 'site-A';

jest.mock('../context/SiteContext', () => ({
  useSite: () => ({ currentSiteId: mockCurrentSite }),
}));

jest.mock('../context/ToastContext', () => ({
  useToast: () => ({ showToast: jest.fn() }),
}));

jest.mock('../services/api', () => ({
  budgetAPI: {
    listScenarios: jest.fn(),
    evaluate: jest.fn(),
    updateScenario: jest.fn(),
    createScenario: jest.fn(),
    exportReport: jest.fn(),
    runMonteCarlo: jest.fn(),
    compareScenarios: jest.fn(),
  },
  calendarAPI: {
    getCalendars: jest.fn().mockResolvedValue([]),
  },
  scheduleAPI: {
    listVersions: jest.fn().mockResolvedValue([]),
  },
}));

describe('Wave 28 SIX-26 & stability fixes', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockCurrentSite = 'site-A';
    calendarAPI.getCalendars.mockResolvedValue([]);
    scheduleAPI.listVersions.mockResolvedValue([]);
  });

  test('SIX-26: aborted Site A request cannot re-enable Save/Fork while Site B evaluate is still pending', async () => {
    let rejectA;
    let resolveBList;
    let resolveBEval;

    budgetAPI.listScenarios.mockImplementation((siteId) => {
      if (siteId === 'site-A') {
        return new Promise((_res, rej) => { rejectA = rej; });
      }
      return new Promise((res) => { resolveBList = res; });
    });
    budgetAPI.evaluate.mockImplementation(() => new Promise((res) => { resolveBEval = res; }));

    const { rerender } = render(<BudgetingPanel />);

    // Switch to Site B while Site A list is still pending
    mockCurrentSite = 'site-B';
    rerender(<BudgetingPanel />);

    // Resolve Site B list so draft is present and Site B evaluate starts pending
    await act(async () => {
      resolveBList([{ scenario_id: 'sc-b', site_id: 'site-B', name: 'B Case' }]);
    });
    await waitFor(() => expect(budgetAPI.evaluate).toHaveBeenCalledTimes(1));

    // Now late-abort Site A request
    await act(async () => {
      const err = new Error('canceled');
      err.name = 'AbortError';
      rejectA(err);
    });

    // Save & Evaluate and Fork MUST remain disabled while Site B evaluate is pending!
    expect(screen.getByRole('button', { name: /Save & Evaluate/i })).toBeDisabled();
    expect(screen.getByRole('button', { name: /^Fork$/i })).toBeDisabled();

    // Once Site B evaluate settles, buttons become enabled
    await act(async () => {
      resolveBEval({
        discount_rate_pct: 10,
        schedule_version_name: 'V1',
        kpis: { lom_revenue: 1e6, lom_opex: 5e5, lom_capex: 1e5, lom_ebitda: 5e5, ebitda_margin_pct: 50, npv: 2e5, irr_pct: 18, payback_period: 'P1', aisc_per_saleable_t: 35, breakeven_strip_ratio: 4.0 },
        periods: [],
        unit_cost_waterfall: [],
      });
    });
    await waitFor(() => expect(screen.getByRole('button', { name: /Save & Evaluate/i })).not.toBeDisabled());
  });

  test('SIX-26: aborted Print/PDF export clears stuck loading modal', async () => {
    budgetAPI.listScenarios.mockResolvedValue([{ scenario_id: 'sc-1', site_id: 'site-A', name: 'Base' }]);
    budgetAPI.evaluate.mockResolvedValue({
      discount_rate_pct: 10,
      schedule_version_name: 'V1',
      kpis: { lom_revenue: 1e6, lom_opex: 5e5, lom_capex: 1e5, lom_ebitda: 5e5, ebitda_margin_pct: 50, npv: 2e5, irr_pct: 18, payback_period: 'P1', aisc_per_saleable_t: 35, breakeven_strip_ratio: 4.0 },
      periods: [],
      unit_cost_waterfall: [],
    });
    budgetAPI.exportReport.mockImplementation(() => {
      const err = new Error('canceled');
      err.code = 'ERR_CANCELED';
      return Promise.reject(err);
    });

    render(<BudgetingPanel />);
    await waitFor(() => expect(screen.getByRole('button', { name: /Print \/ PDF/i })).not.toBeDisabled());
    fireEvent.click(screen.getByRole('button', { name: /Print \/ PDF/i }));
    await waitFor(() => expect(screen.queryByText(/Preparing report/i)).not.toBeInTheDocument());
  });

  test('lazyWithRetry.reset increments epoch cleanly', () => {
    const comp = createReloadableLazy(() => Promise.resolve({ default: () => <div>OK</div> }));
    expect(comp.getEpoch()).toBe(0);
    expect(comp.reset()).toBe(1);
    expect(comp.getEpoch()).toBe(1);
  });
});
