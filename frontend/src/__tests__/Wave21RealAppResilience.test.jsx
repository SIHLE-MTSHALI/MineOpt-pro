/**
 * Fifth Deep Audit Wave 21 (v2.33.0) — DEL-F04 & DEL-F05 runtime resilience tests.
 * - DEL-F05: createReloadableLazy + ErrorBoundary genuinely retries a rejected dynamic
 *            import on "Recover View" instead of rethrowing React's cached rejection.
 * - DEL-F04: BudgetingPanel unified scenarioOpSeqRef & ref-counted busyCount prevent a
 *            stale Fork A response from overwriting a newer Select B or clearing busy early.
 */

import React, { Suspense, useState } from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom';
import ErrorBoundary from '../components/ui/ErrorBoundary';
import { createReloadableLazy } from '../utils/lazyWithRetry';
import BudgetingPanel from '../components/workspace/panels/BudgetingPanel';
import { budgetAPI } from '../services/api';

jest.mock('../context/SiteContext', () => ({
  useSite: () => ({ currentSiteId: 'site-w21' }),
}));

jest.mock('../context/ToastContext', () => ({
  useToast: () => ({ showToast: jest.fn() }),
}));

jest.mock('../store/workspaceStore', () => ({
  useWorkspaceStore: (selector) =>
    selector({
      activeSubTabIntent: null,
      activeScheduleVersionId: 'sv-w21',
    }),
}));

jest.mock('../components/common/ReportPrintModal', () => () => null);

jest.mock('../services/api', () => ({
  budgetAPI: {
    listScenarios: jest.fn(),
    createScenario: jest.fn(),
    updateScenario: jest.fn(),
    evaluate: jest.fn(),
    runMonteCarlo: jest.fn(),
    compareScenarios: jest.fn(),
    exportReport: jest.fn(),
  },
}));

describe('Wave 21 Real Resilience & Budget Race Safety (DEL-F04, DEL-F05)', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  test('DEL-F05: createReloadableLazy recovers genuinely after a rejected dynamic chunk import', async () => {
    const consoleErr = jest.spyOn(console, 'error').mockImplementation(() => {});
    let attempts = 0;
    const ReloadablePanel = createReloadableLazy(() => {
      attempts += 1;
      if (attempts === 1) {
        return Promise.reject(new Error('ChunkLoadError: Loading chunk 42 failed'));
      }
      return Promise.resolve({
        default: () => <div data-testid="chunk-recovered">Chunk Loaded v2</div>,
      });
    });

    function Harness() {
      const [nonce, setNonce] = useState(0);
      return (
        <ErrorBoundary
          fallbackTitle="Panel Chunk Error"
          onReset={() => {
            ReloadablePanel.reset();
            setNonce((n) => n + 1);
          }}
        >
          <Suspense fallback={<div>Loading chunk...</div>}>
            <ReloadablePanel reloadNonce={nonce} />
          </Suspense>
        </ErrorBoundary>
      );
    }

    render(<Harness />);
    expect(await screen.findByText('Panel Chunk Error')).toBeInTheDocument();
    expect(attempts).toBe(1);

    fireEvent.click(screen.getByRole('button', { name: /Recover View/i }));
    expect(await screen.findByTestId('chunk-recovered')).toHaveTextContent('Chunk Loaded v2');
    expect(attempts).toBe(2);
    consoleErr.mockRestore();
  });

  test('DEL-F04: stale Fork A response cannot overwrite newly selected Scenario B', async () => {
    const scA = { scenario_id: 'sc-a', site_id: 'site-w21', name: 'Scenario A', discount_rate_pct: 10, product_price_per_t: 100 };
    const scB = { scenario_id: 'sc-b', site_id: 'site-w21', name: 'Scenario B', discount_rate_pct: 12, product_price_per_t: 130 };
    const mkEval = (npv) => ({
      kpis: {
        lom_revenue: 10000000,
        lom_opex: 4000000,
        lom_capex: 1000000,
        lom_ebitda: 6000000,
        lom_free_cashflow: 5000000,
        npv,
        irr_pct: 18,
        irr_status: 'converged',
        payback_period: 'Y2',
        aisc_per_saleable_t: 40,
        breakeven_price_per_t: 55,
        breakeven_strip_ratio: 4.0,
        total_rom_coal_tonnes: 100000,
        total_saleable_tonnes: 80000,
        total_waste_bcm: 200000,
        overall_strip_ratio: 2.0,
        blended_coal_price_per_t: 100,
        effective_yield_pct: 80,
      },
      cost_breakdown: {},
      periods: [],
      tornado: [],
      provenance: { is_bankable: true, valuation_basis: 'schedule_driven' },
      warnings: [],
    });

    budgetAPI.listScenarios.mockResolvedValue([scA, scB]);
    let resolveForkA;
    budgetAPI.createScenario.mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveForkA = resolve;
        })
    );
    budgetAPI.evaluate.mockImplementation((id) =>
      Promise.resolve(mkEval(id === 'sc-b' ? 222000000 : id === 'sc-fork-a' ? 999000000 : 111000000))
    );

    render(<BudgetingPanel />);
    const select = await screen.findByLabelText(/Budget scenario/i);
    await waitFor(() => expect(screen.getByText(/\$111\.00M/i)).toBeInTheDocument());

    // Start Fork A (hangs pending)
    fireEvent.click(screen.getByRole('button', { name: /Fork/i }));
    await waitFor(() => expect(budgetAPI.createScenario).toHaveBeenCalledTimes(1));
    const forkSignal = budgetAPI.createScenario.mock.calls[0][2]?.signal;

    // User switches to Scenario B while Fork A is still in flight
    fireEvent.change(select, { target: { value: 'sc-b' } });
    expect(forkSignal?.aborted).toBe(true);
    await waitFor(() => expect(screen.getByText(/\$222\.00M/i)).toBeInTheDocument());

    // Stale Fork A resolves late — MUST be ignored!
    await act(async () => {
      resolveForkA({ ...scA, scenario_id: 'sc-fork-a', name: 'Scenario A (Downside/Alt)' });
    });

    expect(select.value).toBe('sc-b');
    expect(screen.getByText(/\$222\.00M/i)).toBeInTheDocument();
    expect(screen.queryByText(/\$999\.00M/i)).not.toBeInTheDocument();
  });
});
