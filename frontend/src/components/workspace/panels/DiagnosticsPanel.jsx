import React, { useEffect, useState } from 'react';
import { Activity, Download } from 'lucide-react';
import { healthAPI, optimizationAPI, reportingAPI } from '../../../services/api';
import { useToast } from '../../../context/ToastContext';
import { useWorkspaceStore } from '../../../store/workspaceStore';
import { BrandMark } from '../../common/BrandLogo';

const REPORT_OPTIONS = [
  { value: 'daily_summary', label: 'Daily Plan Summary' },
  { value: 'plant_performance', label: 'Wash Plant Performance' },
  { value: 'quality_compliance', label: 'Quality & Blend Compliance' },
  { value: 'stockpile_balance', label: 'Stockpile Inventory Balances' },
  { value: 'shift_plan', label: 'Shift & Crew Plan' },
];

export default function DiagnosticsPanel() {
  const activeScheduleVersionId = useWorkspaceStore((s) => s.activeScheduleVersionId);
  const sceneRevision = useWorkspaceStore((s) => s.sceneRevision);
  const { showToast } = useToast();
  const [readiness, setReadiness] = useState(null);
  const [explanations, setExplanations] = useState([]);
  const [reportType, setReportType] = useState('daily_summary');
  const [exporting, setExporting] = useState(false);

  useEffect(() => {
    let cancelled = false;
    healthAPI
      .ready()
      .then((res) => {
        if (!cancelled) setReadiness(res);
      })
      .catch(() => {
        if (!cancelled) setReadiness({ status: 'not_ready' });
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!activeScheduleVersionId) {
      return undefined;
    }
    let cancelled = false;
    optimizationAPI
      .getExplanations(activeScheduleVersionId)
      .then((res) => {
        if (cancelled) return;
        const list = Array.isArray(res) ? res : res?.explanations;
        setExplanations(Array.isArray(list) ? list : []);
      })
      .catch(() => {
        if (!cancelled) setExplanations([]);
      });
    return () => {
      cancelled = true;
    };
  }, [activeScheduleVersionId, sceneRevision]);

  const visibleExplanations = activeScheduleVersionId ? explanations : [];

  const handleExport = async (format) => {
    if (!activeScheduleVersionId) {
      showToast('Select a schedule version to export reports', 'error');
      return;
    }
    setExporting(true);
    try {
      const content = await reportingAPI.exportReport(format, reportType, {
        schedule_version_id: activeScheduleVersionId,
      });
      if (typeof window !== 'undefined' && typeof URL.createObjectURL === 'function') {
        const mime =
          format === 'json'
            ? 'application/json'
            : format === 'csv'
              ? 'text/csv'
              : 'text/html';
        const blob = new Blob(
          [typeof content === 'string' ? content : JSON.stringify(content, null, 2)],
          { type: mime }
        );
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = `${reportType}.${format}`;
        document.body.appendChild(a);
        a.click();
        a.remove();
        URL.revokeObjectURL(url);
      }
      showToast(`Exported ${reportType} as ${format.toUpperCase()}`, 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || `Failed to export ${format}`, 'error');
    } finally {
      setExporting(false);
    }
  };

  return (
    <div className="flex h-full flex-col bg-[var(--surface-1)] text-[var(--text-primary)] text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-hairline)] px-3 py-1.5">
        <span className="flex items-center gap-2 font-medium">
          <BrandMark size={15} />
          <Activity className="h-3.5 w-3.5 text-[var(--accent-primary)]" />
          System, Explanations &amp; RC Reporting
        </span>

        <div className="flex flex-wrap items-center gap-1.5">
          <select
            aria-label="Report type"
            value={reportType}
            onChange={(e) => setReportType(e.target.value)}
            className="h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1.5 text-[11px]"
          >
            {REPORT_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>

          {['json', 'csv', 'html'].map((fmt) => (
            <button
              key={fmt}
              type="button"
              disabled={!activeScheduleVersionId || exporting}
              onClick={() => handleExport(fmt)}
              className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 text-[11px] uppercase hover:bg-[var(--surface-3)] disabled:opacity-40"
            >
              <Download className="h-3 w-3" /> {fmt}
            </button>
          ))}

          <span
            className={`ml-2 text-[11px] font-medium ${
              readiness?.status === 'ready' ? 'text-[var(--status-ok)]' : 'text-[var(--status-warn)]'
            }`}
          >
            API: {readiness?.status || 'checking...'}
          </span>
        </div>
      </div>

      <div className="flex-1 overflow-auto p-3 space-y-2">
        {visibleExplanations.length === 0 ? (
          <div className="text-[var(--text-muted)]">
            No solver decision explanations recorded for the active schedule version.
          </div>
        ) : (
          visibleExplanations.map((ex, i) => (
            <div
              key={ex.explanation_id || i}
              className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2.5"
            >
              <div className="font-medium text-[var(--accent-primary)]">
                {ex.decision_type || 'Decision'}
              </div>
              <div className="mt-0.5 text-[11px] text-[var(--text-secondary)]">
                {ex.summary || ex.summary_text || '—'}
              </div>
            </div>
          ))
        )}
      </div>
    </div>
  );
}
