import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import ScheduleExportModal from '../components/workspace/modals/ScheduleExportModal';
import api, { csvExportAPI, scheduleExportAPI } from '../services/api';

jest.mock('../context/ToastContext', () => ({
  useToast: () => ({ showToast: jest.fn() }),
}));

describe('Wave 30 — Multi-Format Stakeholder Schedule Export Suite', () => {
  afterEach(() => {
    jest.restoreAllMocks();
  });

  test('csvExportAPI.listTemplates hits /csv/templates (not /export/csv/templates)', async () => {
    const spy = jest.spyOn(api, 'get').mockResolvedValue({ data: [{ key: 'borehole_collar' }] });
    const res = await csvExportAPI.listTemplates();
    expect(spy).toHaveBeenCalledWith('/csv/templates');
    expect(res[0].key).toBe('borehole_collar');
  });

  test('ScheduleExportModal renders all stakeholder, engineering, and 3D capture options and downloads authenticated blobs', async () => {
    const dlSpy = jest
      .spyOn(scheduleExportAPI, 'downloadExport')
      .mockResolvedValue('plan_schedule.xlsx');

    render(
      <ScheduleExportModal
        open
        onClose={jest.fn()}
        versionId="ver-12345"
        versionName="Operational Q1-Q4"
        periods={[
          { period_id: 'p1', name: '2026-Q1' },
          { period_id: 'p2', name: '2026-Q2' },
        ]}
      />
    );

    expect(screen.getByText(/Stakeholder Schedule Export Studio/i)).toBeInTheDocument();
    expect(screen.getByText(/Interactive HTML Deck/i)).toBeInTheDocument();
    expect(screen.getByText(/Board-Pack PDF/i)).toBeInTheDocument();
    expect(screen.getByText(/Excel Workbook/i)).toBeInTheDocument();
    expect(screen.getByText(/3D CAD \(\.dxf\)/i)).toBeInTheDocument();
    expect(screen.getByText(/GIS Polygons/i)).toBeInTheDocument();
    expect(screen.getByText(/MS Project/i)).toBeInTheDocument();
    expect(screen.getByText(/CSV Bundle/i)).toBeInTheDocument();
    expect(screen.getByText(/1080p PNG Snapshot/i)).toBeInTheDocument();
    expect(screen.getByText(/Multi-Period Storyboard/i)).toBeInTheDocument();
    expect(screen.getByText(/4D Timelapse \(WebM\)/i)).toBeInTheDocument();

    const dlButtons = screen.getAllByRole('button', { name: /Download/i });
    fireEvent.click(dlButtons[2]); // xlsx
    await waitFor(() =>
      expect(dlSpy).toHaveBeenCalledWith(
        'ver-12345',
        'xlsx',
        expect.objectContaining({ theme: 'light', audience: 'executive' }),
        expect.objectContaining({ signal: expect.anything() })
      )
    );
  });
});
