import React, { useEffect, useRef, useState } from 'react';
import {
  Camera,
  Download,
  Eye,
  FileArchive,
  FileSpreadsheet,
  FileText,
  Film,
  Grid,
  Globe,
  Layers,
  Loader2,
  Presentation,
  X,
} from 'lucide-react';
import { scheduleExportAPI } from '../../../services/api';
import { useToast } from '../../../context/ToastContext';
import { useWorkspaceStore } from '../../../store/workspaceStore';

const STAKEHOLDER_FORMATS = [
  { id: 'html_deck', label: 'Interactive HTML Deck', desc: 'Offline 2D SVG pit scrubber, Play/Pause & charts', icon: Presentation, preview: true },
  { id: 'pdf', label: 'Board-Pack PDF', desc: 'Executive report with snapshots & period summary', icon: FileText },
  { id: 'xlsx', label: 'Excel Workbook (.xlsx)', desc: '7 sheets with native stacked bar & progress charts', icon: FileSpreadsheet },
];

const ENGINEERING_FORMATS = [
  { id: 'dxf', label: '3D CAD (.dxf)', desc: 'Per-period & material layers at bench elevations', icon: Layers },
  { id: 'geojson', label: 'GIS Polygons (.geojson)', desc: 'GeoJSON polygons (WGS84 RFC 7946 when CRS configured)', icon: Globe },
  { id: 'msp_xml', label: 'MS Project (.xml)', desc: 'MSPDI hierarchy with tasks, resources & assignments', icon: FileText },
  { id: 'csv_zip', label: 'CSV Bundle (.zip)', desc: 'Tasks, periods, benches, flows, inventory & manifest', icon: FileArchive },
];

function triggerBlobDownload(blob, filename) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}

function getViewportCanvas() {
  return document.querySelector('canvas[data-mineopt-viewport="true"]');
}

function getFocusableElements(container) {
  if (!container) return [];
  return Array.from(
    container.querySelectorAll(
      'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
    )
  ).filter((el) => {
    if (el.hidden || el.getAttribute('aria-hidden') === 'true') return false;
    if (typeof window !== 'undefined' && typeof window.getComputedStyle === 'function') {
      const style = window.getComputedStyle(el);
      if (style.display === 'none' || style.visibility === 'hidden') return false;
    }
    return true;
  });
}

export default function ScheduleExportModal({
  open,
  onClose,
  versionId,
  versionName = 'Schedule',
  periods = [],
}) {
  const { showToast } = useToast();
  const activePeriodIndex = useWorkspaceStore((s) => s.activePeriodIndex);
  const activePeriodId = useWorkspaceStore((s) => s.activePeriodId);
  const setActivePeriodIndex = useWorkspaceStore((s) => s.setActivePeriodIndex);
  const setActivePeriodId = useWorkspaceStore((s) => s.setActivePeriodId);

  const [theme, setTheme] = useState('light');
  const [audience, setAudience] = useState('executive');
  const [includeChpp, setIncludeChpp] = useState(true);
  const [includeShifts, setIncludeShifts] = useState(true);
  const [busyFmt, setBusyFmt] = useState(null);
  const [previewHtml, setPreviewHtml] = useState('');
  const [previewUrl, setPreviewUrl] = useState('');
  const [captureNote, setCaptureNote] = useState('');
  const [viewportMounted, setViewportMounted] = useState(false);

  useEffect(() => {
    if (!open) {
      setViewportMounted(false);
      return undefined;
    }
    const check = () => setViewportMounted(Boolean(getViewportCanvas()));
    check();
    if (typeof MutationObserver === 'undefined' || !document.body) return undefined;
    let rafId = null;
    const scheduleCheck = () => {
      if (rafId !== null) return;
      rafId = window.requestAnimationFrame(() => {
        rafId = null;
        check();
      });
    };
    const obs = new MutationObserver(scheduleCheck);
    obs.observe(document.body, {
      childList: true,
      subtree: true,
      attributes: true,
      attributeFilter: ['data-mineopt-viewport'],
    });
    return () => {
      obs.disconnect();
      if (rafId !== null) window.cancelAnimationFrame(rafId);
    };
  }, [open]);
  const previewReqIdRef = useRef(0);
  const openRef = useRef(open);
  const mountedRef = useRef(true);
  const onCloseRef = useRef(onClose);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);
  const captureSessionRef = useRef(0);
  const dialogRef = useRef(null);
  const previousFocusRef = useRef(null);
  const activeRecorderRef = useRef(null);
  const activeStreamRef = useRef(null);
  const pendingRestorePeriodRef = useRef(null);
  const downloadAbortRef = useRef(null);
  const previewAbortRef = useRef(null);
  const setActivePeriodIndexRef = useRef(setActivePeriodIndex);
  const setActivePeriodIdRef = useRef(setActivePeriodId);

  useEffect(() => {
    setActivePeriodIndexRef.current = setActivePeriodIndex;
    setActivePeriodIdRef.current = setActivePeriodId;
  }, [setActivePeriodIndex, setActivePeriodId]);

  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  const restoreCapturedPeriod = () => {
    const restore = pendingRestorePeriodRef.current;
    if (!restore) return;
    pendingRestorePeriodRef.current = null;
    setActivePeriodIndexRef.current?.(restore.idx);
    setActivePeriodIdRef.current?.(restore.pid);
  };

  const stopActiveMedia = () => {
    captureSessionRef.current += 1;
    try {
      if (downloadAbortRef.current) {
        downloadAbortRef.current.abort();
        downloadAbortRef.current = null;
      }
      if (previewAbortRef.current) {
        previewAbortRef.current.abort();
        previewAbortRef.current = null;
      }
    } catch {
      // Ignore abort errors
    }
    try {
      if (activeRecorderRef.current && activeRecorderRef.current.state !== 'inactive') {
        activeRecorderRef.current.stop();
      }
    } catch {
      // Ignore already-stopped recorder
    }
    activeRecorderRef.current = null;
    if (activeStreamRef.current) {
      try {
        activeStreamRef.current.getTracks().forEach((t) => t.stop());
      } catch {
        // Ignore stream cleanup errors
      }
      activeStreamRef.current = null;
    }
    restoreCapturedPeriod();
  };

  useEffect(() => {
    openRef.current = open;
    return () => {
      openRef.current = false;
      stopActiveMedia();
      if (mountedRef.current) {
        setCaptureNote('');
        setBusyFmt(null);
      }
    };
  }, [open]);

  useEffect(() => {
    previewReqIdRef.current += 1;
    setPreviewHtml('');
    setBusyFmt((b) => (b === 'preview_deck' ? null : b));
    return () => {
      previewReqIdRef.current += 1;
    };
  }, [open, versionId, theme, audience, includeChpp, includeShifts]);

  useEffect(() => {
    if (!previewHtml) {
      setPreviewUrl('');
      return undefined;
    }
    const blob = new Blob([previewHtml], { type: 'text/html' });
    const url = URL.createObjectURL(blob);
    setPreviewUrl(url);
    return () => {
      URL.revokeObjectURL(url);
    };
  }, [previewHtml]);

  useEffect(() => {
    if (!open) return undefined;
    previousFocusRef.current = document.activeElement;
    const focusables = getFocusableElements(dialogRef.current);
    if (focusables.length > 0 && typeof focusables[0].focus === 'function') {
      focusables[0].focus();
    } else if (dialogRef.current && typeof dialogRef.current.focus === 'function') {
      dialogRef.current.focus();
    }
    const onKey = (e) => {
      if (e.key === 'Escape') {
        onCloseRef.current?.();
        return;
      }
      if (e.key === 'Tab' && dialogRef.current) {
        const items = getFocusableElements(dialogRef.current);
        if (items.length === 0) {
          e.preventDefault();
          return;
        }
        const first = items[0];
        const last = items[items.length - 1];
        if (e.shiftKey) {
          if (document.activeElement === first || !dialogRef.current.contains(document.activeElement)) {
            e.preventDefault();
            last.focus();
          }
        } else if (document.activeElement === last || !dialogRef.current.contains(document.activeElement)) {
          e.preventDefault();
          first.focus();
        }
      }
    };
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('keydown', onKey);
      const prev = previousFocusRef.current;
      previousFocusRef.current = null;
      if (prev && prev.isConnected && typeof prev.focus === 'function') {
        prev.focus();
      }
    };
  }, [open]);

  if (!open) return null;

  const isCapturing = busyFmt === 'webm' || busyFmt === 'storyboard';
  const matchedIdx =
    activePeriodId && Array.isArray(periods)
      ? periods.findIndex((p) => p.period_id === activePeriodId)
      : -1;
  const resolvedActiveIdx =
    matchedIdx >= 0
      ? matchedIdx
      : Math.max(0, Math.min(activePeriodIndex, Math.max(0, periods.length - 1)));

  const params = {
    theme,
    audience,
    include_chpp: includeChpp,
    include_shifts: includeShifts,
  };

  const handleDownload = async (fmt) => {
    if (!versionId) {
      showToast('Select a schedule version before exporting.', 'warning');
      return;
    }
    if (downloadAbortRef.current) {
      try { downloadAbortRef.current.abort(); } catch { /* ignore */ }
    }
    const ctrl = new AbortController();
    downloadAbortRef.current = ctrl;
    setBusyFmt(fmt);
    try {
      const fn = await scheduleExportAPI.downloadExport(versionId, fmt, params, { signal: ctrl.signal });
      if (downloadAbortRef.current === ctrl && openRef.current) {
        showToast(`Exported ${fn}`, 'success');
      }
    } catch (err) {
      if (err?.name === 'AbortError' || err?.name === 'CanceledError' || err?.code === 'ERR_CANCELED') {
        return;
      }
      if (downloadAbortRef.current === ctrl && openRef.current) {
        showToast(err?.response?.data?.detail || `Failed to export ${fmt}`, 'error');
      }
    } finally {
      if (downloadAbortRef.current === ctrl) {
        downloadAbortRef.current = null;
        if (openRef.current) setBusyFmt(null);
      }
    }
  };

  const handlePreviewDeck = async () => {
    if (!versionId) return;
    if (previewAbortRef.current) {
      try { previewAbortRef.current.abort(); } catch { /* ignore */ }
    }
    const ctrl = new AbortController();
    previewAbortRef.current = ctrl;
    const reqId = previewReqIdRef.current + 1;
    previewReqIdRef.current = reqId;
    setBusyFmt('preview_deck');
    try {
      const resp = await scheduleExportAPI.fetchExportBlob(versionId, 'html_deck', params, { signal: ctrl.signal });
      const text = await resp.data.text();
      if (previewReqIdRef.current === reqId && openRef.current) {
        setPreviewHtml(text);
      }
    } catch (err) {
      if (err?.name === 'AbortError' || err?.name === 'CanceledError' || err?.code === 'ERR_CANCELED') {
        return;
      }
      if (previewReqIdRef.current === reqId && openRef.current) {
        showToast(err?.response?.data?.detail || 'Failed to preview HTML deck', 'error');
      }
    } finally {
      if (previewAbortRef.current === ctrl) {
        previewAbortRef.current = null;
      }
      if (previewReqIdRef.current === reqId && openRef.current) {
        setBusyFmt(null);
      }
    }
  };

  const handleSnapshot1080p = async () => {
    const srcCanvas = getViewportCanvas();
    if (!srcCanvas) {
      showToast('Open the 3D Viewport to capture a 1080p PNG snapshot.', 'warning');
      return;
    }
    const mySession = captureSessionRef.current + 1;
    captureSessionRef.current = mySession;
    setBusyFmt('png_1080');
    try {
      const out = document.createElement('canvas');
      out.width = 1920;
      out.height = 1080;
      const ctx = out.getContext('2d');
      ctx.fillStyle = '#0b1220';
      ctx.fillRect(0, 0, out.width, out.height);
      ctx.drawImage(srcCanvas, 0, 0, out.width, out.height);

      // Branded footer banner
      ctx.fillStyle = 'rgba(15, 23, 42, 0.88)';
      ctx.fillRect(0, 1020, 1920, 60);
      ctx.fillStyle = '#d97706';
      ctx.fillRect(0, 1020, 1920, 3);
      ctx.fillStyle = '#f8fafc';
      ctx.font = 'bold 20px Inter, system-ui, sans-serif';
      const pName = periods[resolvedActiveIdx]?.name || `P${resolvedActiveIdx + 1}`;
      ctx.fillText(`MineOpt Pro  |  ${versionName}  |  ${pName}`, 28, 1058);

      const blob = await new Promise((res) => out.toBlob(res, 'image/png'));
      if (blob && openRef.current && captureSessionRef.current === mySession) {
        triggerBlobDownload(blob, `mineopt_snapshot_${String(versionId || 'view').slice(0, 8)}.png`);
        showToast('Captured 1080p PNG snapshot', 'success');
      }
    } catch {
      if (openRef.current && captureSessionRef.current === mySession) {
        showToast('Could not capture WebGL snapshot (check browser canvas permissions).', 'error');
      }
    } finally {
      if (openRef.current && captureSessionRef.current === mySession) setBusyFmt(null);
    }
  };

  const handleStoryboardPng = async () => {
    const srcCanvas = getViewportCanvas();
    if (!srcCanvas) {
      showToast('Open the 3D Viewport to generate a Multi-Period Storyboard.', 'warning');
      return;
    }
    const totalP = Math.max(1, periods.length);
    const idxs = Array.from(new Set([0, Math.floor(totalP * 0.33), Math.floor(totalP * 0.66), totalP - 1]));
    const mySession = captureSessionRef.current + 1;
    captureSessionRef.current = mySession;
    setBusyFmt('storyboard');
    const prevIdx = resolvedActiveIdx;
    const prevPid = periods[prevIdx]?.period_id ?? activePeriodId ?? null;
    pendingRestorePeriodRef.current = { idx: prevIdx, pid: prevPid };
    try {
      const cols = 2;
      const rows = Math.ceil(idxs.length / cols);
      const tw = 960;
      const th = 540;
      const out = document.createElement('canvas');
      out.width = cols * tw;
      out.height = rows * th + 64;
      const ctx = out.getContext('2d');
      ctx.fillStyle = '#0b1220';
      ctx.fillRect(0, 0, out.width, out.height);
      ctx.fillStyle = '#d97706';
      ctx.fillRect(0, 60, out.width, 4);
      ctx.fillStyle = '#f8fafc';
      ctx.font = 'bold 26px Inter, system-ui, sans-serif';
      ctx.fillText(`MineOpt Pro — 4D Schedule Storyboard: ${versionName}`, 28, 40);

      for (let i = 0; i < idxs.length; i += 1) {
        if (!openRef.current || captureSessionRef.current !== mySession) break;
        const pIdx = idxs[i];
        setCaptureNote(`Capturing frame ${i + 1}/${idxs.length}...`);
        setActivePeriodIndex(pIdx);
        setActivePeriodId?.(periods[pIdx]?.period_id ?? null);
        await new Promise((r) => setTimeout(r, 260));
        if (!openRef.current || captureSessionRef.current !== mySession) break;
        const gx = (i % cols) * tw;
        const gy = 64 + Math.floor(i / cols) * th;
        ctx.drawImage(srcCanvas, gx, gy, tw, th);
        ctx.fillStyle = 'rgba(15, 23, 42, 0.8)';
        ctx.fillRect(gx + 12, gy + 12, 260, 34);
        ctx.fillStyle = '#fde68a';
        ctx.font = 'bold 16px Inter, system-ui, sans-serif';
        ctx.fillText(`P${pIdx + 1}/${totalP}: ${periods[pIdx]?.name || ''}`, gx + 22, gy + 35);
      }

      if (openRef.current && captureSessionRef.current === mySession) {
        const blob = await new Promise((res) => out.toBlob(res, 'image/png'));
        if (blob && openRef.current && captureSessionRef.current === mySession) {
          triggerBlobDownload(blob, `mineopt_storyboard_${String(versionId || 'view').slice(0, 8)}.png`);
          showToast('Exported Multi-Period Storyboard PNG', 'success');
        }
      }
    } catch {
      if (openRef.current && captureSessionRef.current === mySession) {
        showToast('Failed to generate storyboard.', 'error');
      }
    } finally {
      restoreCapturedPeriod();
      if (captureSessionRef.current === mySession && openRef.current) {
        setCaptureNote('');
        setBusyFmt(null);
      }
    }
  };

  const handleTimelapseWebm = async () => {
    const srcCanvas = getViewportCanvas();
    if (!srcCanvas || typeof srcCanvas.captureStream !== 'function' || typeof MediaRecorder === 'undefined') {
      showToast('WebM video recording is not supported in this browser environment.', 'warning');
      return;
    }
    const mySession = captureSessionRef.current + 1;
    captureSessionRef.current = mySession;
    setBusyFmt('webm');
    const prevIdx = resolvedActiveIdx;
    const prevPid = periods[prevIdx]?.period_id ?? activePeriodId ?? null;
    pendingRestorePeriodRef.current = { idx: prevIdx, pid: prevPid };
    const totalP = Math.max(1, periods.length);
    let stream = null;
    let rec = null;
    try {
      stream = srcCanvas.captureStream(30);
      activeStreamRef.current = stream;
      const mime = MediaRecorder.isTypeSupported('video/webm;codecs=vp9') ? 'video/webm;codecs=vp9' : 'video/webm';
      rec = new MediaRecorder(stream, { mimeType: mime });
      activeRecorderRef.current = rec;
      const chunks = [];
      rec.ondataavailable = (ev) => {
        if (ev.data && ev.data.size > 0) chunks.push(ev.data);
      };
      const done = new Promise((resolve) => {
        rec.onstop = resolve;
      });
      rec.start();
      let aborted = false;
      for (let i = 0; i < totalP; i += 1) {
        if (!openRef.current || captureSessionRef.current !== mySession) {
          aborted = true;
          break;
        }
        setCaptureNote(`Recording P${i + 1}/${totalP}...`);
        setActivePeriodIndex(i);
        setActivePeriodId?.(periods[i]?.period_id ?? null);
        await new Promise((r) => setTimeout(r, 450));
        if (!openRef.current || captureSessionRef.current !== mySession) {
          aborted = true;
          break;
        }
      }
      if (rec.state !== 'inactive') rec.stop();
      await done;
      if (!aborted && openRef.current && captureSessionRef.current === mySession) {
        const blob = new Blob(chunks, { type: 'video/webm' });
        triggerBlobDownload(blob, `mineopt_timelapse_${String(versionId || 'view').slice(0, 8)}.webm`);
        showToast('Exported 4D Timelapse WebM video', 'success');
      }
    } catch {
      if (openRef.current && captureSessionRef.current === mySession) {
        showToast('4D timelapse recording failed.', 'error');
      }
    } finally {
      if (rec && rec.state !== 'inactive') {
        try {
          rec.stop();
        } catch {
          // Ignore stop errors
        }
      }
      if (activeRecorderRef.current === rec) {
        activeRecorderRef.current = null;
      }
      if (stream) {
        stream.getTracks().forEach((t) => t.stop());
      }
      if (activeStreamRef.current === stream) {
        activeStreamRef.current = null;
      }
      restoreCapturedPeriod();
      if (captureSessionRef.current === mySession && openRef.current) {
        setCaptureNote('');
        setBusyFmt(null);
      }
    }
  };

  return (
    <div
      ref={dialogRef}
      tabIndex={-1}
      role="dialog"
      aria-modal="true"
      aria-labelledby="schedule-export-modal-title"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm p-4"
    >
      <div className="flex max-h-[90vh] w-full max-w-4xl flex-col overflow-hidden rounded-xl border border-[var(--border-strong)] bg-[var(--surface-1)] shadow-2xl">
        <div className="flex items-center justify-between border-b border-[var(--border-hairline)] px-5 py-3">
          <div>
            <h2 id="schedule-export-modal-title" className="text-sm font-semibold text-[var(--text-primary)]">
              Stakeholder Schedule Export Studio
            </h2>
            <p className="text-[11px] text-[var(--text-secondary)]">
              {versionName} · {periods.length || 0} period(s)
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close export studio"
            className="rounded p-1 text-[var(--text-secondary)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-5 space-y-5 text-xs">
          {/* Options Strip */}
          <div className="flex flex-wrap items-center gap-3 rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)] px-3 py-2 text-[11px]">
            <label className="flex items-center gap-1.5">
              <span className="text-[var(--text-secondary)]">Audience</span>
              <select
                disabled={isCapturing}
                value={audience}
                onChange={(e) => setAudience(e.target.value)}
                className="rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5 py-0.5 disabled:opacity-50"
              >
                <option value="executive">Executive</option>
                <option value="operations">Operations</option>
                <option value="technical">Technical</option>
              </select>
            </label>
            <label className="flex items-center gap-1.5">
              <span className="text-[var(--text-secondary)]">Deck Theme</span>
              <select
                disabled={isCapturing}
                value={theme}
                onChange={(e) => setTheme(e.target.value)}
                className="rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5 py-0.5 disabled:opacity-50"
              >
                <option value="light">Light (Print)</option>
                <option value="dark">Dark (Boardroom)</option>
              </select>
            </label>
            <label className="inline-flex items-center gap-1.5">
              <input disabled={isCapturing} type="checkbox" checked={includeChpp} onChange={(e) => setIncludeChpp(e.target.checked)} className="accent-[var(--accent-primary)]" />
              Include CHPP
            </label>
            <label className="inline-flex items-center gap-1.5">
              <input disabled={isCapturing} type="checkbox" checked={includeShifts} onChange={(e) => setIncludeShifts(e.target.checked)} className="accent-[var(--accent-primary)]" />
              Include Shifts
            </label>
          </div>

          {previewHtml ? (
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <span className="font-semibold text-[var(--text-primary)]">Interactive HTML Deck Preview</span>
                <button
                  type="button"
                  onClick={() => setPreviewHtml('')}
                  className="rounded border border-[var(--border-strong)] px-2 py-0.5 text-[11px] hover:bg-[var(--surface-2)]"
                >
                  Back to Formats
                </button>
              </div>
              {previewUrl ? (
                <iframe
                  title="Schedule Stakeholder Deck Preview"
                  sandbox="allow-scripts"
                  src={previewUrl}
                  className="h-[52vh] w-full rounded-lg border border-[var(--border-strong)] bg-white"
                />
              ) : null}
            </div>
          ) : (
            <>
              <section className="space-y-2">
                <h3 className="text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                  Stakeholder Reports &amp; Spreadsheets
                </h3>
                <div className="grid gap-3 md:grid-cols-3">
                  {STAKEHOLDER_FORMATS.map((f) => {
                    const Icon = f.icon;
                    return (
                      <div key={f.id} className="flex flex-col justify-between rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)] p-3 gap-2">
                        <div>
                          <div className="flex items-center gap-2 font-semibold text-[var(--text-primary)]">
                            <Icon className="h-4 w-4 text-[var(--accent-primary)]" /> {f.label}
                          </div>
                          <p className="mt-1 text-[11px] text-[var(--text-secondary)]">{f.desc}</p>
                        </div>
                        <div className="flex items-center gap-1.5">
                          <button
                            type="button"
                            disabled={!versionId || busyFmt !== null}
                            onClick={() => handleDownload(f.id)}
                            className="inline-flex flex-1 items-center justify-center gap-1 rounded bg-[var(--accent-primary)] px-2 py-1 text-[11px] font-medium text-white hover:opacity-90 disabled:opacity-40"
                          >
                            {busyFmt === f.id ? <Loader2 className="h-3 w-3 animate-spin" /> : <Download className="h-3 w-3" />}
                            Download
                          </button>
                          {f.preview && (
                            <button
                              type="button"
                              disabled={!versionId || busyFmt !== null}
                              onClick={handlePreviewDeck}
                              className="inline-flex items-center gap-1 rounded border border-[var(--border-strong)] px-2 py-1 text-[11px] hover:bg-[var(--surface-2)] disabled:opacity-40"
                            >
                              <Eye className="h-3 w-3" /> Preview
                            </button>
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>
              </section>

              <section className="space-y-2">
                <h3 className="text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                  Engineering &amp; Planning Interchange
                </h3>
                <div className="grid gap-3 md:grid-cols-2">
                  {ENGINEERING_FORMATS.map((f) => {
                    const Icon = f.icon;
                    return (
                      <div key={f.id} className="flex items-center justify-between gap-3 rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)] p-3">
                        <div className="min-w-0">
                          <div className="flex items-center gap-1.5 font-semibold text-[var(--text-primary)]">
                            <Icon className="h-3.5 w-3.5 text-sky-400" /> {f.label}
                          </div>
                          <p className="text-[11px] text-[var(--text-secondary)] truncate">{f.desc}</p>
                        </div>
                        <button
                          type="button"
                          disabled={!versionId || busyFmt !== null}
                          onClick={() => handleDownload(f.id)}
                          className="inline-flex shrink-0 items-center gap-1 rounded border border-[var(--border-strong)] bg-[var(--surface-2)] px-2.5 py-1 text-[11px] font-medium hover:bg-[var(--surface-3)] disabled:opacity-40"
                        >
                          {busyFmt === f.id ? <Loader2 className="h-3 w-3 animate-spin" /> : <Download className="h-3 w-3" />}
                          Export
                        </button>
                      </div>
                    );
                  })}
                </div>
              </section>

              <section className="space-y-2">
                <div className="flex items-center justify-between">
                  <h3 className="text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                    3D Viewport Visuals &amp; Video Capture
                  </h3>
                  {!viewportMounted ? (
                    <span className="text-[10px] text-amber-400 font-medium">3D viewport not mounted — open the 3D Viewport to capture</span>
                  ) : (
                    captureNote && <span className="text-[10px] text-amber-400 font-medium">{captureNote}</span>
                  )}
                </div>
                <div className="grid gap-3 md:grid-cols-3">
                  <button
                    type="button"
                    disabled={busyFmt !== null || !viewportMounted}
                    onClick={handleSnapshot1080p}
                    className="flex flex-col items-start gap-1 rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)] p-3 text-left hover:border-[var(--accent-primary)] disabled:opacity-40"
                  >
                    <span className="inline-flex items-center gap-1.5 font-semibold text-[var(--text-primary)]">
                      <Camera className="h-4 w-4 text-emerald-400" /> 1080p PNG Snapshot
                    </span>
                    <span className="text-[11px] text-[var(--text-secondary)]">Active 3D frame with branded footer bar</span>
                  </button>
                  <button
                    type="button"
                    disabled={busyFmt !== null || !viewportMounted}
                    onClick={handleStoryboardPng}
                    className="flex flex-col items-start gap-1 rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)] p-3 text-left hover:border-[var(--accent-primary)] disabled:opacity-40"
                  >
                    <span className="inline-flex items-center gap-1.5 font-semibold text-[var(--text-primary)]">
                      <Grid className="h-4 w-4 text-amber-400" /> Multi-Period Storyboard
                    </span>
                    <span className="text-[11px] text-[var(--text-secondary)]">2×2 sheet from Start to EOP</span>
                  </button>
                  <button
                    type="button"
                    disabled={busyFmt !== null || !viewportMounted}
                    onClick={handleTimelapseWebm}
                    className="flex flex-col items-start gap-1 rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)] p-3 text-left hover:border-[var(--accent-primary)] disabled:opacity-40"
                  >
                    <span className="inline-flex items-center gap-1.5 font-semibold text-[var(--text-primary)]">
                      <Film className="h-4 w-4 text-cyan-400" /> 4D Timelapse (WebM)
                    </span>
                    <span className="text-[11px] text-[var(--text-secondary)]">Record full schedule animation locally</span>
                  </button>
                </div>
              </section>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
