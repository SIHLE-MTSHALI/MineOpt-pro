/**
 * Fourth Deep Audit Wave 15 (v2.27.0) — UI-R1 & UI-R2 runtime tests.
 * - UI-R1: Real App ProtectedRoute/ErrorBoundary recovery & WorkspacePage lazy boundary.
 * - UI-R2: BudgetingPanel dedicated per-operation AbortControllers & fork signal forwarding.
 */

import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import '@testing-library/jest-dom';
import ErrorBoundary from '../components/ui/ErrorBoundary';
import { ProtectedRoute } from '../App';
import BudgetingPanel from '../components/workspace/panels/BudgetingPanel';
import { budgetAPI } from '../services/api';

let mockAuthState = {
  isAuthenticated: false,
  loading: false,
  authError: null,
  token: null,
  refreshUser: jest.fn(),
  logout: jest.fn(),
};

jest.mock('../context/AuthContext', () => ({
  AuthProvider: ({ children }) => <>{children}</>,
  useAuth: () => mockAuthState,
}));

jest.mock('../context/SiteContext', () => ({
  SiteProvider: ({ children }) => <>{children}</>,
  useSite: () => ({ currentSiteId: 'site-w15' }),
}));

const mockShowToast = jest.fn();
jest.mock('../context/ToastContext', () => ({
  ToastProvider: ({ children }) => <>{children}</>,
  useToast: () => ({ showToast: mockShowToast }),
}));

jest.mock('../store/workspaceStore', () => ({
  useWorkspaceStore: (selector) =>
    selector({
      activeSubTabIntent: null,
      activeScheduleVersionId: 'sv-w15',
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

describe('Wave 15 Real App Resilience & Budget Abort Isolation (UI-R1, UI-R2)', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockAuthState = {
      isAuthenticated: false,
      loading: false,
      authError: null,
      token: null,
      refreshUser: jest.fn(),
      logout: jest.fn(),
    };
  });

  test('UI-R1: real ProtectedRoute preserves session outage UI and routes cleanly when authenticated', () => {
    mockAuthState = {
      ...mockAuthState,
      isAuthenticated: false,
      authError: 'Gateway 503',
      token: 'preserved-jwt',
    };

    const { rerender } = render(
      <MemoryRouter initialEntries={['/workspace']}>
        <Routes>
          <Route path="/login" element={<div>Login View</div>} />
          <Route
            path="/workspace"
            element={
              <ProtectedRoute>
                <div>Protected Workspace</div>
              </ProtectedRoute>
            }
          />
        </Routes>
      </MemoryRouter>
    );

    expect(screen.getByRole('alert')).toBeInTheDocument();
    expect(screen.getByText(/Authentication Service Unavailable/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Retry Connection/i }));
    expect(mockAuthState.refreshUser).toHaveBeenCalledTimes(1);

    mockAuthState = { ...mockAuthState, isAuthenticated: true, authError: null };
    rerender(
      <MemoryRouter initialEntries={['/workspace']}>
        <Routes>
          <Route path="/login" element={<div>Login View</div>} />
          <Route
            path="/workspace"
            element={
              <ProtectedRoute>
                <div>Protected Workspace</div>
              </ProtectedRoute>
            }
          />
        </Routes>
      </MemoryRouter>
    );
    expect(screen.getByText('Protected Workspace')).toBeInTheDocument();
  });

  test('UI-R1: real ErrorBoundary recovers cleanly via Recover View button after fault clears', () => {
    const consoleErr = jest.spyOn(console, 'error').mockImplementation(() => {});
    let shouldCrash = true;
    const FlakyWorkspacePanel = () => {
      if (shouldCrash) throw new Error('WebGL context lost');
      return <div data-testid="recovered-panel">Workspace Healthy</div>;
    };

    render(
      <ErrorBoundary
        fallbackTitle="3D CAD Viewport Error"
        onReset={() => {
          shouldCrash = false;
        }}
      >
        <FlakyWorkspacePanel />
      </ErrorBoundary>
    );

    expect(screen.getByText('3D CAD Viewport Error')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Recover View/i }));
    expect(screen.getByTestId('recovered-panel')).toHaveTextContent('Workspace Healthy');
    consoleErr.mockRestore();
  });

  test('UI-R2: BudgetingPanel forwards signal on fork and isolates MC vs Compare AbortControllers', async () => {
    const baseScenario = {
      scenario_id: 'sc-base',
      site_id: 'site-w15',
      name: 'Base Case',
      discount_rate_pct: 10,
      product_price_per_t: 120,
    };
    const forkedScenario = {
      ...baseScenario,
      scenario_id: 'sc-fork',
      name: 'Base Case (Downside/Alt)',
    };
    const evalPayload = {
      kpis: { npv: 15000000, irr_pct: 18.5, payback_years: 2.4, total_revenue: 50000000 },
      periods: [],
      unit_cost_waterfall: [],
    };

    budgetAPI.listScenarios.mockResolvedValue([baseScenario]);
    budgetAPI.evaluate.mockResolvedValue(evalPayload);
    budgetAPI.createScenario.mockResolvedValue(forkedScenario);

    const compareSignals = [];
    const mcSignals = [];
    budgetAPI.compareScenarios.mockImplementation((_siteId, cfg) => {
      compareSignals.push(cfg?.signal);
      return new Promise(() => {}); // keep pending to test non-cancellation by MC
    });
    budgetAPI.runMonteCarlo.mockImplementation((_scId, _payload, cfg) => {
      mcSignals.push(cfg?.signal);
      return new Promise(() => {});
    });

    render(<BudgetingPanel />);
    await waitFor(() => expect(budgetAPI.listScenarios).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(budgetAPI.evaluate).toHaveBeenCalledWith('sc-base', expect.objectContaining({ signal: expect.any(AbortSignal) })));

    // Fork MUST forward AbortSignal on both createScenario and evaluate
    fireEvent.click(screen.getByRole('button', { name: /Fork/i }));
    await waitFor(() =>
      expect(budgetAPI.createScenario).toHaveBeenCalledWith(
        'site-w15',
        expect.objectContaining({ name: 'Base Case (Downside/Alt)' }),
        expect.objectContaining({ signal: expect.any(AbortSignal) })
      )
    );
    await waitFor(() =>
      expect(budgetAPI.evaluate).toHaveBeenCalledWith(
        'sc-fork',
        expect.objectContaining({ signal: expect.any(AbortSignal) })
      )
    );

    // Switch to Sensitivity tab and trigger Compare, then MC
    fireEvent.click(screen.getByRole('button', { name: /Sensitivity & Scenarios/i }));
    fireEvent.click(screen.getByRole('button', { name: /Compare All Scenarios/i }));
    expect(compareSignals).toHaveLength(1);
    expect(compareSignals[0]).toBeInstanceOf(AbortSignal);
    expect(compareSignals[0].aborted).toBe(false);

    fireEvent.click(screen.getByRole('button', { name: /Run Monte Carlo/i }));
    expect(mcSignals).toHaveLength(1);
    expect(mcSignals[0]).toBeInstanceOf(AbortSignal);
    expect(mcSignals[0].aborted).toBe(false);
    // Critical UI-R2 invariant: launching MC MUST NOT abort Compare
    expect(compareSignals[0].aborted).toBe(false);
  });
});
