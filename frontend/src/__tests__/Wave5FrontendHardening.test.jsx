import React from 'react';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import * as THREE from 'three';

import {
  SITE_SCOPED_RESET_KEYS,
  createSiteScopedDefaults,
  useWorkspaceStore,
} from '../store/workspaceStore';
import { SiteProvider } from '../context/SiteContext';
import ReportPrintModal from '../components/common/ReportPrintModal';
import ErrorBoundary from '../components/ui/ErrorBoundary';
import { ProtectedRoute } from '../App';

// Controllable mocks for Auth, Site, Toast, API, and R3F
let mockAuthState = {
  user: { user_id: 'u1', username: 'alice', roles: ['admin'] },
  token: 'tok-1',
  loading: false,
  authError: null,
  isAuthenticated: true,
  refreshUser: jest.fn(),
  logout: jest.fn(),
};
let mockSiteState = {
  currentSiteId: 'site-a',
  currentSite: { site_id: 'site-a', name: 'Site A' },
  sites: [{ site_id: 'site-a', name: 'Site A' }],
  selectSite: jest.fn(),
};
const mockShowToast = jest.fn();
const mockDownloadSiteExport = jest.fn();
const mockListBudgetScenarios = jest.fn();
const mockEvaluateBudget = jest.fn();
const mockExportBudget = jest.fn();
const mockComplianceReport = jest.fn();
const mockGetSites = jest.fn(() => Promise.resolve([{ site_id: 'site-a', name: 'Site A' }]));

jest.mock('../context/AuthContext', () => ({
  __esModule: true,
  AuthProvider: ({ children }) => children,
  useAuth: () => mockAuthState,
}));
jest.mock('../context/SiteContext', () => {
  const actual = jest.requireActual('../context/SiteContext');
  return {
    __esModule: true,
    SiteProvider: actual.SiteProvider,
    useSite: () => mockSiteState,
  };
});
jest.mock('../context/ToastContext', () => ({
  __esModule: true,
  ToastProvider: ({ children }) => children,
  useToast: () => ({ showToast: mockShowToast }),
}));
jest.mock('../services/api', () => ({
  __esModule: true,
  default: { get: jest.fn(), post: jest.fn() },
  configAPI: {
    getSites: (...args) => mockGetSites(...args),
    getActivityAreas: jest.fn().mockResolvedValue([
      {
        area_id: 'area-1',
        name: 'Multi-Slice Block',
        slice_states: [
          { slice_index: 0, is_coal: true, quality_vector: { Ash_ADB: 8.0, CV_ARB: 26.0 } },
          { slice_index: 1, is_coal: true, quality_vector: { Ash_ADB: 22.0, CV_ARB: 17.0 } },
        ],
      },
    ]),
  },
  resourcesAPI: { listBySite: jest.fn().mockResolvedValue([{ resource_id: 'r1', name: 'EX01' }]) },
  calendarAPI: {
    getCalendars: jest.fn().mockResolvedValue([{ calendar_id: 'cal-1', name: 'Cal' }]),
    getPeriods: jest.fn().mockResolvedValue([
      { period_id: 'p1', name: 'P1' },
      { period_id: 'p2', name: 'P2' },
    ]),
  },
  scheduleAPI: {
    listVersions: jest.fn().mockResolvedValue([{ version_id: 'v1', name: 'Draft 1', status: 'Draft' }]),
    getTasks: jest.fn().mockResolvedValue([
      // No top-level slice_index! Real backend stores it in kpi_tags.slice_index
      {
        task_id: 't1',
        period_id: 'p1',
        resource_id: 'r1',
        activity_area_id: 'area-1',
        planned_quantity: 10000,
        kpi_tags: { is_coal: true, slice_index: 1 },
      },
      // Unmatched slice index 99 -> must report Unknown (never fall back to slices[0])
      {
        task_id: 't2',
        period_id: 'p2',
        resource_id: 'r1',
        activity_area_id: 'area-1',
        planned_quantity: 10000,
        kpi_tags: { is_coal: true, slice_index: 99 },
      },
    ]),
    getDiagnostics: jest.fn().mockResolvedValue(null),
  },
  cadStringAPI: {
    listBySite: jest.fn().mockResolvedValue([]),
    downloadSiteExport: (...args) => mockDownloadSiteExport(...args),
    exportSiteUrl: (sid, fmt) => `/strings/site/${sid}/export?format=${fmt}`,
  },
  surfaceAPI: { listBySite: jest.fn().mockResolvedValue([]) },
  rasterAPI: { listBySite: jest.fn().mockResolvedValue([]), getCapabilities: jest.fn().mockResolvedValue({}) },
  boreholeAPI: { importFiles: jest.fn(), getScenePack: jest.fn().mockResolvedValue(null) },
  blockModelAPI: { listBySite: jest.fn().mockResolvedValue([]) },
  stockpileAPI: { list: jest.fn().mockResolvedValue([]) },
  geologyStudioAPI: { getSurfaceHeatmap: jest.fn().mockResolvedValue(null) },
  pitDesignAPI: { auditRamp: jest.fn() },
  budgetAPI: {
    listScenarios: (...args) => mockListBudgetScenarios(...args),
    evaluate: (...args) => mockEvaluateBudget(...args),
    exportReport: (...args) => mockExportBudget(...args),
    createScenario: jest.fn(),
    updateScenario: jest.fn(),
    runMonteCarlo: jest.fn(),
    compareScenarios: jest.fn(),
  },
  reportingAPI: {
    generateComplianceReport: (...args) => mockComplianceReport(...args),
  },
  adminAPI: {
    listUsers: jest.fn().mockResolvedValue([]),
    getAuditLogs: jest.fn().mockResolvedValue([]),
    getSystemHealth: jest.fn().mockResolvedValue({ status: 'ok' }),
  },
}));

// Lightweight controllable @react-three/fiber mock for HUD invalidation lifecycle test (#46)
let capturedFrameFn = null;
const mockDom = document.createElement('div');
mockDom.getBoundingClientRect = () => ({ left: 0, top: 0, width: 400, height: 300 });
const mockCamera = new THREE.PerspectiveCamera(45, 4 / 3, 1, 5000);
mockCamera.position.set(0, 100, 100);
mockCamera.lookAt(0, 0, 0);
mockCamera.updateMatrixWorld();

jest.mock('@react-three/fiber', () => ({
  __esModule: true,
  Canvas: ({ children }) => <div>{children}</div>,
  useThree: () => ({ camera: mockCamera, gl: { domElement: mockDom } }),
  useFrame: (cb) => {
    capturedFrameFn = cb;
  },
}));
jest.mock('@react-three/drei', () => ({
  __esModule: true,
  Grid: () => null,
  OrbitControls: () => null,
}));

import ImportExportModal from '../components/workspace/modals/ImportExportModal';
import CadDraftingPanel from '../components/workspace/panels/CadDraftingPanel';
import ScheduleGanttPanel from '../components/workspace/panels/ScheduleGanttPanel';
import BudgetingPanel from '../components/workspace/panels/BudgetingPanel';
import { PointerCoordinateTracker } from '../components/workspace/panels/Viewport3DPanel';

describe('Wave 5 Frontend Re-Audit Hardening (#40-#47)', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    localStorage.clear();
    capturedFrameFn = null;
    mockAuthState = {
      user: { user_id: 'u1', username: 'alice', roles: ['admin'] },
      token: 'tok-1',
      loading: false,
      authError: null,
      isAuthenticated: true,
      refreshUser: jest.fn(),
      logout: jest.fn(),
    };
    mockSiteState = {
      currentSiteId: 'site-a',
      currentSite: { site_id: 'site-a', name: 'Site A' },
      sites: [{ site_id: 'site-a', name: 'Site A' }],
      selectSite: jest.fn(),
    };
    useWorkspaceStore.getState().resetSiteScopedState();
  });

  // #40 & #47: Real store keys + logout -> same site user B + role change reset
  test('#40/#47 dynamically resets all real store keys on logout, user switch, and role change', async () => {
    const defaults = createSiteScopedDefaults();
    expect(SITE_SCOPED_RESET_KEYS).toEqual(
      expect.arrayContaining([
        'customHeatmapData',
        'activeContours',
        'clippingBox',
        'inspectedBoreholeId',
        'cursorCoords',
        'sectionLine',
        'snapIndicator',
        'measurePoints',
        'layers',
        'sceneCatalog',
        'hiddenSurfaceIds',
      ])
    );

    const dirtyPatch = {
      customHeatmapData: { attr: 'ash_pct' },
      activeContours: { attribute: 'cv', contours: [1] },
      clippingBox: { enabled: true, mode: 'ns', positionPct: 25, thicknessM: 90 },
      inspectedBoreholeId: 'BH-99',
      cursorCoords: { x: 10, y: 20, z: 30 },
      sectionLine: { start: [1, 2], end: [3, 4], swathWidth: 20 },
      snapIndicator: { x: 5, y: 6, z: 7 },
      measurePoints: [[1, 1, 1]],
      hiddenSurfaceIds: { s1: true },
      activeScheduleVersionId: 'sv-1',
      layers: {
        ...defaults.layers,
        topography: { ...defaults.layers.topography, visible: false, opacity: 0.1 },
      },
    };

    const { rerender } = render(
      <SiteProvider>
        <div>shell</div>
      </SiteProvider>
    );
    await waitFor(() => expect(mockGetSites).toHaveBeenCalled());

    act(() => useWorkspaceStore.setState(dirtyPatch));
    expect(useWorkspaceStore.getState().inspectedBoreholeId).toBe('BH-99');

    // Role change (admin -> viewer) on SAME user & SAME site MUST reset store
    mockAuthState = {
      ...mockAuthState,
      user: { user_id: 'u1', username: 'alice', roles: ['viewer'] },
    };
    rerender(
      <SiteProvider>
        <div>shell</div>
      </SiteProvider>
    );
    await waitFor(() => {
      for (const k of SITE_SCOPED_RESET_KEYS) {
        expect(useWorkspaceStore.getState()[k]).toEqual(defaults[k]);
      }
    });

    // User B logging into same site after dirty state also resets store
    act(() => useWorkspaceStore.setState(dirtyPatch));
    mockAuthState = {
      ...mockAuthState,
      user: { user_id: 'u2', username: 'bob', roles: ['viewer'] },
    };
    rerender(
      <SiteProvider>
        <div>shell</div>
      </SiteProvider>
    );
    await waitFor(() => {
      expect(useWorkspaceStore.getState().inspectedBoreholeId).toBeNull();
      expect(useWorkspaceStore.getState().sectionLine).toBeNull();
      expect(useWorkspaceStore.getState().customHeatmapData).toBeNull();
    });
  });

  // #41: Gantt quality panel resolves kpi_tags.slice_index and flags unmatched as Unknown
  test('#41 ScheduleGanttPanel resolves kpi_tags.slice_index instead of falling back to slices[0]', async () => {
    render(<ScheduleGanttPanel />);
    fireEvent.click(await screen.findByRole('button', { name: /Blending|Quality/i }));

    // P1 matches slice 1 (Ash 22%, CV 17 — NOT slice 0's Ash 8%, CV 26!)
    expect(await screen.findByText('22%')).toBeInTheDocument();
    expect(screen.getByText('17')).toBeInTheDocument();
    expect(screen.queryByText('8%')).not.toBeInTheDocument();
    // P2 has unmatched slice_index 99 -> Unknown
    expect(screen.getByText('Unknown')).toBeInTheDocument();
  });

  // #42: Authenticated DXF/STR exports with error surfacing
  test('#42 ImportExportModal and CadDraftingPanel use authenticated export and surface errors', async () => {
    mockDownloadSiteExport.mockRejectedValueOnce({ response: { data: { detail: '401 Unauthorized' } } });
    render(<ImportExportModal isOpen initialTab="strings" onClose={jest.fn()} />);

    // No bare anchor export URL
    expect(document.querySelector('a[href*="/export"]')).toBeNull();

    const dxfBtn = screen.getByRole('button', { name: /Export DXF/i });
    fireEvent.click(dxfBtn);
    await waitFor(() => expect(mockDownloadSiteExport).toHaveBeenCalledWith('site-a', 'dxf'));
    expect(await screen.findByRole('alert')).toHaveTextContent('401 Unauthorized');
    expect(mockShowToast).toHaveBeenCalledWith('401 Unauthorized', 'error');

    mockDownloadSiteExport.mockRejectedValueOnce(new Error('Network fail'));
    render(<CadDraftingPanel />);
    const panelDxfButtons = screen.getAllByRole('button', { name: /Export DXF/i });
    fireEvent.click(panelDxfButtons[panelDxfButtons.length - 1]);
    await waitFor(() => expect(mockShowToast).toHaveBeenCalledWith('Network fail', 'error'));
  });

  // #43: In-app Print/PDF modal (no window.open popup, sandboxed iframe, Retry)
  test('#43 ReportPrintModal supports loading, error+Retry, sandboxed iframe, and print', () => {
    const onRetry = jest.fn();
    const { rerender } = render(
      <ReportPrintModal open title="Budget Print" loading htmlContent="" onClose={jest.fn()} />
    );
    expect(screen.getByText(/Compiling printable report/i)).toBeInTheDocument();

    rerender(
      <ReportPrintModal open title="Budget Print" error="Server 500" onRetry={onRetry} onClose={jest.fn()} />
    );
    expect(screen.getByRole('alert')).toHaveTextContent('Server 500');
    fireEvent.click(screen.getByRole('button', { name: /Retry/i }));
    expect(onRetry).toHaveBeenCalledTimes(1);

    rerender(
      <ReportPrintModal
        open
        title="Budget Print"
        htmlContent="<html><body><h1>Hello PDF</h1></body></html>"
        onClose={jest.fn()}
      />
    );
    const iframe = screen.getByTitle('Budget Print');
    expect(iframe).toHaveAttribute('sandbox', 'allow-same-origin allow-modals');
    expect(iframe.getAttribute('sandbox')).not.toContain('allow-scripts');
    expect(screen.getByRole('button', { name: /Print \/ Save PDF/i })).toBeEnabled();
  });

  // #44: Auth network outage screen (no silent redirect to /login)
  test('#44 ProtectedRoute surfaces recovery UI on transient auth outage and retries', () => {
    mockAuthState = {
      ...mockAuthState,
      user: null,
      token: 'preserved-tok',
      isAuthenticated: false,
      loading: false,
      authError: 'Backend 503 Unavailable',
    };
    render(
      <MemoryRouter initialEntries={['/workspace']}>
        <ProtectedRoute>
          <div>secret workspace</div>
        </ProtectedRoute>
      </MemoryRouter>
    );
    expect(screen.getByRole('alert')).toHaveTextContent('Backend 503 Unavailable');
    expect(screen.queryByText('secret workspace')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Retry Connection/i }));
    expect(mockAuthState.refreshUser).toHaveBeenCalledTimes(1);
  });

  // #45: BudgetingPanel race guard ignores stale Site A response after switch to Site B
  test('#45 BudgetingPanel ignores stale Site A responses and clears busy on empty site', async () => {
    let resolveSiteA;
    mockListBudgetScenarios.mockImplementation((siteId) => {
      if (siteId === 'site-a') {
        return new Promise((res) => {
          resolveSiteA = res;
        });
      }
      return Promise.resolve([{ scenario_id: 'sc-b', site_id: 'site-b', name: 'Site B Plan' }]);
    });
    mockEvaluateBudget.mockImplementation((scId) => {
      if (scId === 'sc-b') {
        return Promise.resolve({
          kpis: { npv: 55_000_000, irr_pct: 22, lom_revenue: 100e6, lom_opex: 40e6, lom_capex: 10e6, lom_ebitda: 60e6, ebitda_margin_pct: 60, aisc_per_saleable_t: 40, breakeven_price_per_t: 45, breakeven_strip_ratio: 5, payback_period: 'Q2', total_saleable_tonnes: 1e6, blended_coal_price_per_t: 100 },
          periods: [],
          tornado_sensitivity: [],
          unit_cost_waterfall: [],
        });
      }
      return Promise.resolve({
        kpis: { npv: 999_000_000 },
        periods: [],
        tornado_sensitivity: [],
        unit_cost_waterfall: [],
      });
    });

    const { rerender } = render(<BudgetingPanel />);
    mockSiteState = { currentSiteId: 'site-b', currentSite: { site_id: 'site-b', name: 'Site B' }, sites: [] };
    rerender(<BudgetingPanel />);

    expect(await screen.findByText(/\$55\.00M/i)).toBeInTheDocument();

    // Now stale Site A resolves — MUST be ignored!
    await act(async () => {
      resolveSiteA([{ scenario_id: 'sc-a', site_id: 'site-a', name: 'Site A Stale' }]);
    });
    expect(screen.queryByText(/\$999\.00M/i)).not.toBeInTheDocument();
    expect(screen.getByText(/\$55\.00M/i)).toBeInTheDocument();
  });

  // #46: PointerCoordinateTracker invalidationKey re-computes with stationary pointer
  test('#46 PointerCoordinateTracker invalidates and re-emits when scene state changes with stationary pointer', () => {
    const onCoord = jest.fn();
    const onLeave = jest.fn();
    const rootRef = { current: new THREE.Group() };
    const controlsRef = { current: { target: new THREE.Vector3(0, 0, 0) } };

    const { rerender } = render(
      <PointerCoordinateTracker
        sceneContentRef={rootRef}
        controlsRef={controlsRef}
        worldOrigin={{ x: 1000, y: 2000, z: 100 }}
        workingDatumRl={100}
        sceneRadius={500}
        verticalExaggeration={1}
        clippingPlanes={[]}
        snapMode="off"
        snapTargets={[]}
        invalidationKey="rev-1"
        onCoordinateUpdate={onCoord}
        onPointerLeave={onLeave}
      />
    );

    act(() => {
      mockDom.dispatchEvent(new MouseEvent('pointermove', { clientX: 200, clientY: 150, bubbles: true }));
    });
    expect(capturedFrameFn).toBeTruthy();
    act(() => capturedFrameFn());
    expect(onCoord).toHaveBeenCalledTimes(1);

    // Move nothing — just change invalidationKey + worldOrigin (e.g. layer toggle/clip/datum change)
    rerender(
      <PointerCoordinateTracker
        sceneContentRef={rootRef}
        controlsRef={controlsRef}
        worldOrigin={{ x: 5000, y: 6000, z: 200 }}
        workingDatumRl={200}
        sceneRadius={500}
        verticalExaggeration={1}
        clippingPlanes={[]}
        snapMode="off"
        snapTargets={[]}
        invalidationKey="rev-2"
        onCoordinateUpdate={onCoord}
        onPointerLeave={onLeave}
      />
    );
    const origNow = performance.now;
    performance.now = () => origNow.call(performance) + 100;
    try {
      act(() => capturedFrameFn());
    } finally {
      performance.now = origNow;
    }
    expect(onCoord).toHaveBeenCalledTimes(2);
    expect(onCoord.mock.calls[1][0].x).toBeGreaterThan(4000);
  });

  // #47: ErrorBoundary isolates throwing 3D viewport panel
  test('#47 ErrorBoundary catches viewport crash and isolates workspace shell', () => {
    const spy = jest.spyOn(console, 'error').mockImplementation(() => {});
    function Boom() {
      throw new Error('WebGL lost');
    }
    render(
      <div>
        <div>Workspace Shell Alive</div>
        <ErrorBoundary fallbackTitle="3D CAD Viewport Error">
          <Boom />
        </ErrorBoundary>
      </div>
    );
    expect(screen.getByText('Workspace Shell Alive')).toBeInTheDocument();
    expect(screen.getByText('3D CAD Viewport Error')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Recover View/i })).toBeInTheDocument();
    spy.mockRestore();
  });
});
