import React from 'react';
import * as THREE from 'three';
import { act, render, screen } from '@testing-library/react';
import { resolvePointerWorldPoint } from '../cad/pointerTracker';
import { ViewportCursorCoordsHud } from '../components/workspace/cad/ViewportHudOverlay';
import CadStatusBar from '../components/workspace/CadStatusBar';
import { useWorkspaceStore } from '../store/workspaceStore';

jest.mock('../context/SiteContext', () => ({
  useSite: () => ({
    currentSite: {
      site_id: 'site-1',
      name: 'Test Mine',
      crs_epsg: 2052,
      crs_name: 'Hartebeesthoek94 / Lo27',
    },
  }),
}));

describe('3D Pointer Coordinate Tracking (v2.6.0)', () => {
  const origin = { x: 355000, y: 4989000, z: 1100 };

  beforeEach(() => {
    useWorkspaceStore.setState({
      cursorCoords: { x: 0, y: 0, z: 0 },
      cursorMeta: { inViewport: false, source: 'idle', snapped: false, snapKind: null, hasValue: false },
      snapMode: 'vertex',
      displayMode: 'shaded-edges',
      cadTool: 'orbit',
      activePeriodIndex: 0,
    });
  });

  test('resolvePointerWorldPoint unscales verticalExaggeration and applies worldOrigin on direct geometry hit', () => {
    const res = resolvePointerWorldPoint({
      ray: new THREE.Ray(new THREE.Vector3(0, 100, 0), new THREE.Vector3(0, -1, 0)),
      hitPoint: { x: 120, y: 45, z: -80 },
      hitSource: 'surface',
      workingPlaneY: 0,
      verticalExaggeration: 3,
      worldOrigin: origin,
      snapMode: 'off',
    });

    expect(res).not.toBeNull();
    expect(res.source).toBe('surface');
    expect(res.snapped).toBe(false);
    expect(res.x).toBeCloseTo(355120, 4);
    expect(res.y).toBeCloseTo(4988920, 4);
    expect(res.z).toBeCloseTo(1115, 4); // 45 / 3 + 1100
  });

  test('resolvePointerWorldPoint intersects infinite datum plane from both above and below', () => {
    const rayDown = new THREE.Ray(
      new THREE.Vector3(0, 200, 0),
      new THREE.Vector3(1, -1, 0).normalize()
    );
    const resAbove = resolvePointerWorldPoint({
      ray: rayDown,
      workingPlaneY: 30,
      verticalExaggeration: 3,
      worldOrigin: origin,
    });
    expect(resAbove.source).toBe('plane');
    expect(resAbove.x).toBeCloseTo(355170, 3);
    expect(resAbove.y).toBeCloseTo(4989000, 3);
    expect(resAbove.z).toBeCloseTo(1110, 3); // 30 / 3 + 1100

    const rayUp = new THREE.Ray(
      new THREE.Vector3(0, -100, 0),
      new THREE.Vector3(0, 1, 0.5).normalize()
    );
    const resBelow = resolvePointerWorldPoint({
      ray: rayUp,
      workingPlaneY: 30,
      verticalExaggeration: 3,
      worldOrigin: origin,
    });
    expect(resBelow.source).toBe('plane');
    expect(resBelow.x).toBeCloseTo(355000, 3);
    expect(resBelow.y).toBeCloseTo(4989065, 3);
    expect(resBelow.z).toBeCloseTo(1110, 3);
  });

  test('resolvePointerWorldPoint falls back to camera-facing plane when aiming above horizon', () => {
    const raySky = new THREE.Ray(
      new THREE.Vector3(0, 100, 500),
      new THREE.Vector3(0, 0.4, -1).normalize()
    );
    const res = resolvePointerWorldPoint({
      ray: raySky,
      workingPlaneY: 0,
      fallbackTarget: { x: 0, y: 100, z: 0 },
      cameraDirection: { x: 0, y: 0, z: -1 },
      verticalExaggeration: 2,
      worldOrigin: origin,
    });
    expect(res).not.toBeNull();
    expect(res.source).toBe('space');
    expect(Number.isFinite(res.x)).toBe(true);
    expect(Number.isFinite(res.y)).toBe(true);
    expect(Number.isFinite(res.z)).toBe(true);
    expect(res.z).toBeCloseTo(1100 + 300 / 2, 2);
  });

  test('resolvePointerWorldPoint applies vertex and grid snap metadata', () => {
    const snapTargets = {
      vertices: [{ x: 355122, y: 4988918, z: 1125 }],
      segments: [],
    };
    const vertexRes = resolvePointerWorldPoint({
      ray: new THREE.Ray(new THREE.Vector3(0, 100, 0), new THREE.Vector3(0, -1, 0)),
      hitPoint: { x: 120, y: 45, z: -80 },
      hitSource: 'surface',
      verticalExaggeration: 3,
      worldOrigin: origin,
      snapMode: 'vertex',
      snapTargets,
      snapToleranceM: 10,
    });
    expect(vertexRes.snapped).toBe(true);
    expect(vertexRes.snapKind).toBe('vertex');
    expect(vertexRes.x).toBe(355122);
    expect(vertexRes.y).toBe(4988918);
    expect(vertexRes.z).toBe(1125);

    const gridRes = resolvePointerWorldPoint({
      ray: new THREE.Ray(new THREE.Vector3(0, 100, 0), new THREE.Vector3(0, -1, 0)),
      hitPoint: { x: 122.4, y: 45.9, z: -82.6 },
      hitSource: 'surface',
      verticalExaggeration: 3,
      worldOrigin: origin,
      snapMode: 'grid',
      snapTargets,
    });
    expect(gridRes.snapped).toBe(true);
    expect(gridRes.snapKind).toBe('grid');
    expect(gridRes.x).toBe(355120);
    expect(gridRes.y).toBe(4988915);
    expect(gridRes.z).toBe(1115.5);
  });

  test('ViewportCursorCoordsHud shows placeholder when idle, live coords/badges in viewport, and retains last on leave', () => {
    const { rerender } = render(<ViewportCursorCoordsHud />);
    const hud = screen.getByTestId('viewport-cursor-coords');
    expect(hud).toHaveTextContent('3D POINTER');
    expect(hud).toHaveTextContent('—');

    act(() => {
      useWorkspaceStore.setState({
        cursorCoords: { x: 355120.45, y: 4989340.12, z: 1142.8 },
        cursorMeta: { inViewport: true, source: 'surface', snapped: false, snapKind: null, hasValue: true },
      });
    });
    rerender(<ViewportCursorCoordsHud />);
    expect(hud).toHaveTextContent('SURFACE');
    expect(hud).toHaveTextContent('355120.45');
    expect(hud).toHaveTextContent('4989340.12');
    expect(hud).toHaveTextContent('1142.80');

    act(() => {
      useWorkspaceStore.setState({
        cursorMeta: { inViewport: true, source: 'surface', snapped: true, snapKind: 'vertex', hasValue: true },
      });
    });
    rerender(<ViewportCursorCoordsHud />);
    expect(hud).toHaveTextContent('SNAP · VERTEX');

    act(() => {
      useWorkspaceStore.setState({
        cursorMeta: { inViewport: false, source: 'surface', snapped: false, snapKind: null, hasValue: true },
      });
    });
    rerender(<ViewportCursorCoordsHud />);
    expect(hud).toHaveTextContent('LAST');
    expect(hud).toHaveTextContent('355120.45');
  });

  test('CadStatusBar displays synchronized coordinates and active source badge when hovering 3D space', () => {
    useWorkspaceStore.setState({
      cursorCoords: { x: 355120.45, y: 4989340.12, z: 1142.8 },
      cursorMeta: { inViewport: true, source: 'block', snapped: false, snapKind: null, hasValue: true },
    });
    render(<CadStatusBar />);
    expect(screen.getByTestId('cad-coords')).toHaveTextContent('355120.45');
    expect(screen.getByTestId('cad-coord-source')).toHaveTextContent('BLOCK');
  });
});
