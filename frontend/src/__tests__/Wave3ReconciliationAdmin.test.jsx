import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import ReconciliationPanel from '../components/workspace/panels/ReconciliationPanel';
import AdminPanel from '../components/workspace/panels/AdminPanel';
import { useWorkspaceStore } from '../store/workspaceStore';

const mockShowToast = jest.fn();
const mockSurveyDeplete = jest.fn().mockResolvedValue({
  blocks_depleted: 2,
  total_depleted_tonnes: 14500,
});
const mockAdjustStockpile = jest.fn().mockResolvedValue({
  node_name: 'ROM Stockpile 1',
  delta_tonnes: 500,
});
const mockCreateUser = jest.fn().mockResolvedValue({
  user_id: 'u-2',
  username: 'shift_boss',
  roles: ['planner'],
});
const mockGetExecutivePack = jest.fn().mockResolvedValue({
  site: { name: 'Optimum Colliery' },
  schedule: { total_tonnes: 50000, stripping_ratio: 1.8 },
  haulage: { peak_trucks_required: 5 },
  chpp: { total_product_tonnes: 32000 },
});
const mockComplianceReport = jest.fn().mockResolvedValue({
  report_title: 'SAMREC / JORC Report',
  sha256_digest: 'abcdef1234567890abcdef1234567890abcdef1234567890abcdef1234567890',
  totals: {
    gtis_tonnes: 100000000,
    ttis_tonnes: 95000000,
    mtis_tonnes: 90000000,
    proved_rom_tonnes: 60000000,
    probable_rom_tonnes: 22000000,
    total_rom_reserves_tonnes: 82000000,
    saleable_product_tonnes: 70520000,
    chpp_yield_pct: 86.0,
    overall_strip_ratio_bcm_t: 2.1,
  },
  seams: [
    {
      seam_name: 'ANDERSON',
      gtis_tonnes: 100000000,
      ttis_tonnes: 95000000,
      measured_tonnes: 60000000,
      indicated_tonnes: 22000000,
      inferred_tonnes: 8000000,
      proved_rom_tonnes: 60000000,
      probable_rom_tonnes: 22000000,
      saleable_tonnes: 70520000,
      rom_ash_pct: 7.4,
      rom_cv_mj_kg: 22.1,
    },
  ],
  table_1: [
    {
      section_id: 'section_1',
      title: 'Section 1 — Sampling Techniques & Data',
      criteria: [
        {
          criterion: 'Drilling & Survey Control',
          code_ref: 'SAMREC T1.1',
          status: 'Data Populated',
          commentary: '391 holes validated.',
        },
      ],
    },
  ],
});

jest.mock('../context/SiteContext', () => ({
  useSite: () => ({ currentSiteId: 'site-1' }),
}));

jest.mock('../context/ToastContext', () => ({
  useToast: () => ({ showToast: mockShowToast }),
}));

jest.mock('../services/api', () => ({
  reconciliationAPI: {
    getKpis: jest.fn().mockResolvedValue({
      planned_tonnes: 20000,
      mine_actual_tonnes: 18500,
      f1_model_to_mine: 0.925,
      f2_mine_to_plant: 0.96,
      f3_model_to_plant: 0.888,
      spatial_compliance_pct: 94.0,
      quality_comparison: { planned_ash_pct: 18.0, actual_ash_pct: 18.4, planned_cv_mj_kg: 24.0, actual_cv_mj_kg: 23.7 },
      recent_records: [{ record_id: 'rec1', source_type: 'survey', record_date: '2026-08-05', actual_tonnes: 18500, actual_quality_vector: { Ash: 18.4 } }],
    }),
    surveyDeplete: (...args) => mockSurveyDeplete(...args),
    importActualsCsv: jest.fn(),
    adjustStockpile: (...args) => mockAdjustStockpile(...args),
  },
  surfaceAPI: {
    listBySite: jest.fn().mockResolvedValue([{ surface_id: 'surf-1', name: 'Aug Survey', surface_type: 'terrain' }]),
  },
  flowAPI: {
    listNetworks: jest.fn().mockResolvedValue([{ network_id: 'net-1' }]),
    getNetworkFull: jest.fn().mockResolvedValue({
      nodes: [{ node_id: 'sp-1', name: 'ROM Stockpile 1', node_type: 'Stockpile', current_inventory: 10000 }],
    }),
  },
  adminAPI: {
    listUsers: jest.fn().mockResolvedValue([{ user_id: 'u-1', username: 'admin', roles: ['admin'], is_active: true }]),
    createUser: (...args) => mockCreateUser(...args),
    updateUserRole: jest.fn(),
    getAuditLogs: jest.fn().mockResolvedValue([{ audit_id: 'a-1', action: 'USER_CREATED', username: 'admin', resource_type: 'User', timestamp: '2026-08-05T10:00:00' }]),
    getSystemHealth: jest.fn().mockResolvedValue({
      database_dialect: 'sqlite',
      counts: { sites: 1, boreholes: 120, tasks: 45, actual_records: 8 },
      raster_capabilities: { ecw_readable: false },
    }),
  },
  reportingAPI: {
    getExecutivePack: (...args) => mockGetExecutivePack(...args),
    generateComplianceReport: (...args) => mockComplianceReport(...args),
  },
}));

describe('Wave 3 Reconciliation & Enterprise Admin Workbenches', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    act(() => {
      useWorkspaceStore.setState({ activeScheduleVersionId: 'ver-1' });
    });
  });

  test('ReconciliationPanel renders F1/F2/F3 KPIs and runs survey auto-deplete + stockpile adjust', async () => {
    render(<ReconciliationPanel />);
    expect(await screen.findByText(/92\.5%/)).toBeInTheDocument();
    expect(screen.getByText(/88\.8%/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Survey Auto-Deplete/i }));
    await waitFor(() => expect(mockSurveyDeplete).toHaveBeenCalledTimes(1));

    fireEvent.change(screen.getByPlaceholderText(/e\.g\. 18500/i), { target: { value: '14500' } });
    fireEvent.click(screen.getByRole('button', { name: /Commit Audited Survey Adjustment/i }));
    await waitFor(() => expect(mockAdjustStockpile).toHaveBeenCalledTimes(1));
  });

  test('AdminPanel displays system health, creates RBAC user, and previews Executive Pack', async () => {
    render(<AdminPanel />);
    expect(await screen.findByText(/USER_CREATED/)).toBeInTheDocument();

    fireEvent.change(screen.getByPlaceholderText(/Username/i), { target: { value: 'shift_boss' } });
    fireEvent.change(screen.getByPlaceholderText(/Password/i), { target: { value: 'StrongPass!99' } });
    fireEvent.click(screen.getByRole('button', { name: /Add User/i }));
    await waitFor(() => expect(mockCreateUser).toHaveBeenCalledTimes(1));

    fireEvent.click(screen.getByRole('button', { name: /Preview Executive Pack/i }));
    await waitFor(() => expect(mockGetExecutivePack).toHaveBeenCalledWith('site-1', 'ver-1', 'json'));
    expect(await screen.findByText(/Executive Pack — Optimum Colliery/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Open SAMREC \/ JORC Studio/i }));
    await waitFor(() => expect(mockComplianceReport).toHaveBeenCalledTimes(1));
    expect(await screen.findByText(/Coal Resource & Reserve Waterfall by Seam/i)).toBeInTheDocument();
    expect(screen.getByText('ANDERSON')).toBeInTheDocument();
    expect(screen.getByText(/Section 1 — Sampling Techniques & Data/i)).toBeInTheDocument();
  });
});
