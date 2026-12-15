import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import GeologyToolsPanel from '../components/workspace/panels/GeologyToolsPanel';
import VulcanMineDesignPanel from '../components/workspace/panels/VulcanMineDesignPanel';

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
  },
  pitDesignAPI: {
    projectPit: (...args) => mockProjectPit(...args),
    generateMiningModel: (...args) => mockGenMiningModel(...args),
    cutFillVolume: (...args) => mockCutFill(...args),
    designDump: jest.fn(),
  },
}));

describe('Minex & Vulcan Engineering Workbenches', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  test('GeologyToolsPanel runs Minex Multi-Seam Stratigraphy, Contours, and Fence Correlation', async () => {
    render(<GeologyToolsPanel />);

    fireEvent.click(await screen.findByRole('button', { name: /Minex Stratigraphy/i }));
    fireEvent.click(screen.getByRole('button', { name: /Build Multi-Seam Minex Model/i }));
    await waitFor(() => expect(mockBuildStratigraphy).toHaveBeenCalledTimes(1));
    expect(await screen.findByText('ANDERSON')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Generate 3D Contours/i }));
    await waitFor(() => expect(mockContours).toHaveBeenCalledTimes(1));

    fireEvent.click(screen.getByRole('button', { name: /Fence Correlation/i }));
    await waitFor(() => expect(mockFence).toHaveBeenCalledTimes(1));
    expect(await screen.findByRole('img', { name: /Stratigraphic Fence Correlation Diagram/i })).toBeInTheDocument();
  });

  test('VulcanMineDesignPanel projects Pit+Ramp, generates Mining Model, and computes Cut/Fill', async () => {
    render(<VulcanMineDesignPanel />);

    expect(await screen.findByText(/Vulcan 3D Mine Design/i)).toBeInTheDocument();
    await screen.findByText(/Decker_Boundary/i);
    fireEvent.click(screen.getByRole('button', { name: /Project 3D Pit Shell & Ramp/i }));
    await waitFor(() => expect(mockProjectPit).toHaveBeenCalledTimes(1));
    expect(await screen.findByText(/49.2°/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Geo → Mining Model/i }));
    fireEvent.click(screen.getByRole('button', { name: /Generate Mining Model Blocks/i }));
    await waitFor(() => expect(mockGenMiningModel).toHaveBeenCalledTimes(1));
    expect(await screen.findByText(/2.1 BCM\/t/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Dump & Cut\/Fill/i }));
    fireEvent.click(screen.getByRole('button', { name: /Compute Cut \/ Fill Volume/i }));
    await waitFor(() => expect(mockCutFill).toHaveBeenCalledTimes(1));
    expect(await screen.findByText(/3.?650.?000\s*BCM/i)).toBeInTheDocument();
  });
});
