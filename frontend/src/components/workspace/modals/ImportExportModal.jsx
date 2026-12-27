import React, { useEffect, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  Database,
  Download,
  FileCode2,
  Image as ImageIcon,
  Layers,
  Trash2,
  Upload,
  X,
} from 'lucide-react';
import { boreholeAPI, cadStringAPI, rasterAPI, surfaceAPI } from '../../../services/api';
import { useSite } from '../../../context/SiteContext';
import { useToast } from '../../../context/ToastContext';
import { useWorkspaceStore } from '../../../store/workspaceStore';

const TABS = [
  { id: 'boreholes', label: 'Boreholes (4-Table)', icon: Database },
  { id: 'strings', label: 'CAD Strings (DXF / STR)', icon: FileCode2 },
  { id: 'surfaces', label: 'DTMs & Surfaces', icon: Layers },
  { id: 'imagery', label: 'Aerial Imagery & ECW', icon: ImageIcon },
];

export default function ImportExportModal({ isOpen, onClose, initialTab = 'boreholes' }) {
  const { currentSiteId, currentSite } = useSite();
  const { showToast } = useToast();
  const bumpSceneRevision = useWorkspaceStore((s) => s.bumpSceneRevision);

  const [tab, setTab] = useState(initialTab);
  const [busy, setBusy] = useState(false);

  // Boreholes 4-table
  const [collarFile, setCollarFile] = useState(null);
  const [surveyFile, setSurveyFile] = useState(null);
  const [lithFile, setLithFile] = useState(null);
  const [assayFile, setAssayFile] = useState(null);
  const [bhFormat, setBhFormat] = useState('CSV');
  const [dtmSurfaceId, setDtmSurfaceId] = useState('');
  const [qaqcSummary, setQaqcSummary] = useState(null);

  // Strings DXF/STR
  const [strFile, setStrFile] = useState(null);
  const [strType, setStrType] = useState('pit_boundary');
  const [exportError, setExportError] = useState(null);

  // DTM / Surface
  const [surfFile, setSurfFile] = useState(null);
  const [surfName, setSurfName] = useState('');
  const [surfType, setSurfType] = useState('terrain');
  const [maxEdge, setMaxEdge] = useState('');
  const [surfaces, setSurfaces] = useState([]);

  // Imagery & ECW
  const [rasterFile, setRasterFile] = useState(null);
  const [worldFile, setWorldFile] = useState(null);
  const [rasterName, setRasterName] = useState('');
  const [rasters, setRasters] = useState([]);
  const [capabilities, setCapabilities] = useState(null);

  useEffect(() => {
    setTab(initialTab);
  }, [initialTab]);

  const loadSiteAssets = async (siteId) => {
    if (!siteId) return;
    const [sRes, rRes, capRes] = await Promise.allSettled([
      surfaceAPI.listBySite(siteId),
      rasterAPI.listBySite(siteId),
      rasterAPI.getCapabilities(),
    ]);
    if (sRes.status === 'fulfilled') setSurfaces(sRes.value || []);
    if (rRes.status === 'fulfilled') setRasters(rRes.value || []);
    if (capRes.status === 'fulfilled') setCapabilities(capRes.value || null);
  };

  useEffect(() => {
    if (isOpen && currentSiteId) {
      loadSiteAssets(currentSiteId);
    }
  }, [isOpen, currentSiteId]);

  if (!isOpen) return null;

  const handleBoreholeImport = async (e) => {
    e.preventDefault();
    if (!currentSiteId || !collarFile) return;
    setBusy(true);
    try {
      const fd = new FormData();
      fd.append('site_id', currentSiteId);
      fd.append('collar_file', collarFile);
      if (surveyFile) fd.append('survey_file', surveyFile);
      if (lithFile) fd.append('lithology_file', lithFile);
      if (assayFile) fd.append('assay_file', assayFile);
      if (dtmSurfaceId) fd.append('dtm_surface_id', dtmSurfaceId);
      fd.append('source_format', bhFormat);

      const res = await boreholeAPI.importFiles(fd);
      setQaqcSummary(res);
      if (res.success) {
        showToast(
          `Imported ${res.collars_imported} collars, ${res.intervals_imported} intervals`,
          'success'
        );
        bumpSceneRevision();
      } else {
        showToast(`Import blocked by ${res.errors?.length || 1} QA/QC error(s)`, 'error');
      }
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Borehole import failed', 'error');
    } finally {
      setBusy(false);
    }
  };

  const handleStringImport = async (e) => {
    e.preventDefault();
    if (!currentSiteId || !strFile) return;
    setBusy(true);
    try {
      const fd = new FormData();
      fd.append('site_id', currentSiteId);
      fd.append('default_string_type', strType);
      fd.append('file', strFile);
      const res = await cadStringAPI.importFile(fd);
      showToast(`Imported ${res.imported_count || 0} CAD strings`, 'success');
      bumpSceneRevision();
    } catch (err) {
      showToast(err?.response?.data?.detail || 'CAD string import failed', 'error');
    } finally {
      setBusy(false);
    }
  };

  const handleStringExport = async (fmt) => {
    if (!currentSiteId) return;
    setBusy(true);
    setExportError(null);
    try {
      const filename = await cadStringAPI.downloadSiteExport(currentSiteId, fmt);
      showToast(`Exported ${filename || fmt.toUpperCase()}`, 'success');
    } catch (err) {
      const msg = err?.response?.data?.detail || err?.message || `Failed to export .${fmt.toUpperCase()}`;
      setExportError(msg);
      showToast(msg, 'error');
    } finally {
      setBusy(false);
    }
  };

  const handleSurfaceImport = async (e) => {
    e.preventDefault();
    if (!currentSiteId || !surfFile) return;
    setBusy(true);
    try {
      const fd = new FormData();
      fd.append('site_id', currentSiteId);
      if (surfName.trim()) fd.append('name', surfName.trim());
      fd.append('surface_type', surfType);
      if (maxEdge && Number(maxEdge) > 0) fd.append('max_edge_length', String(Number(maxEdge)));
      fd.append('file', surfFile);
      const res = await surfaceAPI.importFile(fd);
      showToast(`Imported DTM "${res.name}" (${res.triangle_count} tris)`, 'success');
      await loadSiteAssets(currentSiteId);
      bumpSceneRevision();
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Surface import failed', 'error');
    } finally {
      setBusy(false);
    }
  };

  const handleRasterUpload = async (e) => {
    e.preventDefault();
    if (!currentSiteId || !rasterFile) return;
    setBusy(true);
    try {
      const fd = new FormData();
      fd.append('site_id', currentSiteId);
      fd.append('file', rasterFile);
      if (worldFile) fd.append('world_file', worldFile);
      if (rasterName.trim()) fd.append('name', rasterName.trim());
      const res = await rasterAPI.upload(fd);
      showToast(`Uploaded aerial overlay "${res.name}" (${res.source_format})`, 'success');
      await loadSiteAssets(currentSiteId);
      bumpSceneRevision();
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Aerial imagery upload failed', 'error');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm p-4"
      role="dialog"
      aria-modal="true"
      aria-label="Import and Export Hub"
    >
      <div className="flex h-[580px] w-full max-w-4xl flex-col overflow-hidden rounded-xl border border-[var(--border-strong)] bg-[var(--surface-1)] text-[var(--text-primary)] shadow-2xl">
        <div className="flex items-center justify-between border-b border-[var(--border-hairline)] px-4 py-3">
          <div>
            <h2 className="text-sm font-semibold">Mining Data Import &amp; Export Hub</h2>
            <p className="text-[11px] text-[var(--text-muted)]">
              Site: <strong>{currentSite?.name || 'No active site'}</strong> · CRS EPSG:
              {currentSite?.crs_epsg || '—'}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close Import Hub"
            className="rounded p-1 text-[var(--text-secondary)] hover:bg-[var(--surface-2)]"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex gap-1 border-b border-[var(--border-hairline)] bg-[var(--surface-0)] px-3 py-1.5">
          {TABS.map((t) => {
            const Icon = t.icon;
            const active = tab === t.id;
            return (
              <button
                key={t.id}
                type="button"
                onClick={() => setTab(t.id)}
                className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${
                  active
                    ? 'bg-[var(--accent-primary)] text-white'
                    : 'text-[var(--text-secondary)] hover:bg-[var(--surface-2)]'
                }`}
              >
                <Icon className="h-3.5 w-3.5" />
                {t.label}
              </button>
            );
          })}
        </div>

        <div className="flex-1 overflow-auto p-4 text-xs">
          {tab === 'boreholes' && (
            <form onSubmit={handleBoreholeImport} className="space-y-3">
              <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
                <label className="rounded-lg border border-[var(--border-strong)] bg-[var(--surface-0)] p-2.5 space-y-1 cursor-pointer">
                  <span className="block font-medium">1. Collar CSV *</span>
                  <input type="file" accept=".csv,.txt" required onChange={(e) => setCollarFile(e.target.files?.[0] || null)} className="w-full text-[11px]" />
                </label>
                <label className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)] p-2.5 space-y-1 cursor-pointer">
                  <span className="block font-medium">2. Survey CSV</span>
                  <input type="file" accept=".csv,.txt" onChange={(e) => setSurveyFile(e.target.files?.[0] || null)} className="w-full text-[11px]" />
                </label>
                <label className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)] p-2.5 space-y-1 cursor-pointer">
                  <span className="block font-medium">3. Lithology / Seam</span>
                  <input type="file" accept=".csv,.txt" onChange={(e) => setLithFile(e.target.files?.[0] || null)} className="w-full text-[11px]" />
                </label>
                <label className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)] p-2.5 space-y-1 cursor-pointer">
                  <span className="block font-medium">4. Assays / Quality</span>
                  <input type="file" accept=".csv,.txt" onChange={(e) => setAssayFile(e.target.files?.[0] || null)} className="w-full text-[11px]" />
                </label>
              </div>
              <div className="flex flex-wrap items-center gap-3">
                <select value={bhFormat} onChange={(e) => setBhFormat(e.target.value)} className="rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1">
                  <option value="CSV">Generic CSV</option>
                  <option value="StandardCSV">Standard Multi-Table CSV</option>
                  <option value="Surpac">ASCII String / Assay CSV</option>
                  <option value="StratigraphicCSV">Stratigraphic Seam CSV</option>
                  <option value="GeoDB">Geological Database CSV</option>
                </select>
                <select value={dtmSurfaceId} onChange={(e) => setDtmSurfaceId(e.target.value)} className="rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1">
                  <option value="">No DTM RL validation</option>
                  {surfaces.map((s) => (
                    <option key={s.surface_id} value={s.surface_id}>Check Collar RL vs {s.name}</option>
                  ))}
                </select>
                <button
                  type="submit"
                  disabled={!currentSiteId || !collarFile || busy}
                  className="inline-flex items-center gap-1.5 rounded bg-[var(--accent-primary)] px-3 py-1.5 font-medium text-white disabled:opacity-40"
                >
                  <Upload className="h-3.5 w-3.5" /> {busy ? 'Importing…' : 'Import & Validate Boreholes'}
                </button>
              </div>

              {qaqcSummary && (
                <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)] p-3 space-y-2">
                  <div className="flex items-center gap-4">
                    <span className="font-medium">
                      Collars: {qaqcSummary.collars_imported} · Surveys: {qaqcSummary.surveys_imported} · Intervals: {qaqcSummary.intervals_imported} · Traces: {qaqcSummary.traces_calculated}
                    </span>
                    <span className="text-[var(--status-warn-text)]">
                      Warnings: {qaqcSummary.warnings?.length || 0}
                    </span>
                    <span className="text-[var(--status-err-text)]">
                      Errors: {qaqcSummary.errors?.length || 0}
                    </span>
                  </div>
                  {(qaqcSummary.errors?.length > 0 || qaqcSummary.warnings?.length > 0) && (
                    <div className="max-h-40 overflow-auto text-[11px] space-y-1">
                      {[...(qaqcSummary.errors || []), ...(qaqcSummary.warnings || [])].slice(0, 50).map((it, idx) => (
                        <div key={idx} className="flex items-center gap-2">
                          <AlertTriangle className="h-3 w-3 shrink-0 text-[var(--status-warn-text)]" />
                          <span><strong>{it.hole_id || 'File'}</strong> [{it.field}]: {it.message}</span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </form>
          )}

          {tab === 'strings' && (
            <div className="space-y-4">
              <form onSubmit={handleStringImport} className="flex flex-wrap items-end gap-3">
                <label className="space-y-1">
                  <span className="block text-[11px] text-[var(--text-secondary)]">DXF or Surpac .str file</span>
                  <input type="file" accept=".dxf,.str" required onChange={(e) => setStrFile(e.target.files?.[0] || null)} />
                </label>
                <label className="space-y-1">
                  <span className="block text-[11px] text-[var(--text-secondary)]">Default String Type</span>
                  <select value={strType} onChange={(e) => setStrType(e.target.value)} className="rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1">
                    <option value="pit_boundary">Pit Boundary</option>
                    <option value="bench_crest">Bench Crest</option>
                    <option value="bench_toe">Bench Toe</option>
                    <option value="haul_road">Haul Road</option>
                    <option value="ramp">Ramp</option>
                    <option value="fault">Geological Fault</option>
                    <option value="contour">Contour</option>
                  </select>
                </label>
                <button type="submit" disabled={!currentSiteId || !strFile || busy} className="inline-flex items-center gap-1.5 rounded bg-[var(--accent-primary)] px-3 py-1.5 font-medium text-white disabled:opacity-40">
                  <Upload className="h-3.5 w-3.5" /> Import Strings to 3D
                </button>
              </form>
              {currentSiteId && (
                <div className="space-y-2 pt-2 border-t border-[var(--border-hairline)]">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-[var(--text-secondary)]">Export all site strings:</span>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => handleStringExport('dxf')}
                      className="inline-flex items-center gap-1 rounded border border-[var(--border-strong)] px-2.5 py-1 hover:bg-[var(--surface-2)] disabled:opacity-40"
                    >
                      <Download className="h-3 w-3" /> Export DXF
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => handleStringExport('str')}
                      className="inline-flex items-center gap-1 rounded border border-[var(--border-strong)] px-2.5 py-1 hover:bg-[var(--surface-2)] disabled:opacity-40"
                    >
                      <Download className="h-3 w-3" /> Export Surpac .str
                    </button>
                  </div>
                  {exportError && (
                    <div role="alert" className="text-[11px] text-[var(--status-err-text)]">
                      {exportError}
                    </div>
                  )}
                </div>
              )}
            </div>
          )}

          {tab === 'surfaces' && (
            <div className="space-y-4">
              <form onSubmit={handleSurfaceImport} className="flex flex-wrap items-end gap-3">
                <label className="space-y-1">
                  <span className="block text-[11px] text-[var(--text-secondary)]">DTM File (.dxf, .xml, .asc, .tif, .csv)</span>
                  <input type="file" accept=".dxf,.xml,.asc,.grd,.tif,.tiff,.csv,.xyz,.txt" required onChange={(e) => setSurfFile(e.target.files?.[0] || null)} />
                </label>
                <label className="space-y-1">
                  <span className="block text-[11px] text-[var(--text-secondary)]">Surface Name</span>
                  <input value={surfName} onChange={(e) => setSurfName(e.target.value)} placeholder="Topography DTM" className="rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1" />
                </label>
                <label className="space-y-1">
                  <span className="block text-[11px] text-[var(--text-secondary)]">Type</span>
                  <select value={surfType} onChange={(e) => setSurfType(e.target.value)} className="rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1">
                    <option value="terrain">Terrain / Topo</option>
                    <option value="pit_design">Pit Design</option>
                    <option value="seam_roof">Seam Roof</option>
                    <option value="seam_floor">Seam Floor</option>
                    <option value="dump_design">Dump Design</option>
                  </select>
                </label>
                <label className="space-y-1">
                  <span className="block text-[11px] text-[var(--text-secondary)]">Max Tri Edge (m)</span>
                  <input type="number" value={maxEdge} onChange={(e) => setMaxEdge(e.target.value)} placeholder="Optional" className="w-24 rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1 tabular-nums" />
                </label>
                <button type="submit" disabled={!currentSiteId || !surfFile || busy} className="inline-flex items-center gap-1.5 rounded bg-[var(--accent-primary)] px-3 py-1.5 font-medium text-white disabled:opacity-40">
                  <Upload className="h-3.5 w-3.5" /> Import DTM
                </button>
              </form>
              <div className="rounded border border-[var(--border-hairline)] divide-y divide-[var(--border-hairline)]">
                {surfaces.map((s) => (
                  <div key={s.surface_id} className="flex items-center justify-between px-3 py-1.5">
                    <span>
                      <strong>{s.name}</strong> · {s.surface_type} · {s.triangle_count} triangles
                    </span>
                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        onClick={() =>
                          surfaceAPI
                            .downloadExport(s.surface_id, 'dxf')
                            .then((fn) => showToast(`Downloaded ${fn}`, 'success'))
                            .catch((err) => showToast(err?.response?.data?.detail || 'Surface DXF export failed', 'error'))
                        }
                        className="text-[var(--accent-primary)] hover:underline"
                      >
                        DXF
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          surfaceAPI
                            .downloadExport(s.surface_id, 'landxml')
                            .then((fn) => showToast(`Downloaded ${fn}`, 'success'))
                            .catch((err) => showToast(err?.response?.data?.detail || 'Surface LandXML export failed', 'error'))
                        }
                        className="text-[var(--accent-primary)] hover:underline"
                      >
                        LandXML
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {tab === 'imagery' && (
            <div className="space-y-4">
              {capabilities && (
                <div className="flex items-center gap-2 rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)] px-3 py-2">
                  {capabilities.ecw_readable ? (
                    <CheckCircle2 className="h-4 w-4 text-[var(--status-ok-text)] shrink-0" />
                  ) : (
                    <AlertTriangle className="h-4 w-4 text-[var(--status-warn-text)] shrink-0" />
                  )}
                  <div className="text-[11px]">
                    <strong>ECW Read Status:</strong>{' '}
                    {capabilities.native_ecw
                      ? 'Native GDAL ECW read-only driver active.'
                      : capabilities.external_ecw_bridge
                        ? `ECW Read-Only Active via GDAL bridge (${capabilities.gdal_translate_path}).`
                        : 'GDAL ECW read-only bridge missing — install GISInternals.GDAL + GISInternals.GDAL.ECW to read .ecw.'}
                  </div>
                </div>
              )}

              <form onSubmit={handleRasterUpload} className="flex flex-wrap items-end gap-3">
                <label className="space-y-1">
                  <span className="block text-[11px] text-[var(--text-secondary)]">Aerial Raster (.tif, .ecw, .png, .jpg)</span>
                  <input type="file" accept=".tif,.tiff,.ecw,.png,.jpg,.jpeg,.asc,.jp2" required onChange={(e) => setRasterFile(e.target.files?.[0] || null)} />
                </label>
                <label className="space-y-1">
                  <span className="block text-[11px] text-[var(--text-secondary)]">Optional Worldfile (.jgw/.pgw/.tfw)</span>
                  <input type="file" accept=".jgw,.pgw,.tfw,.wld" onChange={(e) => setWorldFile(e.target.files?.[0] || null)} />
                </label>
                <label className="space-y-1">
                  <span className="block text-[11px] text-[var(--text-secondary)]">Overlay Name</span>
                  <input value={rasterName} onChange={(e) => setRasterName(e.target.value)} placeholder="Drone Ortho" className="rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1" />
                </label>
                <button type="submit" disabled={!currentSiteId || !rasterFile || busy} className="inline-flex items-center gap-1.5 rounded bg-[var(--accent-primary)] px-3 py-1.5 font-medium text-white disabled:opacity-40">
                  <Upload className="h-3.5 w-3.5" /> Drape Overlay
                </button>
              </form>

              <div className="rounded border border-[var(--border-hairline)] divide-y divide-[var(--border-hairline)]">
                {rasters.map((r) => (
                  <div key={r.raster_id} className="flex items-center justify-between px-3 py-1.5">
                    <span>
                      <strong>{r.name}</strong> ({r.source_format}) · {r.width}×{r.height}px
                    </span>
                    <button
                      type="button"
                      onClick={async () => {
                        await rasterAPI.remove(r.raster_id);
                        loadSiteAssets(currentSiteId);
                        bumpSceneRevision();
                      }}
                      className="text-[var(--text-muted)] hover:text-[var(--status-err)]"
                      aria-label={`Remove ${r.name}`}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                ))}
                {rasters.length === 0 && (
                  <div className="p-3 text-[var(--text-muted)]">No aerial orthophotos uploaded yet.</div>
                )}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
