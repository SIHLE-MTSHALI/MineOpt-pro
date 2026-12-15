import React, { useEffect, useState } from 'react';
import { Building2, Calendar, Layers, Plus, Settings2, Trash2, Truck, X } from 'lucide-react';
import { calendarAPI, configAPI, crsAPI, resourcesAPI } from '../../../services/api';
import { useSite } from '../../../context/SiteContext';
import { useToast } from '../../../context/ToastContext';
import { useWorkspaceStore } from '../../../store/workspaceStore';

const TABS = [
  { id: 'site', label: 'Site & CRS', icon: Building2 },
  { id: 'materials', label: 'Materials', icon: Layers },
  { id: 'qualities', label: 'Quality Fields', icon: Settings2 },
  { id: 'calendars', label: 'Calendars', icon: Calendar },
  { id: 'fleets', label: 'Equipment Fleets', icon: Truck },
];

export default function ProjectSetupModal({ isOpen, onClose }) {
  const { currentSiteId, currentSite, selectSite, reloadSites } = useSite();
  const { showToast } = useToast();
  const bumpSceneRevision = useWorkspaceStore((s) => s.bumpSceneRevision);

  const [tab, setTab] = useState('site');
  const [busy, setBusy] = useState(false);

  // Site & CRS
  const [siteName, setSiteName] = useState('');
  const [crsEpsg, setCrsEpsg] = useState(32735);
  const [crsName, setCrsName] = useState('WGS 84 / UTM zone 35S');
  const [timeZone, setTimeZone] = useState('Africa/Johannesburg');
  const [crsList, setCrsList] = useState([]);

  // Domain references
  const [materials, setMaterials] = useState([]);
  const [matName, setMatName] = useState('');
  const [matCat, setMatCat] = useState('Coal');
  const [matDensity, setMatDensity] = useState('1.45');

  const [qualities, setQualities] = useState([]);
  const [qName, setQName] = useState('');
  const [qUnits, setQUnits] = useState('%');
  const [qBasis, setQBasis] = useState('ADB');
  const [qDir, setQDir] = useState('Max');

  const [calendars, setCalendars] = useState([]);
  const [calName, setCalName] = useState('Main Production Calendar');
  const [calStart, setCalStart] = useState(() => new Date().toISOString().slice(0, 10));
  const [calPeriods, setCalPeriods] = useState('14');
  const [calGranularity, setCalGranularity] = useState('Shift');
  const [calHours, setCalHours] = useState('12');

  const [fleets, setFleets] = useState([]);
  const [fleetName, setFleetName] = useState('');
  const [fleetType, setFleetType] = useState('Excavator');
  const [fleetRate, setFleetRate] = useState('650');
  const [fleetRateUnit, setFleetRateUnit] = useState('t/h');
  const [fleetCostHr, setFleetCostHr] = useState('450');

  const loadRefs = async (siteId) => {
    if (!siteId) return;
    const [mRes, qRes, cRes, fRes] = await Promise.allSettled([
      configAPI.getMaterialTypes(siteId),
      configAPI.getQualityFields(siteId),
      calendarAPI.getCalendars(siteId),
      resourcesAPI.listBySite(siteId),
    ]);
    if (mRes.status === 'fulfilled') setMaterials(mRes.value || []);
    if (qRes.status === 'fulfilled') setQualities(qRes.value || []);
    if (cRes.status === 'fulfilled') setCalendars(cRes.value || []);
    if (fRes.status === 'fulfilled') setFleets(fRes.value || []);
  };

  useEffect(() => {
    if (!isOpen) return;
    crsAPI
      .getSystems()
      .then((res) => setCrsList(Array.isArray(res) ? res : res?.systems || []))
      .catch(() => {});
    if (currentSiteId) {
      loadRefs(currentSiteId);
    }
  }, [isOpen, currentSiteId]);

  if (!isOpen) return null;

  const handleCreateSite = async (e) => {
    e.preventDefault();
    if (!siteName.trim()) return;
    setBusy(true);
    try {
      const created = await configAPI.createSite({
        name: siteName.trim(),
        crs_epsg: Number(crsEpsg) || 32735,
        crs_name: crsName.trim() || `EPSG:${crsEpsg}`,
        time_zone: timeZone.trim() || 'UTC',
        unit_system: 'Metric',
      });
      setSiteName('');
      await reloadSites();
      selectSite(created.site_id);
      await loadRefs(created.site_id);
      bumpSceneRevision();
      showToast(`Created mine project "${created.name}"`, 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Failed to create mine site', 'error');
    } finally {
      setBusy(false);
    }
  };

  const handleAddMaterial = async (e) => {
    e.preventDefault();
    if (!currentSiteId || !matName.trim()) return;
    try {
      await configAPI.createMaterialType({
        site_id: currentSiteId,
        name: matName.trim(),
        category: matCat,
        default_density: Number(matDensity) || 1.45,
      });
      setMatName('');
      await loadRefs(currentSiteId);
      showToast('Material added', 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Failed to add material', 'error');
    }
  };

  const handleAddQuality = async (e) => {
    e.preventDefault();
    if (!currentSiteId || !qName.trim()) return;
    try {
      await configAPI.createQualityField({
        site_id: currentSiteId,
        name: qName.trim(),
        units: qUnits,
        basis: qBasis,
        constraint_direction_default: qDir,
      });
      setQName('');
      await loadRefs(currentSiteId);
      showToast('Quality field added', 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Failed to add quality field', 'error');
    }
  };

  const handleGenerateCalendar = async (e) => {
    e.preventDefault();
    if (!currentSiteId || !calName.trim()) return;
    setBusy(true);
    try {
      const res = await calendarAPI.generateCalendar({
        site_id: currentSiteId,
        name: calName.trim(),
        start_date: calStart,
        num_periods: Number(calPeriods) || 14,
        granularity: calGranularity,
        shift_hours: Number(calHours) || 12,
      });
      await loadRefs(currentSiteId);
      bumpSceneRevision();
      showToast(`Generated ${res.periods_created} ${calGranularity} periods`, 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Calendar generation failed', 'error');
    } finally {
      setBusy(false);
    }
  };

  const handleAddFleet = async (e) => {
    e.preventDefault();
    if (!currentSiteId || !fleetName.trim()) return;
    try {
      await resourcesAPI.create(currentSiteId, {
        name: fleetName.trim(),
        resource_type: fleetType,
        base_rate: Number(fleetRate) || 500,
        base_rate_units: fleetRateUnit,
        cost_per_hour: Number(fleetCostHr) || 0,
      });
      setFleetName('');
      await loadRefs(currentSiteId);
      bumpSceneRevision();
      showToast('Equipment fleet created', 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Failed to create fleet', 'error');
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm p-4"
      role="dialog"
      aria-modal="true"
      aria-label="Project Setup Wizard"
    >
      <div className="flex h-[560px] w-full max-w-3xl flex-col overflow-hidden rounded-xl border border-[var(--border-strong)] bg-[var(--surface-1)] text-[var(--text-primary)] shadow-2xl">
        <div className="flex items-center justify-between border-b border-[var(--border-hairline)] px-4 py-3">
          <div>
            <h2 className="text-sm font-semibold">Project &amp; Mine Setup</h2>
            <p className="text-[11px] text-[var(--text-muted)]">
              Active project: <strong>{currentSite?.name || 'None (Create one below)'}</strong>
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close Project Setup"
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
          {tab === 'site' && (
            <form onSubmit={handleCreateSite} className="space-y-3 max-w-xl">
              <div className="font-semibold text-[var(--text-secondary)]">Create New Mine Site</div>
              <div className="grid grid-cols-2 gap-3">
                <label className="block space-y-1">
                  <span className="text-[11px] text-[var(--text-secondary)]">Project / Mine Name</span>
                  <input
                    required
                    value={siteName}
                    onChange={(e) => setSiteName(e.target.value)}
                    placeholder="e.g. Ermelo North Colliery"
                    className="w-full rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2.5 py-1.5"
                  />
                </label>
                <label className="block space-y-1">
                  <span className="text-[11px] text-[var(--text-secondary)]">Timezone</span>
                  <input
                    value={timeZone}
                    onChange={(e) => setTimeZone(e.target.value)}
                    className="w-full rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2.5 py-1.5"
                  />
                </label>
                <label className="block space-y-1">
                  <span className="text-[11px] text-[var(--text-secondary)]">EPSG Code</span>
                  <input
                    type="number"
                    value={crsEpsg}
                    onChange={(e) => setCrsEpsg(e.target.value)}
                    className="w-full rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2.5 py-1.5 tabular-nums"
                  />
                </label>
                <label className="block space-y-1">
                  <span className="text-[11px] text-[var(--text-secondary)]">CRS Preset / Name</span>
                  <select
                    aria-label="CRS Preset"
                    value={crsName}
                    onChange={(e) => {
                      const val = e.target.value;
                      setCrsName(val);
                      const hit = crsList.find((c) => c.name === val);
                      if (hit?.epsg) setCrsEpsg(hit.epsg);
                    }}
                    className="w-full rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1.5"
                  >
                    <option value="WGS 84 / UTM zone 35S">WGS 84 / UTM zone 35S (32735)</option>
                    <option value="Hartebeesthoek94 / Lo29">Hartebeesthoek94 / Lo29 (2053)</option>
                    <option value="GDA94 / MGA zone 55">GDA94 / MGA zone 55 (28355)</option>
                    {crsList.map((c) => (
                      <option key={c.epsg} value={c.name}>
                        {c.name} ({c.epsg})
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              <button
                type="submit"
                disabled={busy}
                className="inline-flex items-center gap-1.5 rounded-md bg-[var(--accent-primary)] px-3 py-1.5 font-medium text-white hover:bg-[var(--accent-hover)] disabled:opacity-50"
              >
                <Plus className="h-3.5 w-3.5" /> Create Mine Site
              </button>
            </form>
          )}

          {tab === 'materials' && (
            <div className="space-y-3">
              <form onSubmit={handleAddMaterial} className="flex flex-wrap items-end gap-2">
                <label className="space-y-1">
                  <span className="block text-[11px] text-[var(--text-secondary)]">Material Name</span>
                  <input
                    required
                    value={matName}
                    onChange={(e) => setMatName(e.target.value)}
                    placeholder="e.g. Seam 4 Coal"
                    className="rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1"
                  />
                </label>
                <label className="space-y-1">
                  <span className="block text-[11px] text-[var(--text-secondary)]">Category</span>
                  <select
                    value={matCat}
                    onChange={(e) => setMatCat(e.target.value)}
                    className="rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1"
                  >
                    <option value="Coal">Coal</option>
                    <option value="Waste">Waste / Overburden</option>
                    <option value="Interburden">Interburden</option>
                    <option value="Reject">Reject</option>
                  </select>
                </label>
                <label className="space-y-1">
                  <span className="block text-[11px] text-[var(--text-secondary)]">In-situ RD (t/m³)</span>
                  <input
                    type="number"
                    step="0.01"
                    value={matDensity}
                    onChange={(e) => setMatDensity(e.target.value)}
                    className="w-24 rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1 tabular-nums"
                  />
                </label>
                <button
                  type="submit"
                  disabled={!currentSiteId}
                  className="inline-flex items-center gap-1 rounded bg-[var(--accent-primary)] px-2.5 py-1.5 font-medium text-white"
                >
                  <Plus className="h-3.5 w-3.5" /> Add
                </button>
              </form>
              <div className="rounded border border-[var(--border-hairline)] divide-y divide-[var(--border-hairline)]">
                {materials.map((m) => (
                  <div key={m.material_type_id} className="flex items-center justify-between px-3 py-1.5">
                    <span>
                      <strong>{m.name}</strong> · {m.category} · RD {m.default_density ?? '—'}
                    </span>
                    <button
                      type="button"
                      onClick={async () => {
                        await configAPI.deleteMaterialType(m.material_type_id);
                        loadRefs(currentSiteId);
                      }}
                      className="text-[var(--text-muted)] hover:text-[var(--status-err)]"
                      aria-label={`Delete ${m.name}`}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                ))}
                {materials.length === 0 && (
                  <div className="p-3 text-[var(--text-muted)]">No materials configured yet.</div>
                )}
              </div>
            </div>
          )}

          {tab === 'qualities' && (
            <div className="space-y-3">
              <form onSubmit={handleAddQuality} className="flex flex-wrap items-end gap-2">
                <label className="space-y-1">
                  <span className="block text-[11px] text-[var(--text-secondary)]">Field Code</span>
                  <input
                    required
                    value={qName}
                    onChange={(e) => setQName(e.target.value)}
                    placeholder="Ash_ADB"
                    className="rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1"
                  />
                </label>
                <label className="space-y-1">
                  <span className="block text-[11px] text-[var(--text-secondary)]">Units</span>
                  <input
                    value={qUnits}
                    onChange={(e) => setQUnits(e.target.value)}
                    className="w-20 rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1"
                  />
                </label>
                <label className="space-y-1">
                  <span className="block text-[11px] text-[var(--text-secondary)]">Basis</span>
                  <select
                    value={qBasis}
                    onChange={(e) => setQBasis(e.target.value)}
                    className="rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1"
                  >
                    <option value="ADB">ADB</option>
                    <option value="ARB">ARB</option>
                    <option value="DB">DB</option>
                    <option value="DAF">DAF</option>
                  </select>
                </label>
                <label className="space-y-1">
                  <span className="block text-[11px] text-[var(--text-secondary)]">Constraint</span>
                  <select
                    value={qDir}
                    onChange={(e) => setQDir(e.target.value)}
                    className="rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1"
                  >
                    <option value="Max">Max</option>
                    <option value="Min">Min</option>
                  </select>
                </label>
                <button
                  type="submit"
                  disabled={!currentSiteId}
                  className="inline-flex items-center gap-1 rounded bg-[var(--accent-primary)] px-2.5 py-1.5 font-medium text-white"
                >
                  <Plus className="h-3.5 w-3.5" /> Add
                </button>
              </form>
              <div className="rounded border border-[var(--border-hairline)] divide-y divide-[var(--border-hairline)]">
                {qualities.map((q) => (
                  <div key={q.quality_field_id} className="flex items-center justify-between px-3 py-1.5">
                    <span>
                      <strong>{q.name}</strong> ({q.units}, {q.basis}) · {q.constraint_direction_default}
                    </span>
                    <button
                      type="button"
                      onClick={async () => {
                        await configAPI.deleteQualityField(q.quality_field_id);
                        loadRefs(currentSiteId);
                      }}
                      className="text-[var(--text-muted)] hover:text-[var(--status-err)]"
                      aria-label={`Delete ${q.name}`}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                ))}
                {qualities.length === 0 && (
                  <div className="p-3 text-[var(--text-muted)]">No quality fields configured yet.</div>
                )}
              </div>
            </div>
          )}

          {tab === 'calendars' && (
            <div className="space-y-3">
              <form onSubmit={handleGenerateCalendar} className="flex flex-wrap items-end gap-2">
                <label className="space-y-1">
                  <span className="block text-[11px] text-[var(--text-secondary)]">Calendar Name</span>
                  <input
                    required
                    value={calName}
                    onChange={(e) => setCalName(e.target.value)}
                    className="rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1"
                  />
                </label>
                <label className="space-y-1">
                  <span className="block text-[11px] text-[var(--text-secondary)]">Start Date</span>
                  <input
                    type="date"
                    value={calStart}
                    onChange={(e) => setCalStart(e.target.value)}
                    className="rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1"
                  />
                </label>
                <label className="space-y-1">
                  <span className="block text-[11px] text-[var(--text-secondary)]">Granularity</span>
                  <select
                    value={calGranularity}
                    onChange={(e) => setCalGranularity(e.target.value)}
                    className="rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1"
                  >
                    <option value="Shift">Shift (12h)</option>
                    <option value="Day">Day (24h)</option>
                    <option value="Week">Week</option>
                    <option value="Month">Month</option>
                  </select>
                </label>
                <label className="space-y-1">
                  <span className="block text-[11px] text-[var(--text-secondary)]">Periods</span>
                  <input
                    type="number"
                    value={calPeriods}
                    onChange={(e) => setCalPeriods(e.target.value)}
                    className="w-20 rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1 tabular-nums"
                  />
                </label>
                <label className="space-y-1">
                  <span className="block text-[11px] text-[var(--text-secondary)]">Shift Hrs</span>
                  <input
                    type="number"
                    step="0.5"
                    value={calHours}
                    onChange={(e) => setCalHours(e.target.value)}
                    className="w-16 rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1 tabular-nums"
                  />
                </label>
                <button
                  type="submit"
                  disabled={!currentSiteId || busy}
                  className="inline-flex items-center gap-1 rounded bg-[var(--accent-primary)] px-2.5 py-1.5 font-medium text-white"
                >
                  <Plus className="h-3.5 w-3.5" /> Generate Periods
                </button>
              </form>
              <div className="rounded border border-[var(--border-hairline)] divide-y divide-[var(--border-hairline)]">
                {calendars.map((c) => (
                  <div key={c.calendar_id} className="px-3 py-1.5">
                    <strong>{c.name}</strong> · {c.period_granularity_type} ({c.default_period_hours}h)
                  </div>
                ))}
                {calendars.length === 0 && (
                  <div className="p-3 text-[var(--text-muted)]">No calendars generated yet.</div>
                )}
              </div>
            </div>
          )}

          {tab === 'fleets' && (
            <div className="space-y-3">
              <form onSubmit={handleAddFleet} className="flex flex-wrap items-end gap-2">
                <label className="space-y-1">
                  <span className="block text-[11px] text-[var(--text-secondary)]">Fleet Name</span>
                  <input
                    required
                    value={fleetName}
                    onChange={(e) => setFleetName(e.target.value)}
                    placeholder="EX-2500 Primary Shovel"
                    className="rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1"
                  />
                </label>
                <label className="space-y-1">
                  <span className="block text-[11px] text-[var(--text-secondary)]">Type</span>
                  <select
                    value={fleetType}
                    onChange={(e) => setFleetType(e.target.value)}
                    className="rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1"
                  >
                    <option value="Excavator">Excavator</option>
                    <option value="TruckFleet">TruckFleet</option>
                    <option value="Loader">Loader</option>
                    <option value="Drill">Drill Rig</option>
                    <option value="Dozer">Dozer</option>
                  </select>
                </label>
                <label className="space-y-1">
                  <span className="block text-[11px] text-[var(--text-secondary)]">Rate</span>
                  <input
                    type="number"
                    value={fleetRate}
                    onChange={(e) => setFleetRate(e.target.value)}
                    className="w-20 rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1 tabular-nums"
                  />
                </label>
                <label className="space-y-1">
                  <span className="block text-[11px] text-[var(--text-secondary)]">Units</span>
                  <input
                    value={fleetRateUnit}
                    onChange={(e) => setFleetRateUnit(e.target.value)}
                    className="w-16 rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1"
                  />
                </label>
                <label className="space-y-1">
                  <span className="block text-[11px] text-[var(--text-secondary)]">$/hr</span>
                  <input
                    type="number"
                    value={fleetCostHr}
                    onChange={(e) => setFleetCostHr(e.target.value)}
                    className="w-20 rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1 tabular-nums"
                  />
                </label>
                <button
                  type="submit"
                  disabled={!currentSiteId}
                  className="inline-flex items-center gap-1 rounded bg-[var(--accent-primary)] px-2.5 py-1.5 font-medium text-white"
                >
                  <Plus className="h-3.5 w-3.5" /> Add Fleet
                </button>
              </form>
              <div className="rounded border border-[var(--border-hairline)] divide-y divide-[var(--border-hairline)]">
                {fleets.map((f) => (
                  <div key={f.resource_id} className="flex items-center justify-between px-3 py-1.5">
                    <span>
                      <strong>{f.name}</strong> · {f.resource_type} · {f.base_rate} {f.base_rate_units} · ${f.cost_per_hour}/h
                    </span>
                    <button
                      type="button"
                      onClick={async () => {
                        await resourcesAPI.remove(f.resource_id);
                        loadRefs(currentSiteId);
                      }}
                      className="text-[var(--text-muted)] hover:text-[var(--status-err)]"
                      aria-label={`Delete ${f.name}`}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                ))}
                {fleets.length === 0 && (
                  <div className="p-3 text-[var(--text-muted)]">No equipment fleets added yet.</div>
                )}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
