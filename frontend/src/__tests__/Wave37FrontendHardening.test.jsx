import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import {
  normalizeActivityAreaGeometry,
  parseStrictBool,
  resolveAreaVisualStyle,
} from '../cad/miningGeometry';
import ScheduleExportModal from '../components/workspace/modals/ScheduleExportModal';
import { useWorkspaceStore } from '../store/workspaceStore';

const mockShowToast = jest.fn();
const mockFetchExportBlob = jest.fn();
const mockDownloadExport = jest.fn();

jest.mock('../context/ToastContext', () => ({
  useToast: () => ({ showToast: mockShowToast }),
}));

jest.mock('../services/api', () => ({
  scheduleExportAPI: {
    fetchExportBlob: (...args) => mockFetchExportBlob(...args),
    downloadExport: (...args) => mockDownloadExport(...args),
  },
}));

describe('Wave 37 Frontend Hardening (v2.48.0 / #219)', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    act(() => {
      useWorkspaceStore.setState({
        activePeriodIndex: 0,
        activePeriodId: null,
        activeScheduleVersionId: 'ver-1',
        activeCalendarId: null,
      });
    });
    if (!global.URL.createObjectURL) {
      global.URL.createObjectURL = jest.fn(() => 'blob:mock-preview');
    }
    if (!global.URL.revokeObjectURL) {
      global.URL.revokeObjectURL = jest.fn();
    }
  });

  test('parseStrictBool & miningGeometry never treat string "false" as coal', () => {
    expect(parseStrictBool(true)).toBe(true);
    expect(parseStrictBool(false)).toBe(false);
    expect(parseStrictBool('true')).toBe(true);
    expect(parseStrictBool('1')).toBe(true);
    expect(parseStrictBool('yes')).toBe(true);
    expect(parseStrictBool('false')).toBe(false);
    expect(parseStrictBool('0')).toBe(false);
    expect(parseStrictBool('no')).toBe(false);
    expect(parseStrictBool('')).toBe(false);
    expect(parseStrictBool(null)).toBe(null);
    expect(parseStrictBool('maybe')).toBe(null);

    const area = {
      area_id: 'a-1',
      name: 'Block_Alpha',
      bench_level: 'B1100',
      slice_states: [{ slice_index: 0, is_coal: 'false', tonnes: 500 }],
    };
    const norm = normalizeActivityAreaGeometry(area, 0);
    expect(norm.isCoal).toBe(false);

    const style = resolveAreaVisualStyle({
      area,
      areaState: { state: 'future', is_coal: 'false', mined_fraction: 0 },
    });
    expect(style.isCoal).toBe(false);
  });

  test('ScheduleExportModal wires aria-labelledby, traps focus, and ignores stale preview responses', async () => {
    let resolveV1;
    let resolveV2;
    mockFetchExportBlob
      .mockImplementationOnce(
        () =>
          new Promise((res) => {
            resolveV1 = res;
          })
      )
      .mockImplementationOnce(
        () =>
          new Promise((res) => {
            resolveV2 = res;
          })
      );

    const triggerBtn = document.createElement('button');
    triggerBtn.textContent = 'Open Export';
    document.body.appendChild(triggerBtn);
    triggerBtn.focus();

    const onClose = jest.fn();
    const { rerender, unmount } = render(
      <ScheduleExportModal
        open
        onClose={onClose}
        versionId="ver-1"
        versionName="Version One"
        periods={[{ period_id: 'p-1', name: 'P1' }]}
      />
    );

    const dialog = screen.getByRole('dialog');
    expect(dialog).toHaveAttribute('aria-labelledby', 'schedule-export-modal-title');
    expect(document.getElementById('schedule-export-modal-title')).toHaveTextContent(
      'Stakeholder Schedule Export Studio'
    );
    // Focus trap keeps focus inside dialog on Tab/Shift+Tab even in JSDOM
    expect(dialog.contains(document.activeElement)).toBe(true);
    fireEvent.keyDown(window, { key: 'Tab', shiftKey: true });
    expect(dialog.contains(document.activeElement)).toBe(true);
    fireEvent.keyDown(window, { key: 'Tab' });
    expect(dialog.contains(document.activeElement)).toBe(true);

    // Start preview request for ver-1 (will resolve AFTER ver-2)
    fireEvent.click(screen.getAllByRole('button', { name: /preview/i })[0]);

    // Switch version to ver-2 -> clears preview and bumps request seq
    rerender(
      <ScheduleExportModal
        open
        onClose={onClose}
        versionId="ver-2"
        versionName="Version Two"
        periods={[{ period_id: 'p-2', name: 'P2' }]}
      />
    );

    // Start preview request for ver-2
    fireEvent.click(screen.getAllByRole('button', { name: /preview/i })[0]);

    // Resolve ver-2 first, then stale ver-1
    await act(async () => {
      resolveV2({ data: { text: async () => '<html><body>Fresh V2 Deck</body></html>' } });
    });
    expect(await screen.findByTitle('Schedule Stakeholder Deck Preview')).toBeInTheDocument();

    await act(async () => {
      resolveV1({ data: { text: async () => '<html><body>Stale V1 Deck</body></html>' } });
    });
    // Still showing V2 preview (stale V1 ignored)
    expect(screen.getByTitle('Schedule Stakeholder Deck Preview')).toBeInTheDocument();

    // Escape closes dialog
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);

    // Closing restores previous focus
    rerender(
      <ScheduleExportModal
        open={false}
        onClose={onClose}
        versionId="ver-2"
        versionName="Version Two"
        periods={[{ period_id: 'p-2', name: 'P2' }]}
      />
    );
    await waitFor(() => {
      expect(document.activeElement).toBe(triggerBtn);
    });

    unmount();
    triggerBtn.remove();
  });

  test('ScheduleExportModal targets data-mineopt-viewport canvas and stops MediaStream tracks', async () => {
    const dummyCanvas = document.createElement('canvas');
    dummyCanvas.id = 'dummy-canvas';
    const stopTrack = jest.fn();
    const dummyCapture = jest.fn(() => ({ getTracks: () => [{ stop: stopTrack }] }));
    dummyCanvas.captureStream = dummyCapture;

    const vpCanvas = document.createElement('canvas');
    vpCanvas.id = 'viewport-canvas';
    vpCanvas.setAttribute('data-mineopt-viewport', 'true');
    const vpStop = jest.fn();
    vpCanvas.captureStream = jest.fn(() => ({ getTracks: () => [{ stop: vpStop }] }));

    document.body.appendChild(dummyCanvas);
    document.body.appendChild(vpCanvas);

    const origMR = global.MediaRecorder;
    class MockMediaRecorder {
      static isTypeSupported() {
        return true;
      }
      constructor() {
        this.state = 'inactive';
        this.ondataavailable = null;
        this.onstop = null;
      }
      start() {
        this.state = 'recording';
        throw new Error('forced failure to verify cleanup');
      }
      stop() {
        this.state = 'inactive';
        this.onstop?.();
      }
    }
    global.MediaRecorder = MockMediaRecorder;

    try {
      render(
        <ScheduleExportModal
          open
          onClose={jest.fn()}
          versionId="ver-1"
          versionName="V1"
          periods={[{ period_id: 'p-1', name: 'Q1' }]}
        />
      );
      fireEvent.click(screen.getByRole('button', { name: /webm|timelapse/i }));
      await waitFor(() => {
        expect(vpCanvas.captureStream).toHaveBeenCalledTimes(1);
        expect(dummyCapture).not.toHaveBeenCalled();
        expect(vpStop).toHaveBeenCalledTimes(1);
      });
    } finally {
      global.MediaRecorder = origMR;
      dummyCanvas.remove();
      vpCanvas.remove();
    }
  });
});
