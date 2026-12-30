import React, { useEffect, useRef, useState } from 'react';
import { Building2, Calendar, Layers, Plus, Scissors, Settings2, Star, Trash2, Truck, X } from 'lucide-react';
import { calendarAPI, configAPI, crsAPI, resourcesAPI } from '../../../services/api';
import { useSite } from '../../../context/SiteContext';
import { useToast } from '../../../context/ToastContext';
import { useWorkspaceStore } from '../../../store/workspaceStore';
import { COMMODITY_TERMINOLOGY_DEFAULTS, useCommodityTerminology } from '../../../hooks/useCommodityTerminology';

const TABS = [
  { id: 'site', label: 'Site & CRS', icon: Building2 },
  { id: 'materials', label: 'Materials', icon: Layers },
  { id: 'qualities', label: 'Quality Fields', icon: Settings2 },
  { id: 'calendars', label: 'Calendars', icon: Calendar },
  { id: 'fleets', label: 'Equipment Fleets', icon: Truck },
];

export default function ProjectSetupModal({ isOpen, onClose }) {
  const { currentSiteId, currentSite, selectSite, reloadSites } = useSite();
  const terminology = useCommodityTerminology();
  const { showToast } = useToast();
  const bumpSceneRevision = useWorkspaceStore((s) => s.bumpSceneRevision);

  const [tab, setTab] = useState('site');
  const [busy, setBusy] = useState(false);
  const calLoadAbortRef = useRef(null);
  const calLoadSeqRef = useRef(0);

  useEffect(() => {
    return () => {
      calLoadAbortRef.current?.abort();
    };
  }, []);

  // Site & CRS
  const [siteName, setSiteName] = useState('');
  const [crsEpsg, setCrsEpsg] = useState(32735);
  const [crsName, setCrsName] = useState('WGS 84 / UTM zone 35S');
  const [timeZone, setTimeZone] = useState('Africa/Johannesburg');
  const [crsList, setCrsList] = useState([]);
  const [commodityProfile, setCommodityProfile] = useState('coal');
  const [commodityProfiles, setCommodityProfiles] = useState([]);
  const [seedDefaultQualities, setSeedDefaultQualities] = useState(true);
  const [showTermOverrides, setShowTermOverrides] = useState(false);
  const [overrideOreLabel, setOverrideOreLabel] = useState('');
  const [overrideUnitLabel, setOverrideUnitLabel] = useState('');
  const [overridePlantLabel, setOverridePlantLabel] = useState('');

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
  const [qFieldType, setQFieldType] = useState('base');
  const [qFormula, setQFormula] = useState('');
  const [qIsKeyGrade, setQIsKeyGrade] = useState(false);
  const [qPrecision, setQPrecision] = useState('2');

  const [calendars, setCalendars] = useState([]);
  const [calName, setCalName] = useState('Main Production Calendar');
  const [calStart, setCalStart] = useState(() => new Date().toISOString().slice(0, 10));
  const [calPeriods, setCalPeriods] = useState('14');
  const [calGranularity, setCalGranularity] = useState('Shift');
  const [calHours, setCalHours] = useState('12');
  const [calShiftsPerDay, setCalShiftsPerDay] = useState('2');
  const [calFyStartMonth, setCalFyStartMonth] = useState('1');
  const [calWeekStartDay, setCalWeekStartDay] = useState('0');
  const [calTimezone, setCalTimezone] = useState(() => currentSite?.time_zone || 'UTC');
  const [calWorkDays, setCalWorkDays] = useState([0, 1, 2, 3, 4, 5, 6]);

  useEffect(() => {
    if (currentSite?.time_zone) {
      setCalTimezone(currentSite.time_zone);
    }
  }, [currentSite?.site_id, currentSite?.time_zone]);
  const [calCustomUnit, setCalCustomUnit] = useState('days');
  const [calCustomValue, setCalCustomValue] = useState('10');
  const [calIsDefault, setCalIsDefault] = useState(false);
  const [calSegments, setCalSegments] = useState([
    { granularity: 'Shift', num_periods: 4, shift_hours: 12 },
    { granularity: 'Week', num_periods: 4 },
    { granularity: 'Month', num_periods: 6 },
    { granularity: 'Quarter', num_periods: 4 },
    { granularity: 'Year', num_periods: 5 },
  ]);
  const [expandedCalId, setExpandedCalId] = useState(null);
  const [editCalTz, setEditCalTz] = useState('UTC');
  const [editCalWeekStart, setEditCalWeekStart] = useState('0');
  const [editCalFyMonth, setEditCalFyMonth] = useState('1');
  const [calPeriodRows, setCalPeriodRows] = useState([]);
  const [selectedPeriodIds, setSelectedPeriodIds] = useState([]);
  const [splitTarget, setSplitTarget] = useState('Quarter');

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
    if (typeof configAPI.getCommodityProfiles === 'function') {
      configAPI
        .getCommodityProfiles()
        .then((res) => setCommodityProfiles(Array.isArray(res?.profiles) ? res.profiles : []))
        .catch(() => {});
    }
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
      const overrides = {};
      if (overrideOreLabel.trim()) overrides.ore_label = overrideOreLabel.trim();
      if (overrideUnitLabel.trim()) overrides.unit_label = overrideUnitLabel.trim();
      if (overridePlantLabel.trim()) overrides.plant_label = overridePlantLabel.trim();
      const payload = {
        name: siteName.trim(),
        crs_epsg: Number(crsEpsg) || 32735,
        crs_name: crsName.trim() || `EPSG:${crsEpsg}`,
        time_zone: timeZone.trim() || 'UTC',
        unit_system: 'Metric',
        commodity_profile: commodityProfile,
        seed_default_qualities: seedDefaultQualities,
        ...(Object.keys(overrides).length > 0 ? { terminology_overrides: overrides } : {}),
      };
      const created = await configAPI.createSite(payload);
      setSiteName('');
      setOverrideOreLabel('');
      setOverrideUnitLabel('');
      setOverridePlantLabel('');
      await reloadSites();
      selectSite(created.site_id);
      await loadRefs(created.site_id);
      bumpSceneRevision();
      showToast(`Created mine project "${created.name}" (${commodityProfile})`, 'success');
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
        field_type: qFieldType,
        formula_expression: qFieldType === 'derived' ? qFormula.trim() : null,
        is_key_grade: qIsKeyGrade,
        display_precision: Number.isFinite(Number(qPrecision)) ? Number(qPrecision) : 2,
      });
      setQName('');
      setQFormula('');
      setQFieldType('base');
      setQIsKeyGrade(false);
      await loadRefs(currentSiteId);
      showToast('Quality field added', 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Failed to add quality field', 'error');
    }
  };

  const handleSeedProfileQualities = async () => {
    if (!currentSiteId || typeof configAPI.seedProfileQualityFields !== 'function') return;
    setBusy(true);
    try {
      const res = await configAPI.seedProfileQualityFields(currentSiteId);
      await loadRefs(currentSiteId);
      const count = res?.fields_created?.length || 0;
      showToast(
        count > 0
          ? `Seeded ${count} ${terminology.ore_label} quality fields`
          : 'All preset quality fields are already present',
        'success'
      );
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Failed to seed preset fields', 'error');
    } finally {
      setBusy(false);
    }
  };

  const loadCalPeriods = async (calendarId) => {
    calLoadAbortRef.current?.abort();
    const controller = new AbortController();
    calLoadAbortRef.current = controller;
    const seq = ++calLoadSeqRef.current;
    try {
      const rows = await calendarAPI.getPeriods(calendarId, { signal: controller.signal });
      if (seq !== calLoadSeqRef.current) return;
      setCalPeriodRows(Array.isArray(rows) ? rows : []);
      setSelectedPeriodIds([]);
    } catch (err) {
      if (err?.name === 'AbortError' || err?.name === 'CanceledError' || err?.code === 'ERR_CANCELED') {
        return;
      }
      if (seq !== calLoadSeqRef.current) return;
      setCalPeriodRows([]);
      showToast(err?.response?.data?.detail || 'Failed to load calendar periods', 'error');
    }
  };

  const handleGenerateCalendar = async (e) => {
    e.preventDefault();
    if (!currentSiteId || !calName.trim()) return;
    setBusy(true);
    try {
      const payload = {
        site_id: currentSiteId,
        name: calName.trim(),
        start_date: calStart,
        num_periods: Number(calPeriods) || 14,
        granularity: calGranularity,
        shift_hours: Number(calHours) || 12,
        shifts_per_day: Number(calShiftsPerDay) || 2,
        fiscal_year_start_month: Number(calFyStartMonth) || 1,
        week_start_day: Number(calWeekStartDay) || 0,
        timezone: calTimezone || currentSite?.time_zone || 'UTC',
        working_days_of_week: calWorkDays,
        is_default: calIsDefault,
      };
      if (calGranularity === 'Custom') {
        const val = Number(calCustomValue) || 1;
        if (calCustomUnit === 'hours') payload.custom_hours = val;
        else if (calCustomUnit === 'months') payload.custom_months = Math.max(1, Math.round(val));
        else payload.custom_days = Math.max(1, Math.round(val));
      } else if (calGranularity === 'Hybrid') {
        payload.segments = calSegments.map((s) => ({
          granularity: s.granularity,
          num_periods: Math.max(1, Number(s.num_periods) || 1),
          shift_hours: Number(s.shift_hours) || 12,
        }));
      }
      const res = await calendarAPI.generateCalendar(payload);
      await loadRefs(currentSiteId);
      setExpandedCalId(res.calendar_id);
      await loadCalPeriods(res.calendar_id);
      bumpSceneRevision();
      showToast(`Generated ${res.periods_created} ${calGranularity} periods (${res.total_duration_hours}h)`, 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Calendar generation failed', 'error');
    } finally {
      setBusy(false);
    }
  };

  const applyCalendarPreset = (preset) => {
    if (preset === 'shifts14') {
      setCalName('Short-Term 14d Shifts');
      setCalGranularity('Shift');
      setCalPeriods('28');
      setCalHours('12');
      setCalShiftsPerDay('2');
    } else if (preset === 'monthly12') {
      setCalName('12-Month Budget Calendar');
      setCalGranularity('Month');
      setCalPeriods('12');
    } else if (preset === 'quarterly5y') {
      setCalName('5-Year Quarterly Plan');
      setCalGranularity('Quarter');
      setCalPeriods('20');
    } else if (preset === 'hybridLom') {
      setCalName('10Y LOM Hybrid Calendar');
      setCalGranularity('Hybrid');
      setCalSegments([
        { granularity: 'Shift', num_periods: 4, shift_hours: 12 },
        { granularity: 'Week', num_periods: 4 },
        { granularity: 'Month', num_periods: 11 },
        { granularity: 'Quarter', num_periods: 12 },
        { granularity: 'Year', num_periods: 6 },
      ]);
    }
  };

  const handleSetDefaultCalendar = async (calendarId) => {
    try {
      await calendarAPI.updateCalendar(calendarId, { is_default: true });
      await loadRefs(currentSiteId);
      showToast('Default calendar updated', 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Failed to set default calendar', 'error');
    }
  };

  const handleSaveCalendarSettings = async (calendarId) => {
    setBusy(true);
    try {
      await calendarAPI.updateCalendar(calendarId, {
        timezone: (editCalTz || 'UTC').trim(),
        week_start_day: Number(editCalWeekStart) || 0,
        fiscal_year_start_month: Number(editCalFyMonth) || 1,
      });
      await loadRefs(currentSiteId);
      await loadCalPeriods(calendarId);
      bumpSceneRevision();
      showToast('Calendar settings updated & periods recomputed', 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Failed to update calendar settings', 'error');
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteCalendar = async (cal) => {
    const calendarId = typeof cal === 'string' ? cal : cal?.calendar_id;
    const calLabel = typeof cal === 'object' && cal?.name ? `'${cal.name}'` : 'this calendar';
    const isDefault = typeof cal === 'object' && Boolean(cal?.is_default);
    const promptMsg = isDefault
      ? `Delete DEFAULT calendar ${calLabel}? Downstream optimizers will fall back to the oldest remaining calendar.`
      : `Delete calendar ${calLabel} and all of its periods?`;
    if (typeof window !== 'undefined' && !window.confirm(promptMsg)) {
      return;
    }
    try {
      await calendarAPI.deleteCalendar(calendarId);
      if (expandedCalId === calendarId) {
        setExpandedCalId(null);
        setCalPeriodRows([]);
      }
      await loadRefs(currentSiteId);
      showToast('Calendar deleted', 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Cannot delete calendar', 'error');
    }
  };

  const handleTogglePeriodFlag = async (period, field) => {
    try {
      await calendarAPI.updatePeriod(period.period_id, { [field]: !period[field] });
      await loadCalPeriods(period.calendar_id);
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Failed to update period', 'error');
    }
  };

  const handleSplitPeriod = async (calendarId, periodId) => {
    try {
      await calendarAPI.splitPeriod(calendarId, periodId, { target_granularity: splitTarget });
      await loadCalPeriods(calendarId);
      showToast(`Split period into ${splitTarget}`, 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Split failed', 'error');
    }
  };

  const handleMergeSelected = async (calendarId) => {
    if (selectedPeriodIds.length < 2) return;
    try {
      await calendarAPI.mergePeriods(calendarId, { period_ids: selectedPeriodIds });
      await loadCalPeriods(calendarId);
      showToast('Merged selected periods', 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Merge failed', 'error');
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
                <label className="block space-y-1 col-span-2">
                  <span className="text-[11px] text-[var(--text-secondary)]">Commodity Profile (Stratified Deposit)</span>
                  <select
                    aria-label="Commodity Profile"
                    value={commodityProfile}
                    onChange={(e) => setCommodityProfile(e.target.value)}
                    className="w-full rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1.5"
                  >
                    {(commodityProfiles.length > 0
                      ? commodityProfiles.map((p) => ({ id: p.id, label: p.label }))
                      : Object.values(COMMODITY_TERMINOLOGY_DEFAULTS).map((p) => ({
                          id: p.commodity_profile,
                          label: p.profile_label,
                        }))
                    ).map((opt) => (
                      <option key={opt.id} value={opt.id}>
                        {opt.label}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              {(() => {
                const live =
                  commodityProfiles.find((p) => p.id === commodityProfile)?.terminology ||
                  COMMODITY_TERMINOLOGY_DEFAULTS[commodityProfile] ||
                  COMMODITY_TERMINOLOGY_DEFAULTS.coal;
                return (
                  <div className="rounded border border-[var(--border-hairline)] bg-[var(--surface-0)]/70 p-2.5 text-[11px] space-y-2">
                    <div className="flex flex-wrap gap-x-4 gap-y-1 text-[var(--text-secondary)]">
                      <span>Ore: <strong className="text-[var(--text-primary)]">{overrideOreLabel.trim() || live.ore_label}</strong></span>
                      <span>Unit: <strong className="text-[var(--text-primary)]">{overrideUnitLabel.trim() || live.unit_label}</strong></span>
                      <span>Plant: <strong className="text-[var(--text-primary)]">{overridePlantLabel.trim() || live.plant_label}</strong></span>
                      <span>Key Grade: <strong className="text-[var(--text-primary)]">{live.key_grade_label}</strong></span>
                      <span>Standard: <strong className="text-[var(--text-primary)]">{live.reporting_standard}</strong></span>
                    </div>
                    <div className="flex items-center justify-between">
                      <label className="inline-flex items-center gap-1.5 cursor-pointer">
                        <input
                          type="checkbox"
                          checked={seedDefaultQualities}
                          onChange={(e) => setSeedDefaultQualities(e.target.checked)}
                        />
                        <span>Seed default materials &amp; base/derived quality fields</span>
                      </label>
                      <button
                        type="button"
                        onClick={() => setShowTermOverrides((v) => !v)}
                        className="text-[11px] text-[var(--accent-primary)] hover:underline"
                      >
                        {showTermOverrides ? 'Hide custom wording' : 'Customize wording'}
                      </button>
                    </div>
                    {showTermOverrides && (
                      <div className="grid grid-cols-3 gap-2 pt-1">
                        <input
                          aria-label="Custom Ore Label"
                          value={overrideOreLabel}
                          onChange={(e) => setOverrideOreLabel(e.target.value)}
                          placeholder={`Ore (${live.ore_label})`}
                          className="rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1"
                        />
                        <input
                          aria-label="Custom Unit Label"
                          value={overrideUnitLabel}
                          onChange={(e) => setOverrideUnitLabel(e.target.value)}
                          placeholder={`Unit (${live.unit_label})`}
                          className="rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1"
                        />
                        <input
                          aria-label="Custom Plant Label"
                          value={overridePlantLabel}
                          onChange={(e) => setOverridePlantLabel(e.target.value)}
                          placeholder={`Plant (${live.plant_label})`}
                          className="rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1"
                        />
                      </div>
                    )}
                  </div>
                );
              })()}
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
              <div className="flex items-center justify-between text-[11px] text-[var(--text-secondary)]">
                <span>
                  Profile: <strong>{terminology.profile_label}</strong> · Key Grade: <strong>{terminology.key_grade_label}</strong>
                </span>
                <button
                  type="button"
                  disabled={!currentSiteId || busy}
                  onClick={handleSeedProfileQualities}
                  className="rounded border border-[var(--border-strong)] px-2 py-1 hover:bg-[var(--surface-2)] disabled:opacity-50"
                >
                  Seed Preset Fields
                </button>
              </div>
              <form onSubmit={handleAddQuality} className="space-y-2 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)]/50 p-2">
                <div className="flex flex-wrap items-end gap-2">
                  <label className="space-y-1">
                    <span className="block text-[11px] text-[var(--text-secondary)]">Field Code</span>
                    <input
                      required
                      value={qName}
                      onChange={(e) => setQName(e.target.value)}
                      placeholder={terminology.isCoal ? 'Ash_ADB' : 'Cr_Fe_Ratio'}
                      className="rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1"
                    />
                  </label>
                  <label className="space-y-1">
                    <span className="block text-[11px] text-[var(--text-secondary)]">Type</span>
                    <select
                      aria-label="Field Type"
                      value={qFieldType}
                      onChange={(e) => setQFieldType(e.target.value)}
                      className="rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1"
                    >
                      <option value="base">Base Assay</option>
                      <option value="derived">Derived Formula</option>
                    </select>
                  </label>
                  <label className="space-y-1">
                    <span className="block text-[11px] text-[var(--text-secondary)]">Units</span>
                    <input
                      value={qUnits}
                      onChange={(e) => setQUnits(e.target.value)}
                      className="w-16 rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1"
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
                      <option value="Target">Target</option>
                    </select>
                  </label>
                  <label className="space-y-1">
                    <span className="block text-[11px] text-[var(--text-secondary)]">Decimals</span>
                    <input
                      type="number"
                      min="0"
                      max="6"
                      value={qPrecision}
                      onChange={(e) => setQPrecision(e.target.value)}
                      className="w-14 rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1"
                    />
                  </label>
                  <label className="inline-flex items-center gap-1 pb-1 text-[11px] cursor-pointer">
                    <input
                      type="checkbox"
                      checked={qIsKeyGrade}
                      onChange={(e) => setQIsKeyGrade(e.target.checked)}
                    />
                    Key Grade
                  </label>
                  <button
                    type="submit"
                    disabled={!currentSiteId}
                    className="inline-flex items-center gap-1 rounded bg-[var(--accent-primary)] px-2.5 py-1.5 font-medium text-white"
                  >
                    <Plus className="h-3.5 w-3.5" /> Add
                  </button>
                </div>
                {qFieldType === 'derived' && (
                  <label className="block space-y-1">
                    <span className="block text-[11px] text-[var(--text-secondary)]">
                      Formula Expression (evaluated post-blend, e.g. <code>(Cr2O3 * 0.6842) / (FeO * 0.7773)</code> or <code>SiO2 / (Al2O3 + Fe2O3)</code>)
                    </span>
                    <input
                      required
                      aria-label="Formula Expression"
                      value={qFormula}
                      onChange={(e) => setQFormula(e.target.value)}
                      placeholder="Mn / Fe"
                      className="w-full rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1 font-mono"
                    />
                  </label>
                )}
              </form>
              <div className="rounded border border-[var(--border-hairline)] divide-y divide-[var(--border-hairline)]">
                {qualities.map((q) => (
                  <div key={q.quality_field_id} className="flex items-center justify-between px-3 py-1.5 gap-2">
                    <span>
                      <strong>{q.name}</strong>{' '}
                      {q.is_key_grade && (
                        <span className="rounded bg-[var(--accent-primary)]/15 px-1.5 py-0.5 text-[10px] font-semibold text-[var(--accent-primary)]">
                          KEY
                        </span>
                      )}{' '}
                      {q.field_type === 'derived' && (
                        <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-mono text-amber-400">
                          = {q.formula_expression}
                        </span>
                      )}{' '}
                      ({q.units}, {q.basis}) · {q.constraint_direction_default || 'Info'}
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
              <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                <span className="text-[var(--text-muted)] mr-1">Presets:</span>
                <button type="button" onClick={() => applyCalendarPreset('shifts14')} className="rounded border border-[var(--border-hairline)] px-2 py-0.5 hover:bg-[var(--surface-1)]">14d Shifts</button>
                <button type="button" onClick={() => applyCalendarPreset('monthly12')} className="rounded border border-[var(--border-hairline)] px-2 py-0.5 hover:bg-[var(--surface-1)]">12M Monthly</button>
                <button type="button" onClick={() => applyCalendarPreset('quarterly5y')} className="rounded border border-[var(--border-hairline)] px-2 py-0.5 hover:bg-[var(--surface-1)]">5Y Quarterly</button>
                <button type="button" onClick={() => applyCalendarPreset('hybridLom')} className="rounded border border-[var(--border-hairline)] px-2 py-0.5 hover:bg-[var(--surface-1)]">10Y LOM Hybrid</button>
              </div>
              <form onSubmit={handleGenerateCalendar} className="space-y-2 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)]/50 p-2.5">
                <div className="flex flex-wrap items-end gap-2">
                  <label className="space-y-1">
                    <span className="block text-[11px] text-[var(--text-secondary)]">Calendar Name</span>
                    <input required value={calName} onChange={(e) => setCalName(e.target.value)} className="rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1" />
                  </label>
                  <label className="space-y-1">
                    <span className="block text-[11px] text-[var(--text-secondary)]">Start Date</span>
                    <input type="date" value={calStart} onChange={(e) => setCalStart(e.target.value)} className="rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1" />
                  </label>
                  <label className="space-y-1">
                    <span className="block text-[11px] text-[var(--text-secondary)]">Granularity</span>
                    <select value={calGranularity} onChange={(e) => setCalGranularity(e.target.value)} className="rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1">
                      <option value="Shift">Shift</option>
                      <option value="Day">Daily</option>
                      <option value="Week">Weekly</option>
                      <option value="Fortnight">Fortnightly (14d)</option>
                      <option value="Month">Monthly (Exact)</option>
                      <option value="Quarter">Quarterly</option>
                      <option value="SemiAnnual">Semi-Annual</option>
                      <option value="Year">Yearly</option>
                      <option value="Custom">Custom Interval</option>
                      <option value="Hybrid">Hybrid Multi-Res</option>
                    </select>
                  </label>
                  <label className="space-y-1">
                    <span className="block text-[11px] text-[var(--text-secondary)]">Timezone (IANA)</span>
                    <input
                      aria-label="Calendar timezone"
                      value={calTimezone}
                      onChange={(e) => setCalTimezone(e.target.value)}
                      placeholder="Africa/Johannesburg"
                      className="w-40 rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1"
                    />
                  </label>
                  {calGranularity !== 'Hybrid' && (
                    <label className="space-y-1">
                      <span className="block text-[11px] text-[var(--text-secondary)]">Periods</span>
                      <input type="number" min={1} max={1095} value={calPeriods} onChange={(e) => setCalPeriods(e.target.value)} className="w-20 rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1 tabular-nums" />
                    </label>
                  )}
                  {calGranularity === 'Shift' && (
                    <>
                      <label className="space-y-1">
                        <span className="block text-[11px] text-[var(--text-secondary)]">Shift Hrs</span>
                        <input type="number" step="0.5" value={calHours} onChange={(e) => setCalHours(e.target.value)} className="w-16 rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1 tabular-nums" />
                      </label>
                      <label className="space-y-1">
                        <span className="block text-[11px] text-[var(--text-secondary)]">Shifts/Day</span>
                        <select value={calShiftsPerDay} onChange={(e) => setCalShiftsPerDay(e.target.value)} className="rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1">
                          <option value="1">1</option>
                          <option value="2">2</option>
                          <option value="3">3</option>
                          <option value="4">4</option>
                        </select>
                      </label>
                    </>
                  )}
                  {calGranularity === 'Custom' && (
                    <div className="flex items-end gap-1">
                      <label className="space-y-1">
                        <span className="block text-[11px] text-[var(--text-secondary)]">Every</span>
                        <input type="number" min={1} value={calCustomValue} onChange={(e) => setCalCustomValue(e.target.value)} className="w-16 rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1 tabular-nums" />
                      </label>
                      <select value={calCustomUnit} onChange={(e) => setCalCustomUnit(e.target.value)} className="rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-1">
                        <option value="hours">Hours</option>
                        <option value="days">Days</option>
                        <option value="months">Months</option>
                      </select>
                    </div>
                  )}
                </div>
                <div className="flex flex-wrap items-center gap-3 text-[11px]">
                  <label className="flex items-center gap-1">
                    <span className="text-[var(--text-secondary)]">FY Start Month:</span>
                    <select value={calFyStartMonth} onChange={(e) => setCalFyStartMonth(e.target.value)} className="rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1 py-0.5">
                      {['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'].map((m, idx) => (
                        <option key={m} value={String(idx + 1)}>{m}</option>
                      ))}
                    </select>
                  </label>
                  <label className="flex items-center gap-1">
                    <span className="text-[var(--text-secondary)]">Week Start:</span>
                    <select value={calWeekStartDay} onChange={(e) => setCalWeekStartDay(e.target.value)} className="rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1 py-0.5">
                      {['Mon','Tue','Wed','Thu','Fri','Sat','Sun'].map((d, idx) => (
                        <option key={d} value={String(idx)}>{d}</option>
                      ))}
                    </select>
                  </label>
                  <div className="flex items-center gap-1">
                    <span className="text-[var(--text-secondary)]">Working:</span>
                    {['M','T','W','T','F','S','S'].map((d, idx) => {
                      const active = calWorkDays.includes(idx);
                      return (
                        <button
                          key={`${d}-${idx}`}
                          type="button"
                          onClick={() => setCalWorkDays((prev) => prev.includes(idx) ? prev.filter((x) => x !== idx) : [...prev, idx].sort())}
                          className={`h-5 w-5 rounded text-[10px] font-medium ${active ? 'bg-[var(--accent-primary)] text-white' : 'border border-[var(--border-hairline)] text-[var(--text-muted)]'}`}
                        >
                          {d}
                        </button>
                      );
                    })}
                  </div>
                  <label className="flex items-center gap-1 cursor-pointer">
                    <input type="checkbox" checked={calIsDefault} onChange={(e) => setCalIsDefault(e.target.checked)} />
                    <span>Set as default</span>
                  </label>
                </div>
                {calGranularity === 'Hybrid' && (
                  <div className="space-y-1.5 rounded border border-dashed border-[var(--border-hairline)] p-2">
                    <div className="flex items-center justify-between text-[11px] font-medium">
                      <span>Hybrid Multi-Resolution Segments</span>
                      <button type="button" onClick={() => setCalSegments((prev) => [...prev, { granularity: 'Year', num_periods: 1 }])} className="text-[var(--accent-primary)] hover:underline">+ Add Segment</button>
                    </div>
                    {calSegments.map((seg, idx) => (
                      <div key={idx} className="flex items-center gap-2 text-[11px]">
                        <select
                          value={seg.granularity}
                          onChange={(e) => setCalSegments((prev) => prev.map((s, i) => i === idx ? { ...s, granularity: e.target.value } : s))}
                          className="rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1.5 py-0.5"
                        >
                          {['Shift','Day','Week','Fortnight','Month','Quarter','SemiAnnual','Year'].map((g) => (
                            <option key={g} value={g}>{g}</option>
                          ))}
                        </select>
                        <span>×</span>
                        <input
                          type="number"
                          min={1}
                          value={seg.num_periods}
                          onChange={(e) => setCalSegments((prev) => prev.map((s, i) => i === idx ? { ...s, num_periods: Number(e.target.value) } : s))}
                          className="w-16 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1.5 py-0.5 tabular-nums"
                        />
                        {calSegments.length > 1 && (
                          <button type="button" onClick={() => setCalSegments((prev) => prev.filter((_, i) => i !== idx))} className="text-red-400 hover:text-red-300">
                            <Trash2 className="h-3 w-3" />
                          </button>
                        )}
                      </div>
                    ))}
                  </div>
                )}
                <button type="submit" disabled={!currentSiteId || busy} className="inline-flex items-center gap-1 rounded bg-[var(--accent-primary)] px-2.5 py-1.5 font-medium text-white">
                  <Plus className="h-3.5 w-3.5" /> Generate Calendar
                </button>
              </form>
              <div className="rounded border border-[var(--border-hairline)] divide-y divide-[var(--border-hairline)]">
                {calendars.map((c) => {
                  const isExp = expandedCalId === c.calendar_id;
                  return (
                    <div key={c.calendar_id} className="px-3 py-1.5 text-[11px]">
                      <div className="flex items-center justify-between gap-2">
                        <button
                          type="button"
                          onClick={() => {
                            if (isExp) {
                              setExpandedCalId(null);
                            } else {
                              setExpandedCalId(c.calendar_id);
                              setEditCalTz(c.timezone || 'UTC');
                              setEditCalWeekStart(String(c.week_start_day ?? 0));
                              setEditCalFyMonth(String(c.fiscal_year_start_month ?? 1));
                              loadCalPeriods(c.calendar_id);
                            }
                          }}
                          className="text-left hover:underline"
                        >
                          <strong>{c.name}</strong> · {c.period_granularity_type} ({c.default_period_hours}h avg)
                          <span className="ml-1.5 rounded bg-[var(--surface-1)] px-1.5 py-0.5 text-[10px] text-[var(--text-secondary)]">
                            {c.timezone || 'UTC'}
                          </span>
                          {c.is_default && <span className="ml-1.5 rounded bg-[var(--accent-primary)]/20 px-1.5 py-0.5 text-[10px] text-[var(--accent-primary)]">Default</span>}
                        </button>
                        <div className="flex items-center gap-1">
                          {!c.is_default && (
                            <button type="button" title="Set Default" onClick={() => handleSetDefaultCalendar(c.calendar_id)} className="rounded p-1 hover:bg-[var(--surface-1)]">
                              <Star className="h-3.5 w-3.5 text-[var(--text-muted)]" />
                            </button>
                          )}
                          <button type="button" title="Delete Calendar" onClick={() => handleDeleteCalendar(c)} className="rounded p-1 text-red-400 hover:bg-[var(--surface-1)]">
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </div>
                      {isExp && (
                        <div className="mt-2 space-y-1.5 border-t border-[var(--border-hairline)] pt-2">
                          <div className="flex flex-wrap items-center gap-2 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)]/40 px-2 py-1.5 text-[10px]">
                            <label className="flex items-center gap-1">
                              <span className="text-[var(--text-secondary)]">Timezone:</span>
                              <input
                                aria-label="Edit calendar timezone"
                                value={editCalTz}
                                onChange={(e) => setEditCalTz(e.target.value)}
                                placeholder="Africa/Johannesburg"
                                className="w-36 rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-1.5 py-0.5"
                              />
                            </label>
                            <label className="flex items-center gap-1">
                              <span className="text-[var(--text-secondary)]">Week Start:</span>
                              <select
                                aria-label="Edit calendar week start"
                                value={editCalWeekStart}
                                onChange={(e) => setEditCalWeekStart(e.target.value)}
                                className="rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1 py-0.5"
                              >
                                {['Mon','Tue','Wed','Thu','Fri','Sat','Sun'].map((d, idx) => (
                                  <option key={d} value={String(idx)}>{d}</option>
                                ))}
                              </select>
                            </label>
                            <label className="flex items-center gap-1">
                              <span className="text-[var(--text-secondary)]">FY Start:</span>
                              <select
                                aria-label="Edit calendar fiscal year start"
                                value={editCalFyMonth}
                                onChange={(e) => setEditCalFyMonth(e.target.value)}
                                className="rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1 py-0.5"
                              >
                                {['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'].map((m, idx) => (
                                  <option key={m} value={String(idx + 1)}>{m}</option>
                                ))}
                              </select>
                            </label>
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => handleSaveCalendarSettings(c.calendar_id)}
                              className="rounded bg-[var(--accent-primary)] px-2 py-0.5 font-medium text-white disabled:opacity-40"
                            >
                              Save Settings
                            </button>
                          </div>
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <span className="text-[var(--text-muted)]">{calPeriodRows.length} periods</span>
                            <div className="flex items-center gap-1.5">
                              <span className="text-[var(--text-muted)]">Split to:</span>
                              <select value={splitTarget} onChange={(e) => setSplitTarget(e.target.value)} className="rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1 py-0.5">
                                {['Shift','Day','Week','Month','Quarter'].map((g) => <option key={g} value={g}>{g}</option>)}
                              </select>
                              <button type="button" disabled={selectedPeriodIds.length < 2} onClick={() => handleMergeSelected(c.calendar_id)} className="rounded border border-[var(--border-hairline)] px-2 py-0.5 disabled:opacity-40">
                                Merge ({selectedPeriodIds.length})
                              </button>
                            </div>
                          </div>
                          <div className="max-h-40 overflow-y-auto divide-y divide-[var(--border-hairline)] rounded border border-[var(--border-hairline)]">
                            {calPeriodRows.slice(0, 120).map((p) => (
                              <div key={p.period_id} className="flex items-center justify-between gap-2 px-2 py-1 text-[10px]">
                                <label className="flex items-center gap-1.5">
                                  <input
                                    type="checkbox"
                                    checked={selectedPeriodIds.includes(p.period_id)}
                                    onChange={(e) => setSelectedPeriodIds((prev) => e.target.checked ? [...prev, p.period_id] : prev.filter((id) => id !== p.period_id))}
                                  />
                                  <span className="font-medium">{p.name}</span>
                                  <span className="text-[var(--text-muted)]">{p.duration_hours}h · {p.group_quarter || ''}</span>
                                </label>
                                <div className="flex items-center gap-1">
                                  <button type="button" onClick={() => handleTogglePeriodFlag(p, 'is_working_period')} className={`rounded px-1.5 py-0.5 ${p.is_working_period ? 'bg-emerald-500/20 text-emerald-300' : 'bg-zinc-500/20 text-zinc-400'}`}>
                                    {p.is_working_period ? 'Work' : 'Off'}
                                  </button>
                                  <button type="button" onClick={() => handleTogglePeriodFlag(p, 'is_maintenance_window')} className={`rounded px-1.5 py-0.5 ${p.is_maintenance_window ? 'bg-amber-500/20 text-amber-300' : 'bg-zinc-500/10 text-[var(--text-muted)]'}`}>
                                    Maint
                                  </button>
                                  <button type="button" title="Split period" onClick={() => handleSplitPeriod(c.calendar_id, p.period_id)} className="rounded p-0.5 hover:bg-[var(--surface-1)]">
                                    <Scissors className="h-3 w-3" />
                                  </button>
                                </div>
                              </div>
                            ))}
                          </div>
                        </div>
                      )}
                    </div>
                  );
                })}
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
