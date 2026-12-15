import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { computeWorldOrigin, sceneToWorld, worldToScene } from '../cad/worldOrigin';
import { computeSegmentMetrics, findBestSnap } from '../cad/snapEngine';
import ProjectSetupModal from '../components/workspace/modals/ProjectSetupModal';
import ImportExportModal from '../components/workspace/modals/ImportExportModal';
import SectionViewerPanel from '../components/workspace/panels/SectionViewerPanel';

const mockCreateSite = jest.fn().mockResolvedValue({ site_id: 's-new', name: 'Ermelo North' });
const mockShowToast = jest.fn();

jest.mock('../context/SiteContext', () => ({
  useSite: () => ({
    currentSiteId: 'site-1',
    currentSite: { site_id: 'site-1', name: 'Test Pit', crs_epsg: 32735 },
    selectSite: jest.fn(),
    reloadSites: jest.fn().mockResolvedValue(undefined),
  }),
}));

jest.mock('../context/ToastContext', () => ({
  useToast: () => ({ showToast: mockShowToast }),
}));

jest.mock('../services/api', () => ({
  crsAPI: { getSystems: jest.fn().mockResolvedValue([{ epsg: 32735, name: 'WGS 84 / UTM zone 35S' }]) },
  configAPI: {
    createSite: (...args) => mockCreateSite(...args),
    getMaterialTypes: jest.fn().mockResolvedValue([]),
    getQualityFields: jest.fn().mockResolvedValue([]),
  },
  calendarAPI: { getCalendars: jest.fn().mockResolvedValue([]), generateCalendar: jest.fn() },
  resourcesAPI: { listBySite: jest.fn().mockResolvedValue([]), create: jest.fn() },
  boreholeAPI: { importFiles: jest.fn() },
  cadStringAPI: { importFile: jest.fn(), exportSiteUrl: () => '/api/strings/site/s1/export' },
  surfaceAPI: { listBySite: jest.fn().mockResolvedValue([]), importFile: jest.fn(), exportUrl: () => '/x' },
  rasterAPI: {
    listBySite: jest.fn().mockResolvedValue([]),
    getCapabilities: jest.fn().mockResolvedValue({ ecw_readable: false, supported_extensions: ['.tif', '.ecw'] }),
    upload: jest.fn(),
    remove: jest.fn(),
  },
  blockModelAPI: { listBySite: jest.fn().mockResolvedValue([]) },
  pitDesignAPI: {
    sectionSlice: jest.fn().mockResolvedValue({
      length_m: 120,
      z_min: 0,
      z_max: 40,
      surfaces: [{ surface_id: 's1', name: 'Topo', surface_type: 'terrain', points: [{ chainage: 0, z: 30 }, { chainage: 120, z: 28 }] }],
      boreholes: [{ collar_id: 'c1', hole_id: 'BH-01', chainage: 60, collar_z: 30, bottom_z: 0, intervals: [{ z_top: 20, z_bottom: 14, seam_name: 'S4' }] }],
      mining_blocks: [],
    }),
  },
}));

describe('Wave 1 Production Workflows (Floating Origin, Snapping, Setup, Import, 2D Section)', () => {
  test('Floating Origin keeps Float64 precision across large UTM coordinates', () => {
    const origin = computeWorldOrigin({
      boreholePack: { count: 1, origin: [714523.45, 7125841.12, 1520.5] },
    });
    const local = worldToScene([714573.45, 7125891.12, 1530.5], origin);
    expect(local[0]).toBeCloseTo(50.0, 5);
    expect(local[1]).toBeCloseTo(10.0, 5);
    expect(local[2]).toBeCloseTo(50.0, 5);

    const world = sceneToWorld(local, origin);
    expect(world.x).toBeCloseTo(714573.45, 5);
    expect(world.y).toBeCloseTo(7125891.12, 5);
    expect(world.z).toBeCloseTo(1530.5, 5);
  });

  test('CAD snapEngine snaps to vertex and computes 3D azimuth & grade', () => {
    const snap = findBestSnap(
      { x: 102.0, y: 201.5, z: 14.0 },
      'vertex',
      { vertices: [{ x: 100.0, y: 200.0, z: 15.0 }], segments: [] },
      5.0
    );
    expect(snap.snapped).toBe(true);
    expect(snap.point.z).toBe(15.0);

    const m = computeSegmentMetrics({ x: 0, y: 0, z: 0 }, { x: 100, y: 0, z: 10 });
    expect(m.azimuthDeg).toBeCloseTo(90, 1);
    expect(m.gradePct).toBeCloseTo(10, 1);
  });

  test('ProjectSetupModal creates blank mine project from scratch', async () => {
    render(<ProjectSetupModal isOpen onClose={jest.fn()} />);
    fireEvent.change(screen.getByPlaceholderText(/Ermelo North/i), {
      target: { value: 'Ermelo North' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Create Mine Site/i }));
    await waitFor(() => expect(mockCreateSite).toHaveBeenCalledTimes(1));
  });

  test('ImportExportModal shows 4-table borehole & Aerial/ECW capability status', async () => {
    render(<ImportExportModal isOpen onClose={jest.fn()} initialTab="imagery" />);
    expect(await screen.findByText(/ECW Read Status:/i)).toBeInTheDocument();
  });

  test('SectionViewerPanel renders 2D geological cross-section SVG', async () => {
    render(<SectionViewerPanel />);
    expect(await screen.findByText('BH-01')).toBeInTheDocument();
    expect(screen.getByLabelText('2D Cross Section Slice')).toBeInTheDocument();
  });
});
