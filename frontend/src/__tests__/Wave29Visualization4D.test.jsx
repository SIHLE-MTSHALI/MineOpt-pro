import React from 'react';
import { render, screen } from '@testing-library/react';
import ViewportHudOverlay from '../components/workspace/cad/ViewportHudOverlay';
import {
  extractSiteSeams,
  normalizeActivityAreaGeometry,
  resolveAreaVisualStyle,
} from '../cad/miningGeometry';

describe('Wave 29 — 4D Excavation Visualization & Site-Aware Legend', () => {
  test('normalizeActivityAreaGeometry unifies Three.js Y-up box and polygon specs', () => {
    const boxArea = {
      name: 'OB_Box_1',
      bench_level: 'B1120',
      elevation_rl: 1120,
      geometry: { position: [500, 1116, 2000], size: [100, 8, 60] },
    };
    const normBox = normalizeActivityAreaGeometry(boxArea, 0);
    expect(normBox.easting).toBe(500);
    expect(normBox.northing).toBe(2000);
    expect(normBox.widthX).toBe(100);
    expect(normBox.height).toBe(8);
    expect(normBox.depthY).toBe(60);
    expect(normBox.isCoal).toBe(false);

    const coalPoly = {
      name: 'Upper Coal Seam',
      bench_level: 'B1080',
      geometry: {
        polygon: [[0, 0], [50, 0], [50, 50], [0, 50]],
        top_rl: 1085,
        bottom_rl: 1075,
      },
    };
    const normPoly = normalizeActivityAreaGeometry(coalPoly, 1);
    expect(normPoly.polygon).toHaveLength(4);
    expect(normPoly.topRl).toBe(1085);
    expect(normPoly.bottomRl).toBe(1075);
    expect(normPoly.height).toBe(10);
    expect(normPoly.isCoal).toBe(true);
  });

  test('resolveAreaVisualStyle differentiates all 5 excavation states and 3 mined-out styles', () => {
    const baseArea = { name: 'Block A', bench_level: 'B1100' };

    const activeCoal = resolveAreaVisualStyle({
      area: baseArea,
      areaState: { state: 'active_coal', is_coal: true, mined_fraction: 1 },
      colorBy: 'progress',
    });
    const activeWaste = resolveAreaVisualStyle({
      area: baseArea,
      areaState: { state: 'active_waste', is_coal: false, mined_fraction: 1 },
      colorBy: 'progress',
    });
    const partial = resolveAreaVisualStyle({
      area: baseArea,
      areaState: { state: 'partial', is_coal: false, mined_fraction: 0.45 },
      colorBy: 'progress',
    });
    const minedVoid = resolveAreaVisualStyle({
      area: baseArea,
      areaState: { state: 'mined', is_coal: false, mined_fraction: 1, last_mined_period_idx: 1 },
      minedOutStyle: 'eop_void',
    });
    const minedGhost = resolveAreaVisualStyle({
      area: baseArea,
      areaState: { state: 'mined', is_coal: false, mined_fraction: 1, last_mined_period_idx: 1 },
      minedOutStyle: 'ghost',
    });
    const minedWave = resolveAreaVisualStyle({
      area: baseArea,
      areaState: { state: 'mined', is_coal: false, mined_fraction: 1, last_mined_period_idx: 3 },
      minedOutStyle: 'sequence_wave',
      maxPeriodIndex: 6,
    });
    const future = resolveAreaVisualStyle({
      area: baseArea,
      areaState: { state: 'future', is_coal: false, mined_fraction: 0 },
      colorBy: 'progress',
    });

    expect(activeCoal.fillColor).not.toBe(activeWaste.fillColor);
    expect(activeCoal.emissiveIntensity).toBeGreaterThan(0.2);
    expect(partial.renderMode).toBe('partial');
    expect(partial.remainingHeightFraction).toBeCloseTo(0.55);
    expect(partial.cutVoidHeightFraction).toBeCloseTo(0.45);
    expect(minedVoid.renderMode).toBe('void_floor');
    expect(minedGhost.wireframeOverride).toBe(true);
    expect(minedWave.fillColor).toMatch(/^rgb\(/);
    expect(future.opacity).toBeLessThan(0.5);

    // Isolate Active Bench dims non-active benches
    const dimmed = resolveAreaVisualStyle({
      area: { name: 'Other', bench_level: 'B1050' },
      areaState: { state: 'future', is_coal: false, mined_fraction: 0 },
      isolateActiveBench: true,
      activeBenchLevels: new Set(['B1100']),
    });
    expect(dimmed.benchDimmed).toBe(true);
    expect(dimmed.opacity).toBeLessThanOrEqual(0.1);
  });

  test('ViewportHudOverlay renders 4D Excavation legend and dynamic site seams without hardcoded Wyoming names', () => {
    const { rerender } = render(
      <ViewportHudOverlay
        colorBy="progress"
        minedOutStyle="eop_void"
        periodLabel="P3/8 · 2026-Q3"
      />
    );
    expect(screen.getByText(/4D Excavation State/i)).toBeInTheDocument();
    expect(screen.getByText(/Active Coal/i)).toBeInTheDocument();
    expect(screen.getByText(/Active Waste/i)).toBeInTheDocument();
    expect(screen.getByText(/Partial Cut/i)).toBeInTheDocument();
    expect(screen.getByText(/P3\/8 · 2026-Q3/i)).toBeInTheDocument();

    // Switch to material theme with custom South African seams
    const seams = extractSiteSeams([
      { seam_name: 'No. 2 Seam' },
      { seam_name: 'No. 4 Lower' },
    ]);
    rerender(<ViewportHudOverlay colorBy="material" siteSeams={seams} />);
    expect(screen.getByText('No. 2 Seam')).toBeInTheDocument();
    expect(screen.getByText('No. 4 Lower')).toBeInTheDocument();
    expect(screen.queryByText(/Anderson/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Dietz/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Canyon/i)).not.toBeInTheDocument();
  });
});
