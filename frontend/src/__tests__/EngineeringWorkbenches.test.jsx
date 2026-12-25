import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import GeologyToolsPanel from '../components/workspace/panels/GeologyToolsPanel';
import MineDesignPanel from '../components/workspace/panels/MineDesignPanel';
import CommandPaletteModal from '../components/workspace/CommandPaletteModal';
import { useWorkspaceStore } from '../store/workspaceStore';

const mockShowToast = jest.fn();
const mockBuildStratigraphy = jest.fn().mockResolvedValue({
  seams_modeled: 2,
  totals: { rom_tonnes: 4200000, total_waste_bcm: 11800000, overall_strip_ratio_bcm_t: 2.81 },
  seams: [
    {
      seam_name: 'ANDERSON',
      intercept_holes: 120,
      avg_thickness_m: 7.1,
      avg_cover_m: 38.4,
      insitu_tonnes: 2900000,
      rom_tonnes: 2850000,
      incremental_sr_bcm_t: 2.4,
      rom_ash_pct: 6.9,
      rom_cv_mj_kg: 22.1,
      measured_tonnes: 2200000,
      indicated_tonnes: 650000,
    },
  ],
});
const mockContours = jest.fn().mockResolvedValue({
  attribute: 'elevation',
  unit: 'mRL',
  min_val: 1045,
  max_val: 1210,
  contour_count: 14,
  contours: [{ level: 1060, is_major: true, points: [[355000, 4989000, 1060]] }],
});
const mockFence = jest.fn().mockResolvedValue({
  total_length_m: 1200,
  z_min: 1010,
  z_max: 1120,
  terrain_profile: [{ chainage_m: 0, elevation_m: 1090 }],
  holes: [
    {
      collar_id: 'c1',
      hole_id: 'PRB-01',
      chainage_m: 100,
      elevation: 1090,
      total_depth: 70,
      intervals: [{ top_rl: 1050, bot_rl: 1042, seam: 'ANDERSON', lithology: 'Coal' }],
    },
    {
      collar_id: 'c2',
      hole_id: 'PRB-02',
      chainage_m: 900,
      elevation: 1105,
      total_depth: 70,
      intervals: [{ top_rl: 1055, bot_rl: 1048, seam: 'ANDERSON', lithology: 'Coal' }],
    },
  ],
  seam_correlations: [
    { seam_name: 'ANDERSON', segments: [{ ch0: 100, ch1: 900, roof0: 1050, floor0: 1042, roof1: 1055, floor1: 1048, pinched_gap: false }] },
  ],
});
const mockProjectPit = jest.fn().mockResolvedValue({
  surface_id: 'pit-surf-1',
  benches_projected: 5,
  overall_slope_angle_deg: 49.2,
  pit_depth_m: 75,
  top_area_ha: 62.4,
  base_area_ha: 41.2,
  excavation_volume_bcm: 3850000,
  ramp_length_m: 760,
  ramp_gradient_pct: 10,
  triangle_count: 320,
  strings_created: 11,
});
const mockGenMiningModel = jest.fn().mockResolvedValue({
  blocks_created: 32,
  coal_blocks: 16,
  waste_blocks: 16,
  total_waste_bcm: 4100000,
  total_coal_tonnes: 1950000,
  avg_strip_ratio: 2.1,
  avg_ash_pct: 7.4,
  avg_cv_mj_kg: 21.8,
  precedence_rules_created: 48,
});
const mockCutFill = jest.fn().mockResolvedValue({
  cut_volume_bcm: 3650000,
  fill_volume_bcm: 12000,
  net_volume_bcm: 3638000,
  max_cut_depth_m: 68.5,
});
const mockQualityAnalytics = jest.fn().mockResolvedValue({
  site_id: 'usgs-site-1',
  seam_filter: null,
  regression: { slope: -0.42, intercept: 27.6, r_squared: 0.91, sample_count: 14 },
  seam_stats: [
    { seam_name: 'ANDERSON', sample_count: 10, mean_thickness_m: 7.2, mean_ash_pct: 7.1, mean_cv_mj_kg: 22.3, mean_sulphur_pct: 0.42, mean_rd: 1.32 },
  ],
  scatter: [
    { hole_id: 'PRB-01', seam_name: 'ANDERSON', easting: 355100, northing: 4989100, ash_pct: 7.1, cv_mj_kg: 22.3 },
    { hole_id: 'PRB-02', seam_name: 'ANDERSON', easting: 355900, northing: 4989100, ash_pct: 9.5, cv_mj_kg: 21.1 },
  ],
  ew_swath: [{ bin_center: 355500, mean_ash: 8.3, mean_cv: 21.7, count: 2 }],
  ns_swath: [{ bin_center: 4989100, mean_ash: 8.3, mean_cv: 21.7, count: 2 }],
});
const mockRunPitOptimizer = jest.fn().mockResolvedValue({
  optimal_shell_id: 'RF_100',
  optimal_rf: 1.0,
  grid_dimensions: { total_blocks: 3600 },
  shells: [
    {
      shell_id: 'RF_080',
      rf: 0.8,
      footprint_ha: 44.2,
      coal_tonnes: 4200000,
      waste_bcm: 12800000,
      strip_ratio: 3.05,
      best_case_npv: 1450000000,
      specified_case_npv: 1310000000,
      worst_case_npv: 1120000000,
      crest_vertices: [[355100, 4989100, 1090], [355700, 4989100, 1090], [355700, 4989600, 1090]],
    },
    {
      shell_id: 'RF_100',
      rf: 1.0,
      footprint_ha: 58.6,
      base_rl: 1017,
      bench_height_m: 15,
      num_benches: 5,
      coal_tonnes: 5800000,
      waste_bcm: 19400000,
      strip_ratio: 3.34,
      best_case_npv: 1620000000,
      specified_case_npv: 1480000000,
      worst_case_npv: 1250000000,
      crest_vertices: [[355050, 4989050, 1092], [355800, 4989050, 1092], [355800, 4989650, 1092]],
    },
  ],
});
const mockMaterializeShell = jest.fn().mockResolvedValue({
  surface_id: 'opt-pit-surf',
  strings_created: 5,
});

jest.mock('../context/SiteContext', () => ({
  useSite: () => ({ currentSiteId: 'usgs-site-1', currentSite: { site_id: 'usgs-site-1', name: 'Decker PRB' } }),
}));

jest.mock('../context/ToastContext', () => ({
  useToast: () => ({ showToast: mockShowToast }),
}));

jest.mock('../services/api', () => ({
  boreholeAPI: {
    list: jest.fn().mockResolvedValue([
      { collar_id: 'c1', hole_id: 'PRB-01', easting: 355100, northing: 4989100, elevation: 1090, total_depth: 70 },
      { collar_id: 'c2', hole_id: 'PRB-02', easting: 355900, northing: 4989100, elevation: 1105, total_depth: 70 },
    ]),
    listPaged: jest.fn().mockResolvedValue({ total: 2, items: [] }),
    getDetails: jest.fn().mockResolvedValue({ hole_id: 'PRB-01', elevation: 1090, total_depth: 70, intervals: [] }),
    fenceCorrelation: (...args) => mockFence(...args),
  },
  blockModelAPI: {
    listBySite: jest.fn().mockResolvedValue([{ model_id: 'bm-1', name: 'Resource', block_count: 720 }]),
    estimate: jest.fn(),
    createActivityAreas: jest.fn(),
  },
  surfaceAPI: {
    listBySite: jest.fn().mockResolvedValue([
      { surface_id: 'topo-1', name: 'Natural Topo', surface_type: 'terrain', triangle_count: 1000 },
      { surface_id: 'pit-1', name: 'Pit Shell', surface_type: 'pit_design', triangle_count: 320 },
    ]),
  },
  cadStringAPI: {
    listBySite: jest.fn().mockResolvedValue([
      {
        string_id: 'str-1',
        name: 'Decker_Boundary',
        vertices: [
          [355100, 4989100, 1020],
          [355800, 4989100, 1020],
          [355800, 4989600, 1020],
        ],
      },
    ]),
  },
  geologyStudioAPI: {
    listSeams: jest.fn().mockResolvedValue([{ seam_name: 'ANDERSON', hole_count: 120, avg_thickness_m: 7.1 }]),
    getStratigraphySummary: jest.fn().mockResolvedValue({ seams_modeled: 0, seams: [] }),
    buildStratigraphy: (...args) => mockBuildStratigraphy(...args),
    generateContours: (...args) => mockContours(...args),
    evaluateGridMath: jest.fn().mockResolvedValue({
      label: 'Economic Cut-Off Corridor',
      unit: 'BCM/t',
      min_val: 1.8,
      max_val: 7.9,
      mean_val: 4.3,
      economic_area_ha: 95.0,
      economic_pct: 74.2,
      economic_coal_tonnes: 12500000,
      economic_waste_bcm: 53750000,
      economic_avg_sr: 4.3,
    }),
    getSeamCorrelation: jest.fn().mockResolvedValue({ hole_count: 2, seams: ['ANDERSON'], rows: [] }),
    getQualityAnalytics: (...args) => mockQualityAnalytics(...args),
  },
  pitDesignAPI: {
    projectPit: (...args) => mockProjectPit(...args),
    generateMiningModel: (...args) => mockGenMiningModel(...args),
    cutFillVolume: (...args) => mockCutFill(...args),
    runPitOptimizer: (...args) => mockRunPitOptimizer(...args),
    materializePitShell: (...args) => mockMaterializeShell(...args),
    designDump: jest.fn(),
    generatePushbacks: jest.fn().mockResolvedValue({
      phases_created: 3,
      ultimate_strip_ratio: 4.1,
      phases: [{ phase_index: 1, name: 'Phase_1', color: '#38bdf8', area_ha: 25, incremental_coal_tonnes: 2200000, incremental_waste_bcm: 7100000, incremental_sr_bcm_t: 3.23, cumulative_coal_tonnes: 2200000, cumulative_sr_bcm_t: 3.23 }],
    }),
    designBlastPattern: jest.fn().mockResolvedValue({
      total_holes: 180,
      total_drill_metres: 2340,
      powder_factor_kg_bcm: 0.62,
      total_explosive_kg: 18500,
      total_blast_cost: 59500,
      unit_cost_per_bcm: 0.92,
      bounds: [355100, 4989100, 355800, 4989600],
      boundary_vertices: [[355100, 4989100], [355800, 4989100], [355800, 4989600]],
      holes: [{ hole_id: 'R01-H001', row: 1, col: 1, x: 355150, y: 4989150, collar_z: 1020, toe_z: 1007, depth_m: 13, charge_kg: 102, fire_time_ms: 42 }],
      kuz_ram: {
        x50_mm: 245,
        x80_mm: 392,
        uniformity_index_n: 1.48,
        pct_oversize_over_800mm: 2.1,
        psd_curve: [
          { size_mm: 50, pct_passing: 12 },
          { size_mm: 250, pct_passing: 52 },
          { size_mm: 800, pct_passing: 97.9 },
        ],
      },
      timing_and_vibration: {
        max_fire_time_ms: 196,
        mic_kg_8ms: 204,
        ppv_mm_s: 11.4,
        ppv_compliant: true,
      },
    }),
  },
}));

describe('Geology & 3D Mine Design Workbenches', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  test('GeologyToolsPanel runs Multi-Seam Stratigraphy, Contours, and Fence Correlation', async () => {
    render(<GeologyToolsPanel />);

    fireEvent.click(await screen.findByRole('button', { name: /Stratigraphic Modeling/i }));
    fireEvent.click(screen.getByRole('button', { name: /Build Multi-Seam Stratigraphy/i }));
    await waitFor(() => expect(mockBuildStratigraphy).toHaveBeenCalledTimes(1));
    expect(await screen.findByText('ANDERSON')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Generate 3D Contours/i }));
    await waitFor(() => expect(mockContours).toHaveBeenCalledTimes(1));

    fireEvent.click(screen.getByRole('button', { name: /Fence Correlation/i }));
    await waitFor(() => expect(mockFence).toHaveBeenCalledTimes(1));
    expect(await screen.findByRole('img', { name: /Stratigraphic Fence Correlation Diagram/i })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Grid Math & Cut-Off/i }));
    fireEvent.click(screen.getByRole('button', { name: /Evaluate Grid Math/i }));
    expect(await screen.findByText(/12\.50 Mt/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Quality Analytics/i }));
    await waitFor(() => expect(mockQualityAnalytics).toHaveBeenCalledTimes(1));
    expect(await screen.findByRole('img', { name: /Ash vs CV Regression Chart/i })).toBeInTheDocument();
    expect(screen.getByRole('img', { name: /Directional Swath Quality Chart/i })).toBeInTheDocument();
  });

  test('MineDesignPanel projects Pit+Ramp, solves Pit Optimizer RF shells, Blast Kuz-Ram, Mining Model & Cut/Fill', async () => {
    render(<MineDesignPanel />);

    expect(await screen.findByText(/3D Mine Design/i)).toBeInTheDocument();
    await screen.findByText(/Decker_Boundary/i);
    fireEvent.click(screen.getByRole('button', { name: /Project 3D Pit Shell & Ramp/i }));
    await waitFor(() => expect(mockProjectPit).toHaveBeenCalledTimes(1));
    expect(await screen.findByText(/49.2°/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Pit Optimizer \(RF\)/i }));
    fireEvent.click(screen.getByRole('button', { name: /Run Max-Flow Pit Optimizer/i }));
    await waitFor(() => expect(mockRunPitOptimizer).toHaveBeenCalledTimes(1));
    expect(mockRunPitOptimizer).toHaveBeenCalledWith(
      expect.objectContaining({ bench_height_m: expect.any(Number) })
    );
    expect(await screen.findByRole('img', { name: /Pit-by-Pit Revenue Factor Optimization Chart/i })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Materialize RF 100 in 3D/i }));
    await waitFor(() => expect(mockMaterializeShell).toHaveBeenCalledTimes(1));
    expect(mockMaterializeShell).toHaveBeenCalledWith(
      expect.objectContaining({
        rf: 1.0,
        bench_height_m: 15,
        num_benches: 5,
        base_rl: 1017,
      })
    );

    fireEvent.click(screen.getByRole('button', { name: /Pushback Phases/i }));
    fireEvent.click(screen.getByRole('button', { name: /Generate Nested Pushbacks/i }));
    expect(await screen.findByText(/Phase_1/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Drill & Blast/i }));
    fireEvent.click(screen.getByRole('button', { name: /Generate Blast Pattern/i }));
    expect(await screen.findByText(/0\.62 kg\/BCM/i)).toBeInTheDocument();
    expect(await screen.findByRole('img', { name: /Kuz-Ram Fragmentation PSD Curve/i })).toBeInTheDocument();
    expect(screen.getByText(/11\.4 mm\/s/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Geo → Mining Model/i }));
    fireEvent.click(screen.getByRole('button', { name: /Generate Mining Model Blocks/i }));
    await waitFor(() => expect(mockGenMiningModel).toHaveBeenCalledTimes(1));
    expect(await screen.findByText(/2.1 BCM\/t/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Dump & Cut\/Fill/i }));
    fireEvent.click(screen.getByRole('button', { name: /Compute Cut \/ Fill Volume/i }));
    await waitFor(() => expect(mockCutFill).toHaveBeenCalledTimes(1));
    expect(await screen.findByText(/3.?650.?000\s*BCM/i)).toBeInTheDocument();
  });

  test('CommandPaletteModal filters actions and triggers sub-tab navigation', async () => {
    act(() => {
      useWorkspaceStore.setState({ commandPaletteOpen: true });
    });
    render(<CommandPaletteModal onOpenImport={jest.fn()} onOpenSetup={jest.fn()} onResetLayout={jest.fn()} />);

    const searchInput = await screen.findByPlaceholderText(/Search tools/i);
    fireEvent.change(searchInput, { target: { value: 'Pit Optimizer' } });
    fireEvent.click(await screen.findByText(/Ultimate Pit Optimizer/i));

    expect(useWorkspaceStore.getState().commandPaletteOpen).toBe(false);
    expect(useWorkspaceStore.getState().activeSubTabIntent).toEqual(
      expect.objectContaining({ mode: 'design', subTab: 'pit-opt' })
    );
  });
});
