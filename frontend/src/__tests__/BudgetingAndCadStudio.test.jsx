import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import BudgetingPanel from '../components/workspace/panels/BudgetingPanel';
import CadDraftingPanel from '../components/workspace/panels/CadDraftingPanel';

const mockShowToast = jest.fn();
const mockEvaluate = jest.fn().mockResolvedValue({
  scenario_id: 'sc-1',
  site_name: 'Decker PRB',
  scenario_name: 'Base Case LOM Budget',
  currency: 'USD',
  discount_rate_pct: 10,
  schedule_version_name: 'Draft Operational Schedule',
  kpis: {
    blended_coal_price_per_t: 75.9,
    effective_yield_pct: 86.5,
    lom_revenue: 145000000,
    lom_opex: 82000000,
    lom_capex: 11600000,
    lom_ebitda: 63000000,
    ebitda_margin_pct: 43.4,
    npv: 38400000,
    irr_pct: 28.5,
    payback_period: 'Q3 Y1',
    aisc_per_saleable_t: 49.2,
    breakeven_strip_ratio: 9.4,
  },
  cost_breakdown: { 'Mining (Load & Haul Coal/OB)': 41000000, 'CHPP Processing': 12000000 },
  periods: [
    {
      period_id: 'p1',
      period_name: '2026-Q1',
      rom_coal_tonnes: 250000,
      saleable_tonnes: 216250,
      waste_bcm: 950000,
      strip_ratio_bcm_t: 3.8,
      revenue: 16413375,
      opex: 9200000,
      capex: 4500000,
      ebitda: 7213375,
      free_cashflow: 1850000,
      cumulative_cashflow: 1850000,
      unit_cost_per_saleable_t: 42.54,
      actual_tonnes: 2210000,
      planned_total_tonnes: 2435000,
      tonnage_variance_pct: -9.2,
    },
  ],
  tornado_sensitivity: [
    { driver: 'Coal Price', base_npv: 38400000, npv_minus_15_pct: 21000000, npv_plus_15_pct: 55800000, spread: 34800000 },
  ],
});

const mockFillet = jest.fn().mockResolvedValue({ string_id: 'str-1', vertex_count: 10 });
const mockAuditRamp = jest.fn().mockResolvedValue({ compliant: true, max_abs_grade_pct: 8.5, grade_violations: 0, radius_violations: 0, elevation_change_m: 15 });

jest.mock('../context/SiteContext', () => ({
  useSite: () => ({ currentSiteId: 'site-1', currentSite: { site_id: 'site-1', name: 'Decker PRB' } }),
}));
jest.mock('../context/ToastContext', () => ({
  useToast: () => ({ showToast: mockShowToast }),
}));
jest.mock('../services/api', () => ({
  budgetAPI: {
    listScenarios: jest.fn().mockResolvedValue([
      {
        scenario_id: 'sc-1',
        name: 'Base Case LOM Budget',
        export_price_per_t: 92,
        domestic_price_per_t: 46,
        export_split_pct: 65,
        royalty_pct: 5,
        waste_mining_cost_per_bcm: 3.45,
        coal_mining_cost_per_t: 4.8,
        drill_blast_cost_per_bcm: 0.72,
        haulage_cost_per_t_km: 0.28,
        avg_haul_distance_km: 3.2,
        chpp_processing_cost_per_t: 3.1,
        chpp_yield_pct: 86.5,
        rehab_closure_cost_per_bcm: 0.35,
        fixed_overhead_per_period: 420000,
        labor_cost_per_shift_hour: 85,
        discount_rate_pct: 10,
        corporate_tax_pct: 28,
        capex_items: [{ item: 'Box-Cut Pre-Strip', period_index: 0, amount: 4500000 }],
      },
    ]),
    evaluate: (...args) => mockEvaluate(...args),
    updateScenario: jest.fn().mockImplementation((id, data) => Promise.resolve({ ...data, scenario_id: id })),
    createScenario: jest.fn().mockResolvedValue({ scenario_id: 'sc-2', name: 'Alt Scenario' }),
    exportReport: jest.fn().mockResolvedValue('Period,Revenue'),
  },
  cadStringAPI: {
    listBySite: jest.fn().mockResolvedValue([
      {
        string_id: 'str-1',
        name: 'Decker_Pit_Toe',
        layer: 'PIT_DESIGN',
        string_type: 'pit_boundary',
        is_closed: true,
        vertices: [
          [355100, 4989100, 995],
          [355500, 4989100, 995],
          [355500, 4989500, 995],
        ],
      },
    ]),
    getMetrics: jest.fn().mockResolvedValue({
      length_3d_m: 1365,
      area_ha: 8.0,
      min_grade_pct: 0,
      max_grade_pct: 0,
      grade_compliant: true,
    }),
    fillet: (...args) => mockFillet(...args),
    offset: jest.fn().mockResolvedValue({}),
    smooth: jest.fn().mockResolvedValue({}),
    densify: jest.fn().mockResolvedValue({}),
    simplify: jest.fn().mockResolvedValue({}),
    drape: jest.fn().mockResolvedValue({}),
    reverse: jest.fn().mockResolvedValue({}),
    close: jest.fn().mockResolvedValue({}),
    open: jest.fn().mockResolvedValue({}),
    setVertices: jest.fn().mockResolvedValue({}),
    exportSiteUrl: () => '/strings/site/site-1/export?format=dxf',
  },
  surfaceAPI: {
    listBySite: jest.fn().mockResolvedValue([{ surface_id: 'surf-1', name: 'Natural Topo DTM', surface_type: 'terrain' }]),
  },
  pitDesignAPI: {
    auditRamp: (...args) => mockAuditRamp(...args),
  },
}));

describe('Mine Budgeting & CAD Drafting Studios', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  test('BudgetingPanel renders LOM cashflow KPIs, Tornado sensitivity & cost deck', async () => {
    render(<BudgetingPanel />);
    await waitFor(() => expect(mockEvaluate).toHaveBeenCalledTimes(1));
    expect(await screen.findByText(/\$38\.40M/i)).toBeInTheDocument();
    expect(screen.getByRole('img', { name: /Period Cashflow Chart/i })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Sensitivity & Scenarios/i }));
    expect(await screen.findByText(/Coal Price/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Budget vs Actual/i }));
    expect(await screen.findByText(/2026-Q1/i)).toBeInTheDocument();
  });

  test('CadDraftingPanel displays strings, metrics, fillet & ramp audit', async () => {
    render(<CadDraftingPanel />);
    expect(await screen.findByText(/Decker_Pit_Toe/i)).toBeInTheDocument();
    expect(await screen.findByText(/8 ha/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Fillet \(m\)/i }));
    await waitFor(() => expect(mockFillet).toHaveBeenCalledTimes(1));

    const auditBtn = await screen.findByRole('button', { name: /Audit Ramp/i });
    await waitFor(() => expect(auditBtn).toBeEnabled());
    fireEvent.click(auditBtn);
    await waitFor(() => expect(mockAuditRamp).toHaveBeenCalledTimes(1));
  });
});
