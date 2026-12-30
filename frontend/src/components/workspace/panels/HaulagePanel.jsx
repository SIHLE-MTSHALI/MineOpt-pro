import React, { useEffect, useMemo, useState } from 'react';
import { Fuel, Gauge, Plus, Route, Trash2, Truck } from 'lucide-react';
import { haulageAPI } from '../../../services/api';
import { useSite } from '../../../context/SiteContext';
import { useToast } from '../../../context/ToastContext';
import { useWorkspaceStore } from '../../../store/workspaceStore';
import { useAsyncContextGuard, isAbortError } from '../../../hooks/useAsyncContextGuard';

const DEFAULT_SEGMENTS = [
  { name: 'Bench Exit Ramp', length_m: 450, grade_pct: 8.5 },
  { name: 'Main Haul Road', length_m: 1650, grade_pct: 1.5 },
  { name: 'ROM / Crusher Tip', length_m: 380, grade_pct: 4.0 },
];

function segmentsToVertices3D(segments) {
  let x = 0;
  let z = 0;
  const verts = [[0, 0, 0]];
  for (const seg of segments) {
    const len = Math.max(10, Number(seg.length_m) || 100);
    const grade = Number(seg.grade_pct) || 0;
    const slope = grade / 100.0;
    const horiz = len / Math.sqrt(1 + slope * slope);
    const dz = horiz * slope;
    x += horiz;
    z += dz;
    verts.push([Number(x.toFixed(2)), 0, Number(z.toFixed(2))]);
  }
  return verts;
}

export default function HaulagePanel() {
  const { currentSiteId } = useSite();
  const { showToast } = useToast();
  const activeScheduleVersionId = useWorkspaceStore((s) => s.activeScheduleVersionId);

  const [trucks, setTrucks] = useState([]);
  const [selectedTruck, setSelectedTruck] = useState('CAT_785D');
  const [segments, setSegments] = useState(DEFAULT_SEGMENTS);
  const [rollingResistance, setRollingResistance] = useState(3.0);
  const [shiftHours, setShiftHours] = useState(11.5);
  const [availabilityPct, setAvailabilityPct] = useState(85);
  const [routeResult, setRouteResult] = useState(null);
  const [fleetSizing, setFleetSizing] = useState(null);
  const [loadingRoute, setLoadingRoute] = useState(false);
  const [loadingFleet, setLoadingFleet] = useState(false);
  const guard = useAsyncContextGuard(`${currentSiteId || ''}::${activeScheduleVersionId || ''}`);

  useEffect(() => {
    setLoadingRoute(false);
    setLoadingFleet(false);
  }, [currentSiteId, activeScheduleVersionId]);

  useEffect(() => {
    let cancelled = false;
    haulageAPI
      .listTrucks()
      .then((res) => {
        if (cancelled) return;
        const list = Array.isArray(res) ? res : res?.trucks || [];
        setTrucks(list);
        if (list.length > 0 && !list.some((t) => (t.code || t.truck_id) === selectedTruck)) {
          setSelectedTruck(list[0].code || list[0].truck_id);
        }
      })
      .catch(() => {
        if (!cancelled) setTrucks([]);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedTruck]);

  const totalDistanceKm = useMemo(
    () => (segments.reduce((s, seg) => s + Number(seg.length_m || 0), 0) / 1000).toFixed(2),
    [segments]
  );

  const updateSeg = (idx, key, val) => {
    setSegments((prev) =>
      prev.map((seg, i) => (i === idx ? { ...seg, [key]: val } : seg))
    );
  };

  const addSegment = () => {
    setSegments((prev) => [
      ...prev,
      { name: `Segment ${prev.length + 1}`, length_m: 500, grade_pct: 0 },
    ]);
  };

  const removeSegment = (idx) => {
    setSegments((prev) => (prev.length > 1 ? prev.filter((_, i) => i !== idx) : prev));
  };

  const handleEvaluateRoute = async () => {
    const token = guard.begin('route');
    setLoadingRoute(true);
    try {
      const vertices3d = segmentsToVertices3D(segments);
      const out = await haulageAPI.evaluateRoute({
        vertices_3d: vertices3d,
        truck_model: selectedTruck,
        rolling_resistance_pct: Math.max(0.5, Number(rollingResistance) || 3.0),
      });
      if (!guard.isCurrent(token)) return;
      setRouteResult(out);
      showToast(
        `Cycle: ${out.cycle_time_min} min · ${out.truck_productivity_tph} t/h (${out.truck_name})`,
        'success'
      );
    } catch (err) {
      if (!isAbortError(err) && guard.isCurrent(token)) {
        showToast(err?.response?.data?.detail || 'Failed to evaluate haul route', 'error');
      }
    } finally {
      if (guard.isCurrent(token)) setLoadingRoute(false);
    }
  };

  const handleSizeFleet = async () => {
    if (!currentSiteId || !activeScheduleVersionId) {
      showToast('Select a site and schedule version first', 'error');
      return;
    }
    const token = guard.begin('fleet');
    setLoadingFleet(true);
    try {
      const out = await haulageAPI.fleetSizing({
        site_id: currentSiteId,
        schedule_version_id: activeScheduleVersionId,
        truck_model: selectedTruck,
        rolling_resistance_pct: Math.max(0.5, Number(rollingResistance) || 3.0),
        shift_hours: Math.max(1, Number(shiftHours) || 11.5),
        availability: Math.max(0.1, Math.min(1.0, (Number(availabilityPct) || 85) / 100.0)),
        utilization: 0.82,
      });
      if (!guard.isCurrent(token)) return;
      setFleetSizing(out);
      if (out.route_metrics) setRouteResult(out.route_metrics);
      showToast(
        `Peak fleet requirement: ${out.peak_trucks_required || 0} trucks (${out.route_name || selectedTruck})`,
        'success'
      );
    } catch (err) {
      if (!isAbortError(err) && guard.isCurrent(token)) {
        showToast(err?.response?.data?.detail || 'Fleet sizing failed', 'error');
      }
    } finally {
      if (guard.isCurrent(token)) setLoadingFleet(false);
    }
  };

  const periods = fleetSizing?.periods || [];
  const maxTrucks = Math.max(1, ...periods.map((p) => p.required_trucks || 0));

  return (
    <div className="flex h-full flex-col bg-[var(--surface-1)] text-[var(--text-primary)] text-xs">
      {/* Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-hairline)] px-3 py-1.5">
        <div className="flex flex-wrap items-center gap-2">
          <Truck className="h-3.5 w-3.5 text-[var(--accent-primary)]" />
          <span className="font-medium">3D Haulage Rimpull &amp; Fleet Sizing</span>
          <select
            aria-label="Haul truck model"
            value={selectedTruck}
            onChange={(e) => setSelectedTruck(e.target.value)}
            className="h-6 rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 text-xs"
          >
            {trucks.length === 0 ? (
              <option value="CAT_785D">CAT 785D (136t Rigid)</option>
            ) : (
              trucks.map((t) => {
                const code = t.code || t.truck_id;
                return (
                  <option key={code} value={code}>
                    {t.name} ({t.payload_tonnes}t)
                  </option>
                );
              })
            )}
          </select>

          <label className="flex items-center gap-1 text-[11px] text-[var(--text-secondary)]">
            RR %:
            <input
              type="number"
              step="0.5"
              value={rollingResistance}
              onChange={(e) => setRollingResistance(e.target.value)}
              className="h-6 w-14 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1.5 text-right tabular-nums"
            />
          </label>
          <label className="flex items-center gap-1 text-[11px] text-[var(--text-secondary)]">
            Shift hrs:
            <input
              type="number"
              step="0.5"
              value={shiftHours}
              onChange={(e) => setShiftHours(e.target.value)}
              className="h-6 w-14 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1.5 text-right tabular-nums"
            />
          </label>
          <label className="flex items-center gap-1 text-[11px] text-[var(--text-secondary)]">
            Avail%:
            <input
              type="number"
              value={availabilityPct}
              onChange={(e) => setAvailabilityPct(e.target.value)}
              className="h-6 w-12 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1.5 text-right tabular-nums"
            />
          </label>
        </div>

        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={handleEvaluateRoute}
            disabled={loadingRoute}
            className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2.5 text-[11px] font-medium hover:bg-[var(--surface-3)] disabled:opacity-40"
          >
            <Route className="h-3 w-3" />
            <span>{loadingRoute ? 'Calculating…' : 'Evaluate Route'}</span>
          </button>
          <button
            type="button"
            onClick={handleSizeFleet}
            disabled={loadingFleet || !activeScheduleVersionId}
            className="inline-flex h-6 items-center gap-1 rounded bg-[var(--accent-primary)] px-2.5 text-[11px] font-medium text-white hover:bg-[var(--accent-hover)] disabled:opacity-40"
          >
            <Gauge className="h-3 w-3" />
            <span>{loadingFleet ? 'Sizing…' : 'Size Site Fleet'}</span>
          </button>
        </div>
      </div>

      {/* KPI Strip */}
      <div className="flex flex-wrap items-center gap-4 border-b border-[var(--border-hairline)] bg-[var(--surface-0)]/50 px-3 py-1 text-[11px] tabular-nums">
        <span>
          One-Way Haul: <strong>{totalDistanceKm} km</strong>
        </span>
        {routeResult?.equivalent_flat_haul_m != null && (
          <span>
            EFH: <strong>{(routeResult.equivalent_flat_haul_m / 1000).toFixed(2)} km</strong>
          </span>
        )}
        <span>
          Cycle Time:{' '}
          <strong className="text-[var(--accent-primary)]">
            {routeResult ? `${routeResult.cycle_time_min} min` : '—'}
          </strong>
        </span>
        <span>
          Truck Output:{' '}
          <strong className="text-emerald-400">
            {routeResult ? `${routeResult.truck_productivity_tph} t/h` : '—'}
          </strong>
        </span>
        <span className="inline-flex items-center gap-1">
          <Fuel className="h-3 w-3 text-amber-400" />
          Fuel:{' '}
          <strong>
            {routeResult ? `${routeResult.fuel_liters_per_tonne} L/t` : '—'}
          </strong>
        </span>
        <span>
          Cost/t:{' '}
          <strong>
            {routeResult ? `$${routeResult.haul_cost_per_tonne}/t` : '—'}
          </strong>
        </span>
        {fleetSizing && (
          <span className="ml-auto font-semibold text-emerald-400">
            Peak Fleet: {fleetSizing.peak_trucks_required} trucks
          </span>
        )}
      </div>

      {/* Body Grid */}
      <div className="flex-1 min-h-0 grid grid-cols-1 lg:grid-cols-2 gap-3 overflow-auto p-3">
        {/* Route Segment Editor */}
        <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/40 p-2.5 flex flex-col">
          <div className="flex items-center justify-between mb-2">
            <span className="text-[11px] font-semibold">3D Haul Profile Segments (Length &amp; Grade %)</span>
            <button
              type="button"
              onClick={addSegment}
              className="inline-flex h-5 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 text-[10px] hover:bg-[var(--surface-3)]"
            >
              <Plus className="h-2.5 w-2.5" /> Add Segment
            </button>
          </div>
          <div className="overflow-auto">
            <table className="w-full border-collapse text-left text-[11px] tabular-nums">
              <thead>
                <tr className="border-b border-[var(--border-hairline)] text-[var(--text-muted)]">
                  <th className="py-1 px-1.5 font-medium">Segment</th>
                  <th className="py-1 px-1.5 font-medium text-right">Len (m)</th>
                  <th className="py-1 px-1.5 font-medium text-right">Grade %</th>
                  <th className="py-1 px-1" />
                </tr>
              </thead>
              <tbody>
                {segments.map((seg, i) => (
                  <tr key={i} className="border-b border-[var(--border-hairline)]/60">
                    <td className="py-1 px-1">
                      <input
                        type="text"
                        value={seg.name}
                        onChange={(e) => updateSeg(i, 'name', e.target.value)}
                        className="h-6 w-full min-w-[120px] rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1.5 text-[11px]"
                      />
                    </td>
                    <td className="py-1 px-1">
                      <input
                        type="number"
                        value={seg.length_m}
                        onChange={(e) => updateSeg(i, 'length_m', e.target.value)}
                        className="h-6 w-20 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1 text-right text-[11px]"
                      />
                    </td>
                    <td className="py-1 px-1">
                      <input
                        type="number"
                        step="0.5"
                        value={seg.grade_pct}
                        onChange={(e) => updateSeg(i, 'grade_pct', e.target.value)}
                        className="h-6 w-16 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1 text-right text-[11px]"
                      />
                    </td>
                    <td className="py-1 px-1 text-right">
                      <button
                        type="button"
                        aria-label={`Remove ${seg.name}`}
                        onClick={() => removeSegment(i)}
                        className="p-1 text-[var(--text-muted)] hover:text-rose-400"
                      >
                        <Trash2 className="h-3 w-3" />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {routeResult?.segments && (
            <div className="mt-2 border-t border-[var(--border-hairline)] pt-2 space-y-1 text-[10px]">
              <div className="font-semibold text-[var(--text-secondary)]">Rimpull Speed Profile:</div>
              {routeResult.segments.map((rs, idx) => (
                <div key={idx} className="flex justify-between text-[var(--text-muted)] tabular-nums">
                  <span>Seg {rs.segment} ({rs.grade_pct}% grade · {rs.total_resistance_pct}% TR)</span>
                  <span>
                    Loaded {rs.loaded_kph} km/h · Empty {rs.empty_kph} km/h · {(rs.loaded_min + rs.empty_min).toFixed(1)}m
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Per-Period Fleet Sizing Bars */}
        <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/40 p-2.5 flex flex-col">
          <div className="flex items-center justify-between mb-2">
            <span className="text-[11px] font-semibold">Period-by-Period Truck Fleet Requirement</span>
            {fleetSizing?.total_haulage_cost != null && (
              <span className="text-[10px] text-[var(--text-muted)] tabular-nums">
                Total Haul Cost: ${Math.round(fleetSizing.total_haulage_cost).toLocaleString()}
              </span>
            )}
          </div>
          {periods.length === 0 ? (
            <div className="flex flex-1 items-center justify-center rounded border border-dashed border-[var(--border-hairline)] p-6 text-center text-[var(--text-muted)]">
              Click <strong>Size Site Fleet</strong> to size haul trucks against your active OR-Tools schedule.
            </div>
          ) : (
            <div className="space-y-2 overflow-auto pr-1">
              {periods.map((p) => {
                const pct = Math.max(8, Math.round(((p.required_trucks || 0) / maxTrucks) * 100));
                return (
                  <div key={p.period_id} className="space-y-0.5 text-[11px] tabular-nums">
                    <div className="flex items-center justify-between">
                      <span className="font-medium">{p.period_name}</span>
                      <span className="text-[var(--text-secondary)]">
                        {Math.round(p.scheduled_tonnes || 0).toLocaleString()} t ·{' '}
                        <strong className="text-[var(--accent-primary)]">
                          {p.required_trucks} trucks
                        </strong>{' '}
                        ({p.exact_trucks} exact)
                      </span>
                    </div>
                    <div className="h-2 w-full rounded-full bg-black/20 overflow-hidden">
                      <div
                        style={{ width: `${pct}%` }}
                        className="h-full rounded-full bg-[var(--accent-primary)] transition-all"
                      />
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
