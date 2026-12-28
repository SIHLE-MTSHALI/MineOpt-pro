/**
 * Canonical 3D ActivityArea Geometry Normalizer, 5-State Excavation Visual Language
 * & Dynamic Site-Aware Seam Extractor (Wave 29 / v2.40.0).
 */

const COAL_REGEX = /seam|coal|anderson|dietz|canyon|smith|roland|rom|bituminous|thermal|coking/i;

export const EXCAVATION_PALETTE = {
  activeCoalFill: '#f59e0b',
  activeCoalEmissive: '#fde68a',
  activeCoalEdge: '#fef3c7',
  activeWasteFill: '#06b6d4',
  activeWasteEmissive: '#67e8f9',
  activeWasteEdge: '#cffafe',
  partialCapFill: '#ef4444',
  partialCapEdge: '#fca5a5',
  minedVoidFloor: '#0f172a',
  minedVoidEdge: '#64748b',
  minedGhostFill: '#475569',
  minedGhostEdge: '#94a3b8',
  futureCoalFill: '#1e293b',
  futureWasteFill: '#64748b',
  futureEdge: '#475569',
  lockedFill: '#334155',
  selectedFill: '#38bdf8',
  selectedEdge: '#ffffff',
};

const RESOURCE_COLORS = [
  '#38bdf8',
  '#f59e0b',
  '#10b981',
  '#a855f7',
  '#fb7185',
  '#14b8a6',
  '#f97316',
  '#eab308',
];

const SEAM_COLORS = [
  '#f59e0b',
  '#fb923c',
  '#ef4444',
  '#ec4899',
  '#a855f7',
  '#38bdf8',
  '#10b981',
  '#facc15',
];

function isFiniteNum(v) {
  return typeof v === 'number' && Number.isFinite(v);
}

/**
 * Strict boolean parser so string literals like "false" or "0" never evaluate truthy.
 * Returns true, false, or null when absent/unrecognized.
 */
export function parseStrictBool(val) {
  if (val === null || val === undefined) return null;
  if (typeof val === 'boolean') return val;
  if (typeof val === 'number') {
    if (val === 1) return true;
    if (val === 0) return false;
    return null;
  }
  if (typeof val === 'string') {
    const norm = val.trim().toLowerCase();
    if (norm === 'true' || norm === '1' || norm === 'yes' || norm === 'y' || norm === 't') {
      return true;
    }
    if (norm === 'false' || norm === '0' || norm === 'no' || norm === 'n' || norm === 'f' || norm === '') {
      return false;
    }
    return null;
  }
  return null;
}

/**
 * Deterministic hash-based color for a resource id/name.
 */
function colorForResource(resourceKey) {
  if (!resourceKey) return '#64748b';
  let h = 0;
  const s = String(resourceKey);
  for (let i = 0; i < s.length; i += 1) {
    h = (h * 31 + s.charCodeAt(i)) >>> 0;
  }
  return RESOURCE_COLORS[h % RESOURCE_COLORS.length];
}

/**
 * Interpolate cool indigo -> slate blue -> cyan-teal across period sequence index.
 */
export function sequenceWaveColor(periodIdx, maxPeriodIdx) {
  const denom = Math.max(1, Number(maxPeriodIdx) || 1);
  const t = Math.max(0, Math.min(1, (Number(periodIdx) || 0) / denom));
  if (t < 0.5) {
    const u = t * 2;
    const r = Math.round(49 + (37 - 49) * u);
    const g = Math.round(46 + (99 - 46) * u);
    const b = Math.round(129 + (235 - 129) * u);
    return `rgb(${r}, ${g}, ${b})`;
  }
  const u = (t - 0.5) * 2;
  const r = Math.round(37 + (20 - 37) * u);
  const g = Math.round(99 + (184 - 99) * u);
  const b = Math.round(235 + (166 - 235) * u);
  return `rgb(${r}, ${g}, ${b})`;
}

/**
 * Map Ash % ADB (4% -> green, 14% -> amber, 24%+ -> red).
 */
export function ashColor(ashPct) {
  if (!isFiniteNum(ashPct)) return '#475569';
  const t = Math.max(0, Math.min(1, (ashPct - 4) / 20));
  if (t < 0.5) {
    const u = t * 2;
    return `rgb(${Math.round(34 + 200 * u)}, ${Math.round(197 - 18 * u)}, ${Math.round(94 - 86 * u)})`;
  }
  const u = (t - 0.5) * 2;
  return `rgb(${Math.round(234 + 5 * u)}, ${Math.round(179 - 111 * u)}, ${Math.round(8 + 60 * u)})`;
}

/**
 * Map Calorific Value MJ/kg (16 -> red, 20 -> amber, 24+ -> green).
 */
export function cvColor(cvMjKg) {
  if (!isFiniteNum(cvMjKg)) return '#475569';
  const t = Math.max(0, Math.min(1, (cvMjKg - 16) / 8));
  if (t < 0.5) {
    const u = t * 2;
    return `rgb(${Math.round(239 - 5 * u)}, ${Math.round(68 + 111 * u)}, ${Math.round(68 - 60 * u)})`;
  }
  const u = (t - 0.5) * 2;
  return `rgb(${Math.round(234 - 200 * u)}, ${Math.round(179 + 18 * u)}, ${Math.round(8 + 86 * u)})`;
}

/**
 * Canonical ActivityArea 3D normalizer.
 * Unifies polygon & box geometry conventions (Three.js Y-up: pos=[E,RL,N], size=[W,H,D])
 * so blocks never invert axes or float above benches.
 */
export function normalizeActivityAreaGeometry(area, idx = 0) {
  const geom = area?.geometry && typeof area.geometry === 'object' ? area.geometry : {};
  const poly =
    Array.isArray(geom.polygon) && geom.polygon.length >= 3
      ? geom.polygon.filter((p) => Array.isArray(p) && isFiniteNum(p[0]) && isFiniteNum(p[1]))
      : null;

  const size = Array.isArray(geom.size) && geom.size.length >= 3 ? geom.size : [22, 8, 22];
  const pos = Array.isArray(geom.position) && geom.position.length >= 2
    ? geom.position
    : [(idx % 4) * 26 - 39, 0, Math.floor(idx / 4) * 26 - 26];

  const height = isFiniteNum(size[1]) && size[1] > 0
    ? Number(size[1])
    : isFiniteNum(geom.top_rl) && isFiniteNum(geom.bottom_rl)
      ? Math.max(0.5, Number(geom.top_rl) - Number(geom.bottom_rl))
      : 8.0;

  let topRl;
  if (isFiniteNum(geom.top_rl)) {
    topRl = Number(geom.top_rl);
  } else if (isFiniteNum(geom.bottom_rl)) {
    topRl = Number(geom.bottom_rl) + height;
  } else if (isFiniteNum(area?.elevation_rl)) {
    topRl = Number(area.elevation_rl);
  } else if (pos.length >= 3 && isFiniteNum(pos[1])) {
    topRl = Number(pos[1]) + height * 0.5;
  } else {
    topRl = 0;
  }

  const bottomRl = isFiniteNum(geom.bottom_rl) ? Number(geom.bottom_rl) : topRl - height;
  const safeHeight = Math.max(0.5, topRl - bottomRl);

  const easting = Number(pos[0]) || 0;
  const northing = pos.length >= 3 && isFiniteNum(pos[2]) ? Number(pos[2]) : Number(pos[1]) || 0;
  const widthX = Math.max(1, Number(size[0]) || 22);
  const depthY = Math.max(1, Number(size[2]) || widthX);

  const isCoal =
    COAL_REGEX.test(area?.name || '') ||
    COAL_REGEX.test(area?.bench_level || '') ||
    (Array.isArray(area?.slice_states) &&
      area.slice_states.some((s) => parseStrictBool(s?.is_coal) === true || COAL_REGEX.test(s?.material || '')));

  return {
    polygon: poly && poly.length >= 3 ? poly : null,
    easting,
    northing,
    widthX,
    depthY,
    height: safeHeight,
    topRl,
    bottomRl,
    benchLevel: area?.bench_level || `${Math.round(topRl)}mRL`,
    isCoal,
  };
}

/**
 * Pure 5-state excavation & 6-theme visual resolver for a MiningBlockMesh.
 */
export function resolveAreaVisualStyle({
  area,
  areaState = null,
  colorBy = 'progress',
  minedOutStyle = 'eop_void',
  maxPeriodIndex = 1,
  selected = false,
  isolateActiveBench = false,
  activeBenchLevels = null,
  baseOpacity = 0.88,
}) {
  const parsedStateCoal = parseStrictBool(areaState?.is_coal);
  const isCoal = parsedStateCoal !== null
    ? parsedStateCoal
    : (COAL_REGEX.test(area?.name || '') || COAL_REGEX.test(area?.bench_level || ''));
  const state = areaState?.state || 'future';
  const minedFraction = Math.max(0, Math.min(1, Number(areaState?.mined_fraction) || 0));
  const benchLevel = area?.bench_level || '';

  const benchDimmed =
    Boolean(isolateActiveBench) &&
    activeBenchLevels instanceof Set &&
    activeBenchLevels.size > 0 &&
    !activeBenchLevels.has(benchLevel);

  // Base thematic color for future/partial-remaining solids
  let themeColor;
  if (colorBy === 'ash') {
    themeColor = ashColor(areaState?.ash_pct);
  } else if (colorBy === 'cv') {
    themeColor = cvColor(areaState?.cv_mj_kg);
  } else if (colorBy === 'resource') {
    themeColor = colorForResource(areaState?.resource_id || areaState?.resource_name);
  } else if (colorBy === 'period') {
    const pIdx = areaState?.first_mined_period_idx;
    themeColor = isFiniteNum(pIdx) ? sequenceWaveColor(pIdx, maxPeriodIndex) : '#334155';
  } else if (colorBy === 'material') {
    themeColor = isCoal ? '#1e293b' : '#b08d6a';
  } else {
    // 'progress' (default 4D theme)
    themeColor = isCoal ? EXCAVATION_PALETTE.futureCoalFill : EXCAVATION_PALETTE.futureWasteFill;
  }

  let fillColor = themeColor;
  let emissiveColor = '#000000';
  let emissiveIntensity = 0;
  let edgeColor = isCoal ? '#fbbf24' : EXCAVATION_PALETTE.futureEdge;
  let opacity = baseOpacity;
  let renderMode = 'solid'; // 'solid' | 'partial' | 'void_floor' | 'ghost'
  let wireframeOverride = false;
  let cutVoidHeightFraction = 0;
  let remainingHeightFraction = 1 - minedFraction;

  if (state === 'active_coal') {
    fillColor = EXCAVATION_PALETTE.activeCoalFill;
    emissiveColor = EXCAVATION_PALETTE.activeCoalEmissive;
    emissiveIntensity = 0.34;
    edgeColor = EXCAVATION_PALETTE.activeCoalEdge;
    opacity = Math.max(0.88, baseOpacity);
    renderMode = 'solid';
    remainingHeightFraction = 1;
  } else if (state === 'active_waste') {
    fillColor = EXCAVATION_PALETTE.activeWasteFill;
    emissiveColor = EXCAVATION_PALETTE.activeWasteEmissive;
    emissiveIntensity = 0.28;
    edgeColor = EXCAVATION_PALETTE.activeWasteEdge;
    opacity = Math.max(0.84, baseOpacity);
    renderMode = 'solid';
    remainingHeightFraction = 1;
  } else if (state === 'partial') {
    fillColor =
      colorBy === 'progress'
        ? isCoal
          ? EXCAVATION_PALETTE.activeCoalFill
          : EXCAVATION_PALETTE.activeWasteFill
        : themeColor;
    emissiveColor = isCoal ? EXCAVATION_PALETTE.activeCoalEmissive : EXCAVATION_PALETTE.activeWasteEmissive;
    emissiveIntensity = 0.16;
    edgeColor = isCoal ? EXCAVATION_PALETTE.activeCoalEdge : EXCAVATION_PALETTE.activeWasteEdge;
    opacity = Math.max(0.76, baseOpacity);
    renderMode = 'partial';
    remainingHeightFraction = Math.max(0.06, 1 - minedFraction);
    cutVoidHeightFraction = Math.max(0.04, minedFraction);
  } else if (state === 'mined') {
    remainingHeightFraction = 0;
    if (minedOutStyle === 'ghost') {
      fillColor = EXCAVATION_PALETTE.minedGhostFill;
      edgeColor = EXCAVATION_PALETTE.minedGhostEdge;
      opacity = 0.14;
      renderMode = 'ghost';
      wireframeOverride = true;
    } else if (minedOutStyle === 'sequence_wave') {
      fillColor = sequenceWaveColor(areaState?.last_mined_period_idx ?? 0, maxPeriodIndex);
      edgeColor = '#e2e8f0';
      opacity = 0.42;
      renderMode = 'ghost';
      wireframeOverride = false;
    } else {
      // 'eop_void': clean cut-out floor footprint with zero visual obstruction of deeper benches
      fillColor = EXCAVATION_PALETTE.minedVoidFloor;
      edgeColor = EXCAVATION_PALETTE.minedVoidEdge;
      opacity = 0.26;
      renderMode = 'void_floor';
    }
  } else {
    // 'future'
    remainingHeightFraction = 1;
    if (area?.is_locked) {
      fillColor = EXCAVATION_PALETTE.lockedFill;
      edgeColor = '#94a3b8';
      opacity = 0.35;
    } else if (colorBy === 'progress') {
      fillColor = themeColor;
      edgeColor = isCoal ? '#92400e' : '#475569';
      opacity = 0.3;
    } else {
      fillColor = themeColor;
      edgeColor = isCoal ? '#fbbf24' : '#334155';
      opacity = Math.min(0.85, baseOpacity);
    }
  }

  if (benchDimmed && !selected) {
    opacity = Math.min(opacity, state === 'mined' ? 0.08 : 0.1);
    emissiveIntensity = 0;
  }

  if (selected) {
    fillColor = EXCAVATION_PALETTE.selectedFill;
    edgeColor = EXCAVATION_PALETTE.selectedEdge;
    emissiveColor = '#38bdf8';
    emissiveIntensity = 0.38;
    opacity = Math.max(0.92, opacity);
  }

  return {
    state,
    isCoal,
    minedFraction,
    fillColor,
    emissiveColor,
    emissiveIntensity,
    edgeColor,
    opacity,
    renderMode,
    wireframeOverride,
    remainingHeightFraction,
    cutVoidHeightFraction,
    benchDimmed,
  };
}

/**
 * Derive dynamic seam legend swatches strictly from the active site's surfaces & borehole pack
 * (never hardcoding site-specific Wyoming seam names).
 */
export function extractSiteSeams(surfaces = [], boreholePack = null) {
  const seen = new Map();
  for (const s of surfaces || []) {
    const seam = (s?.seam_name || '').trim();
    if (!seam || seen.has(seam.toLowerCase())) continue;
    seen.set(seam.toLowerCase(), seam);
  }
  const packSeams = boreholePack?.seams || boreholePack?.seam_names;
  if (Array.isArray(packSeams)) {
    for (const raw of packSeams) {
      const name = typeof raw === 'string' ? raw.trim() : String(raw?.name || '').trim();
      if (!name || seen.has(name.toLowerCase())) continue;
      seen.set(name.toLowerCase(), name);
    }
  }
  return Array.from(seen.values())
    .slice(0, 8)
    .map((name, i) => ({
      name,
      color: SEAM_COLORS[i % SEAM_COLORS.length],
    }));
}
