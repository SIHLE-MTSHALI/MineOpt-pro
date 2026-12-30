/**
 * MineOpt Pro v2 RC — Centralized API Client
 *
 * All endpoints strictly match active FastAPI routers on `rebuild/v2-rc`.
 */

import axios from 'axios';
import { getApiBaseUrl } from './env';

export const API_BASE_URL = getApiBaseUrl();
const DEFAULT_TIMEOUT = 30000;
const MAX_RETRIES = 2;

const requestCache = new Map();
const CACHE_TTL = 30000;

export const clearCache = (pattern = null) => {
  if (!pattern) {
    requestCache.clear();
    return;
  }
  for (const key of requestCache.keys()) {
    if (key.includes(pattern)) {
      requestCache.delete(key);
    }
  }
};

let inMemoryAccessToken = null;

export const getAccessToken = () => inMemoryAccessToken;

export const setAccessToken = (token) => {
  inMemoryAccessToken = token ? String(token) : null;
};

export const clearAccessToken = () => {
  inMemoryAccessToken = null;
  if (typeof window !== 'undefined') {
    localStorage.removeItem('token');
    localStorage.removeItem('refresh_token');
  }
};

// Purge any legacy localStorage JWT artifacts from pre-v2.12.0 sessions
if (typeof window !== 'undefined') {
  localStorage.removeItem('token');
  localStorage.removeItem('refresh_token');
}

export const api = axios.create({
  baseURL: API_BASE_URL,
  timeout: DEFAULT_TIMEOUT,
  withCredentials: true,
  headers: {
    'Content-Type': 'application/json',
  },
});

let refreshPromise = null;

function _runRefresh() {
  if (!refreshPromise) {
    refreshPromise = axios
      .post(`${API_BASE_URL}/auth/token/refresh`, {}, { withCredentials: true })
      .finally(() => {
        refreshPromise = null;
      });
  }
  return refreshPromise;
}

api.interceptors.request.use(
  (config) => {
    const token = getAccessToken();
    if (token) {
      config.headers.Authorization = `Bearer ${token}`;
    }
    return config;
  },
  (error) => Promise.reject(error)
);

api.interceptors.response.use(
  (response) => response,
  async (error) => {
    const config = error.config || {};
    const status = error.response?.status;
    const url = config.url || '';

    const isAuthCredentialRoute =
      url.includes('/auth/token') || url.includes('/auth/register') || url.includes('/auth/logout');

    if (status === 401 && !isAuthCredentialRoute && !config._authRetried) {
      config._authRetried = true;
      try {
        const res = await _runRefresh();
        const newAccess = res.data?.access_token;
        if (newAccess) {
          setAccessToken(newAccess);
          config.headers = {
            ...config.headers,
            Authorization: `Bearer ${newAccess}`,
          };
          return api(config);
        }
      } catch {
        // Refresh failed; fall through to clear session
      }

      clearAccessToken();
      clearCache();
      if (typeof window !== 'undefined') {
        window.dispatchEvent(new CustomEvent('auth:expired'));
      }
      return Promise.reject(error);
    }

    const isAborted =
      axios.isCancel(error) ||
      error.code === 'ERR_CANCELED' ||
      error.name === 'AbortError' ||
      error.name === 'CanceledError';
    const retryCount = config._retryCount || 0;
    const shouldRetry =
      !isAborted &&
      retryCount < MAX_RETRIES &&
      (!error.response || status >= 500) &&
      (config.method || '').toLowerCase() === 'get';

    if (shouldRetry) {
      config._retryCount = retryCount + 1;
      await new Promise((r) => setTimeout(r, 400 * config._retryCount));
      return api(config);
    }

    return Promise.reject(error);
  }
);

export const cachedGet = async (url, config = {}, ttl = CACHE_TTL) => {
  const key = `${url}${JSON.stringify(config.params || {})}`;
  const hit = requestCache.get(key);
  if (hit && Date.now() - hit.ts < ttl) {
    return hit.data;
  }
  const response = await api.get(url, config);
  requestCache.set(key, { data: response.data, ts: Date.now() });
  return response.data;
};

// =============================================================================
// Auth & Health
// =============================================================================

export const authAPI = {
  login: async (username, password) => {
    const form = new URLSearchParams();
    form.append('username', username);
    form.append('password', password);
    const res = await api.post('/auth/token', form, {
      headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    });
    return res.data;
  },
  register: async (username, password, email = null, displayName = null) => {
    const res = await api.post('/auth/register', {
      username,
      password,
      email: email || null,
      display_name: displayName || null,
    });
    return res.data;
  },
  refresh: async () => (await _runRefresh()).data,
  getCurrentUser: async () => (await api.get('/auth/users/me')).data,
  logout: async () => {
    try {
      await api.post('/auth/logout');
    } finally {
      clearAccessToken();
      clearCache();
    }
  },
  getSessions: async () => (await api.get('/auth/sessions')).data,
  revokeSession: async (sessionId) =>
    (await api.delete(`/auth/sessions/${sessionId}`)).data,
  getAuditLog: async (params = {}) =>
    (await api.get('/auth/audit', { params })).data,
};

export const healthAPI = {
  check: async () => (await api.get('/health')).data,
  ready: async () => (await api.get('/health/ready')).data,
};

// =============================================================================
// Configuration, Sites, Calendars & Resources
// =============================================================================

export const configAPI = {
  getSites: async () => (await api.get('/config/sites')).data,
  getCommodityProfiles: async () => (await api.get('/config/commodity-profiles')).data,
  getSiteTerminology: async (siteId) => (await api.get(`/config/sites/${siteId}/terminology`)).data,
  createSite: async (payload) => {
    const res = await api.post('/config/sites', payload);
    clearCache();
    return res.data;
  },
  updateSite: async (siteId, payload) => {
    const res = await api.put(`/config/sites/${siteId}`, payload);
    clearCache();
    return res.data;
  },
  deleteSite: async (siteId) => {
    const res = await api.delete(`/config/sites/${siteId}`);
    clearCache();
    return res.data;
  },
  getResources: async (siteId = null) =>
    (await api.get('/config/resources', { params: siteId ? { site_id: siteId } : {} })).data,
  getMaterialTypes: async (siteId = null) =>
    (await api.get('/config/material-types', { params: siteId ? { site_id: siteId } : {} })).data,
  createMaterialType: async (payload) => (await api.post('/config/material-types', payload)).data,
  updateMaterialType: async (id, payload) =>
    (await api.put(`/config/material-types/${id}`, payload)).data,
  deleteMaterialType: async (id) => (await api.delete(`/config/material-types/${id}`)).data,
  getQualityFields: async (siteId = null) =>
    (await api.get('/config/quality-fields', { params: siteId ? { site_id: siteId } : {} })).data,
  createQualityField: async (payload) => (await api.post('/config/quality-fields', payload)).data,
  updateQualityField: async (id, payload) =>
    (await api.put(`/config/quality-fields/${id}`, payload)).data,
  deleteQualityField: async (id) => (await api.delete(`/config/quality-fields/${id}`)).data,
  seedProfileQualityFields: async (siteId) =>
    (await api.post(`/quality/fields/seed-profile/${siteId}`)).data,
  validateQualityFormula: async (payload) =>
    (await api.post('/quality/validate-formula', payload)).data,
  getActivityAreas: async (siteId = null) =>
    (await api.get('/config/activity-areas', { params: siteId ? { site_id: siteId } : {} })).data,
  getNetworkNodes: async (siteId = null) =>
    (await api.get('/config/network-nodes', { params: siteId ? { site_id: siteId } : {} })).data,
  getGeologyBlocks: async (siteId) =>
    (await api.get(`/config/geology/site/${siteId}/blocks`)).data,
  getWashPlantNodes: async (siteId) =>
    (await api.get(`/config/washplant/site/${siteId}`)).data,
  seedDemoData: async () => {
    const res = await api.post('/config/seed-demo-data');
    clearCache();
    return res.data;
  },
};

export const settingsAPI = {
  getSiteSettings: async (siteId) => (await api.get(`/settings/site/${siteId}`)).data,
  updateSiteSettings: async (siteId, data) => {
    const res = await api.put(`/settings/site/${siteId}`, data);
    clearCache('/config/sites');
    return res.data;
  },
  getPreferences: async () => (await api.get('/settings/preferences')).data,
  updatePreferences: async (data) => (await api.put('/settings/preferences', data)).data,
};

export const calendarAPI = {
  getCalendars: async (siteId = null) =>
    (await api.get('/calendar/calendars', { params: siteId ? { site_id: siteId } : {} })).data,
  getDefault: async (siteId) =>
    (await api.get(`/calendar/site/${siteId}/default`)).data,
  createCalendar: async (payload) =>
    (await api.post('/calendar/calendars', payload)).data,
  updateCalendar: async (calendarId, payload) =>
    (await api.put(`/calendar/${calendarId}`, payload)).data,
  deleteCalendar: async (calendarId) =>
    (await api.delete(`/calendar/${calendarId}`)).data,
  generateCalendar: async (payload) =>
    (await api.post('/calendar/generate', payload)).data,
  getPeriods: async (calendarId, options = {}) =>
    (await api.get(`/calendar/${calendarId}/periods`, options)).data,
  addPeriod: async (calendarId, payload) =>
    (await api.post(`/calendar/${calendarId}/periods`, payload)).data,
  updatePeriod: async (periodId, payload) =>
    (await api.put(`/calendar/periods/${periodId}`, payload)).data,
  deletePeriod: async (periodId) =>
    (await api.delete(`/calendar/periods/${periodId}`)).data,
  splitPeriod: async (calendarId, periodId, payload) =>
    (await api.post(`/calendar/${calendarId}/periods/${periodId}/split`, payload)).data,
  mergePeriods: async (calendarId, payload) =>
    (await api.post(`/calendar/${calendarId}/periods/merge`, payload)).data,
};

export const resourcesAPI = {
  listBySite: async (siteId) =>
    (await api.get('/resources/', { params: siteId ? { site_id: siteId } : {} })).data,
  create: async (siteId, payload) =>
    (await api.post('/resources/', { site_id: siteId, ...payload })).data,
  update: async (resourceId, payload) =>
    (await api.put(`/resources/${resourceId}`, payload)).data,
  remove: async (resourceId) => (await api.delete(`/resources/${resourceId}`)).data,
};

// =============================================================================
// Pillar 4: Shift Scheduling & Workforce/Equipment Rostering (OR-Tools CP-SAT)
// =============================================================================

export const shiftSchedulingAPI = {
  getRosterOverview: async (siteId, calendarId = null, scheduleVersionId = null, config = {}) => {
    const params = {};
    if (calendarId) params.calendar_id = calendarId;
    if (scheduleVersionId) params.schedule_version_id = scheduleVersionId;
    return (
      await api.get(`/shift-scheduling/roster/${siteId}`, {
        ...config,
        params,
      })
    ).data;
  },
  solve: async (payload) => (await api.post('/shift-scheduling/solve', payload)).data,
  listTemplates: async (siteId) =>
    (await api.get('/shift-scheduling/roster-templates', { params: { site_id: siteId } })).data,
  createTemplate: async (payload) =>
    (await api.post('/shift-scheduling/roster-templates', payload)).data,
  listFatigueRules: async (siteId) =>
    (await api.get('/shift-scheduling/fatigue-rules', { params: { site_id: siteId } })).data,
  createFatigueRule: async (payload) =>
    (await api.post('/shift-scheduling/fatigue-rules', payload)).data,
  listQualifications: async (siteId) =>
    (await api.get('/shift-scheduling/qualifications', { params: { site_id: siteId } })).data,
  createQualification: async (payload) =>
    (await api.post('/shift-scheduling/qualifications', payload)).data,
  listCrews: async (siteId) =>
    (await api.get('/shift-scheduling/crews', { params: { site_id: siteId } })).data,
  createCrew: async (payload) => (await api.post('/shift-scheduling/crews', payload)).data,
  listPersonnel: async (siteId) =>
    (await api.get('/shift-scheduling/personnel', { params: { site_id: siteId } })).data,
  createPersonnel: async (payload) =>
    (await api.post('/shift-scheduling/personnel', payload)).data,
  assignQualification: async (personnelId, payload) =>
    (
      await api.post(`/shift-scheduling/personnel/${personnelId}/qualifications`, payload)
    ).data,
  listEquipmentUnits: async (siteId) =>
    (await api.get('/shift-scheduling/equipment-units', { params: { site_id: siteId } })).data,
  createEquipmentUnit: async (payload) =>
    (await api.post('/shift-scheduling/equipment-units', payload)).data,
  listWindows: async (siteId) =>
    (await api.get('/shift-scheduling/windows', { params: { site_id: siteId } })).data,
  createWindow: async (payload) => (await api.post('/shift-scheduling/windows', payload)).data,
  removeWindow: async (windowId) =>
    (await api.delete(`/shift-scheduling/windows/${windowId}`)).data,
  reassignAssignment: async (assignmentId, payload) =>
    (await api.put(`/shift-scheduling/assignments/${assignmentId}/reassign`, payload)).data,
};

// =============================================================================
// Pillar 1: Geology & Spatial Modeling
// =============================================================================

export const geologyAPI = {
  getBlocks: async (siteId) => (await api.get(`/geology/site/${siteId}/blocks`)).data,
};

export const boreholeAPI = {
  list: async (siteId, params = {}) =>
    (await api.get(`/boreholes/site/${siteId}`, { params })).data,
  listPaged: async (siteId, params = {}) =>
    (await api.get(`/boreholes/${siteId}/paged`, { params })).data,
  getScenePack: async (siteId) =>
    (await api.get(`/boreholes/${siteId}/scene-pack`)).data,
  fenceCorrelation: async (payload) =>
    (await api.post('/boreholes/fence-correlation', payload)).data,
  getQaqc: async (siteId, dtmSurfaceId = null) =>
    (
      await api.get(`/boreholes/${siteId}/qaqc`, {
        params: dtmSurfaceId ? { dtm_surface_id: dtmSurfaceId } : {},
      })
    ).data,
  getDetails: async (collarId) => (await api.get(`/boreholes/${collarId}`)).data,
  getTrace: async (collarId) => (await api.get(`/boreholes/${collarId}/trace`)).data,
  getAssays: async (collarId, field = 'Ash_ADB') =>
    (await api.get(`/boreholes/${collarId}/assays/${field}`)).data,
  getQualitySummary: async (siteId) =>
    (await api.get(`/boreholes/site/${siteId}/quality-summary`)).data,
  importFiles: async (formData) =>
    (
      await api.post('/boreholes/import', formData, {
        headers: { 'Content-Type': 'multipart/form-data' },
        timeout: 120000,
      })
    ).data,
};

export const blockModelAPI = {
  listBySite: async (siteId) => (await api.get(`/blockmodels/site/${siteId}`)).data,
  getModel: async (modelId) => (await api.get(`/blockmodels/${modelId}`)).data,
  create: async (payload) => (await api.post('/blockmodels', payload)).data,
  estimate: async (modelId, payload) =>
    (await api.post(`/blockmodels/${modelId}/estimate`, payload, { timeout: 120000 })).data,
  getVisualization: async (modelId, params = {}) =>
    (await api.get(`/blockmodels/${modelId}/blocks`, { params })).data,
  createActivityAreas: async (modelId, params) =>
    (await api.post(`/blockmodels/${modelId}/activity-areas`, null, { params })).data,
  computeVariogram: async (payload) =>
    (await api.post('/blockmodels/variogram', payload)).data,
  subblockSeams: async (modelId, payload) =>
    (await api.post(`/blockmodels/${modelId}/subblock-seams`, payload)).data,
  getSwathValidation: async (modelId, qualityField, axis = 'x', nBins = 10) =>
    (
      await api.get(`/blockmodels/${modelId}/swath-validation`, {
        params: { quality_field: qualityField, axis, n_bins: nBins },
      })
    ).data,
  interrogateReserves: async (modelId, payload) =>
    (await api.post(`/blockmodels/${modelId}/reserves`, payload)).data,
};

export const surfaceAPI = {
  listBySite: async (siteId) => (await api.get(`/surfaces/site/${siteId}`)).data,
  get: async (surfaceId) => (await api.get(`/surfaces/${surfaceId}`)).data,
  createFromPoints: async (payload) =>
    (await api.post('/surfaces/create-from-points', payload)).data,
  importFile: async (formData) =>
    (
      await api.post('/surfaces/import/file', formData, {
        headers: { 'Content-Type': 'multipart/form-data' },
        timeout: 120000,
      })
    ).data,
  exportUrl: (surfaceId, format = 'dxf') =>
    `${API_BASE_URL}/surfaces/${surfaceId}/export?format=${encodeURIComponent(format)}`,
  downloadExport: async (surfaceId, format = 'dxf') => {
    const resp = await api.get(`/surfaces/${surfaceId}/export`, {
      params: { format },
      responseType: 'blob',
    });
    const cd = resp?.headers?.['content-disposition'] || resp?.headers?.['Content-Disposition'] || '';
    const match = /filename="?([^";]+)"?/i.exec(cd);
    const filename = match?.[1] || `surface_${String(surfaceId).slice(0, 8)}.${format}`;
    const url = URL.createObjectURL(resp.data);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
    return filename;
  },
  queryElevation: async (surfaceId, x, y) =>
    (await api.get(`/surfaces/${surfaceId}/query`, { params: { x, y } })).data,
  generateContours: async (surfaceId, interval = 5) =>
    (await api.get(`/surfaces/${surfaceId}/contours`, { params: { interval } })).data,
  calculateVolume: async (payload) =>
    (await api.post('/surfaces/volume-between', payload)).data,
};

export const surfaceToolsAPI = {
  getProfile: async (payload) => (await api.post('/surface-tools/profile', payload)).data,
  clip: async (payload) => (await api.post('/surface-tools/clip', payload)).data,
  merge: async (payload) => (await api.post('/surface-tools/merge', payload)).data,
  smooth: async (payload) => (await api.post('/surface-tools/smooth', payload)).data,
  slopeAspect: async (payload) =>
    (await api.post('/surface-tools/slope-aspect', payload)).data,
};

export const cadStringAPI = {
  listBySite: async (siteId) => (await api.get(`/strings/site/${siteId}`)).data,
  getTypes: async () => (await api.get('/strings/types')).data,
  create: async (payload) => (await api.post('/strings/', payload)).data,
  update: async (stringId, payload) => (await api.put(`/strings/${stringId}`, payload)).data,
  setVertices: async (stringId, vertices) =>
    (await api.put(`/strings/${stringId}/vertices`, { vertices })).data,
  offset: async (stringId, distance, side = 'left') =>
    (
      await api.post(`/strings/${stringId}/offset`, null, {
        params: { distance, side },
      })
    ).data,
  bufferPolygon: async (stringId, distance) =>
    (
      await api.post(`/strings/${stringId}/buffer`, null, {
        params: { distance },
      })
    ).data,
  fillet: async (stringId, radiusM = 15, segments = 4) =>
    (
      await api.post(`/strings/${stringId}/fillet`, null, {
        params: { radius_m: radiusM, segments },
      })
    ).data,
  smooth: async (stringId, factor = 0.5) =>
    (await api.post(`/strings/${stringId}/smooth`, null, { params: { factor } })).data,
  simplify: async (stringId, tolerance = 2.0) =>
    (await api.post(`/strings/${stringId}/simplify`, null, { params: { tolerance } })).data,
  densify: async (stringId, maxSegment = 25.0) =>
    (await api.post(`/strings/${stringId}/densify`, null, { params: { max_segment: maxSegment } })).data,
  drape: async (stringId, surfaceId, zOffset = 0.0) =>
    (
      await api.post(`/strings/${stringId}/drape`, null, {
        params: { surface_id: surfaceId, z_offset: zOffset },
      })
    ).data,
  reverse: async (stringId) => (await api.post(`/strings/${stringId}/reverse`)).data,
  close: async (stringId) => (await api.post(`/strings/${stringId}/close`)).data,
  open: async (stringId) => (await api.post(`/strings/${stringId}/open`)).data,
  booleanOp: async (payload) => (await api.post('/strings/boolean', payload)).data,
  getMetrics: async (stringId, maxAllowedGradePct = 10.0) =>
    (
      await api.get(`/strings/${stringId}/metrics`, {
        params: { max_allowed_grade_pct: maxAllowedGradePct },
      })
    ).data,
  remove: async (stringId) => (await api.delete(`/strings/${stringId}`)).data,
  importFile: async (formData) =>
    (
      await api.post('/strings/import/file', formData, {
        headers: { 'Content-Type': 'multipart/form-data' },
        timeout: 120000,
      })
    ).data,
  exportSiteUrl: (siteId, format = 'dxf') =>
    `${API_BASE_URL}/strings/site/${siteId}/export?format=${encodeURIComponent(format)}`,
  downloadSiteExport: async (siteId, format = 'dxf', filters = {}) => {
    if (!siteId) {
      throw new Error('Select a mine site before exporting CAD strings.');
    }
    const resp = await api.get(`/strings/site/${siteId}/export`, {
      params: { format, ...filters },
      responseType: 'blob',
    });
    const cd = resp?.headers?.['content-disposition'] || resp?.headers?.['Content-Disposition'] || '';
    const match = /filename="?([^";]+)"?/i.exec(cd);
    const layerSlug = filters?.layer ? `_${String(filters.layer).replace(/[^a-zA-Z0-9_-]/g, '_')}` : '';
    const filename = match?.[1] || `cad_strings_${siteId.slice(0, 8)}${layerSlug}.${format}`;
    const url = URL.createObjectURL(resp.data);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
    return filename;
  },
};

export const pitDesignAPI = {
  projectPit: async (payload) => (await api.post('/design/project-pit', payload)).data,
  sliceBlocks: async (payload) => (await api.post('/design/slice-blocks', payload)).data,
  designDump: async (payload) => (await api.post('/design/dump-lifts', payload)).data,
  sectionSlice: async (payload) => (await api.post('/design/section-slice', payload)).data,
  generateMiningModel: async (payload) =>
    (await api.post('/design/generate-mining-model', payload, { timeout: 120000 })).data,
  cutFillVolume: async (payload) =>
    (await api.post('/design/cut-fill-volume', payload)).data,
  carvePit: async (payload) =>
    (await api.post('/design/carve-pit', payload)).data,
  generatePushbacks: async (payload) =>
    (await api.post('/design/generate-pushbacks', payload, { timeout: 120000 })).data,
  designBlastPattern: async (payload) =>
    (await api.post('/design/blast-pattern', payload)).data,
  auditRamp: async (payload) =>
    (await api.post('/design/audit-ramp', payload)).data,
  runPitOptimizer: async (payload) =>
    (await api.post('/design/pit-optimizer/run', payload, { timeout: 120000 })).data,
  materializePitShell: async (payload) =>
    (await api.post('/design/pit-optimizer/materialize', payload, { timeout: 120000 })).data,
};

export const geologyStudioAPI = {
  listSeams: async (siteId) => (await api.get(`/geology/site/${siteId}/seams`)).data,
  composite: async (payload) => (await api.post('/geology/composite', payload)).data,
  buildSeamSurfaces: async (payload) => (await api.post('/geology/seams/build', payload)).data,
  buildStratigraphy: async (payload) =>
    (await api.post('/geology/stratigraphy/build', payload, { timeout: 120000 })).data,
  getStratigraphySummary: async (siteId) =>
    (await api.get(`/geology/site/${siteId}/stratigraphy/summary`)).data,
  getSurfaceHeatmap: async (siteId, attribute = 'strip_ratio', seamName = null) =>
    (
      await api.get(`/geology/site/${siteId}/surface-heatmap`, {
        params: { attribute, ...(seamName ? { seam_name: seamName } : {}) },
      })
    ).data,
  generateContours: async (payload) =>
    (await api.post('/geology/contours', payload)).data,
  evaluatePolygonReserves: async (payload) =>
    (await api.post('/geology/reserves/evaluate-polygon', payload)).data,
  evaluateGridMath: async (payload) =>
    (await api.post('/geology/grid-math', payload)).data,
  getSeamCorrelation: async (siteId, limit = 80) =>
    (await api.get(`/geology/site/${siteId}/seam-correlation`, { params: { limit } })).data,
  getQualityAnalytics: async (siteId, seamName = null, opts = {}) =>
    (
      await api.get(`/geology/site/${siteId}/quality-analytics`, {
        params: {
          ...(seamName ? { seam_name: seamName } : {}),
          ...(opts?.x_field ? { x_field: opts.x_field } : {}),
          ...(opts?.y_field ? { y_field: opts.y_field } : {}),
          ...(opts?.cutoff_field ? { cutoff_field: opts.cutoff_field } : {}),
        },
      })
    ).data,
};

export const annotationAPI = {
  listBySite: async (siteId) => (await api.get(`/annotations/site/${siteId}`)).data,
  getTypes: async () => (await api.get('/annotations/types')).data,
  create: async (payload) => (await api.post('/annotations', payload)).data,
  remove: async (annotationId) =>
    (await api.delete(`/annotations/${annotationId}`)).data,
};

export const crsAPI = {
  getSystems: async () => (await api.get('/crs/systems')).data,
  transform: async (payload) => (await api.post('/crs/transform', payload)).data,
  detect: async (lon, lat) =>
    (await api.get('/crs/detect', { params: { lon, lat } })).data,
};

export const fileFormatAPI = {
  listFormats: async () => (await api.get('/files/formats')).data,
  previewDxf: async (formData) =>
    (
      await api.post('/files/parse/dxf/preview', formData, {
        headers: { 'Content-Type': 'multipart/form-data' },
      })
    ).data,
};

export const rasterAPI = {
  getFormats: async () => (await api.get('/raster/formats')).data,
  getCapabilities: async () => (await api.get('/raster/capabilities')).data,
  listBySite: async (siteId) => (await api.get(`/raster/site/${siteId}`)).data,
  upload: async (formData) =>
    (
      await api.post('/raster/upload', formData, {
        headers: { 'Content-Type': 'multipart/form-data' },
        timeout: 120000,
      })
    ).data,
  imageUrl: (rasterId) => `${API_BASE_URL}/raster/${rasterId}/image`,
  remove: async (rasterId) => (await api.delete(`/raster/${rasterId}`)).data,
  getMetadata: async (filePath) =>
    (await api.get('/raster/metadata', { params: { file_path: filePath } })).data,
};

// =============================================================================
// Pillar 2: Production Scheduling & Optimization
// =============================================================================

export const scheduleAPI = {
  listVersions: async (siteId = null) =>
    siteId
      ? (await api.get(`/schedule/site/${siteId}/versions`)).data
      : (await api.get('/schedule/versions')).data,
  getVersion: async (versionId) => (await api.get(`/schedule/versions/${versionId}`)).data,
  createVersion: async (siteId, name) =>
    (await api.post('/schedule/versions', { site_id: siteId, name })).data,
  forkVersion: async (versionId, newName = null) =>
    (
      await api.post(`/schedule/versions/${versionId}/fork`, null, {
        params: newName ? { new_name: newName } : {},
      })
    ).data,
  publishVersion: async (versionId) =>
    (await api.post(`/schedule/versions/${versionId}/publish`)).data,
  getTasks: async (versionId) =>
    (await api.get(`/schedule/versions/${versionId}/tasks`)).data,
  createTask: async (versionId, payload) =>
    (await api.post(`/schedule/versions/${versionId}/tasks`, payload)).data,
  updateTask: async (taskId, payload) =>
    (await api.put(`/schedule/tasks/${taskId}`, payload)).data,
  deleteTask: async (taskId) => (await api.delete(`/schedule/tasks/${taskId}`)).data,
  compareVersions: async (versionIds) =>
    (
      await api.get('/schedule/versions/compare', {
        params: {
          version_ids: Array.isArray(versionIds) ? versionIds.join(',') : versionIds,
        },
      })
    ).data,
  getDiagnostics: async (versionId) =>
    (await api.get(`/schedule/versions/${versionId}/diagnostics`)).data,
  getPlayback4D: async (versionId, config = {}) =>
    (await api.get(`/schedule/versions/${versionId}/playback-4d`, config)).data,
  getEopSurface: async (versionId, periodId, config = {}) =>
    (await api.get(`/schedule/versions/${versionId}/eop-surface/${periodId}`, config)).data,
};

export const haulageAPI = {
  listTrucks: async () => (await api.get('/haulage/trucks')).data,
  evaluateRoute: async (payload) => (await api.post('/haulage/evaluate-route', payload)).data,
  fleetSizing: async (payload) => (await api.post('/haulage/fleet-sizing', payload)).data,
};

export const optimizationAPI = {
  runFast: async (payload) => (await api.post('/optimization/run-fast', payload)).data,
  runFull: async (payload) => (await api.post('/optimization/run-full', payload)).data,
  submitJob: async (payload) => (await api.post('/optimization/jobs', payload)).data,
  getJob: async (jobId) => (await api.get(`/optimization/jobs/${jobId}`)).data,
  cancelJob: async (jobId) => (await api.post(`/optimization/jobs/${jobId}/cancel`)).data,
  getStatus: async (requestId) =>
    (await api.get(`/optimization/status/${requestId}`)).data,
  getExplanations: async (versionId) =>
    (await api.get(`/optimization/explanations/${versionId}`)).data,
  getDiagnostics: async (versionId) =>
    (await api.get(`/optimization/diagnostics/${versionId}`)).data,
};

export const planningHorizonAPI = {
  listBySite: async (siteId) =>
    (await api.get(`/planning-horizons/site/${siteId}`)).data,
  create: async (payload) => (await api.post('/planning-horizons', payload)).data,
  getTargets: async (horizonId) =>
    (await api.get(`/planning-horizons/${horizonId}/targets`)).data,
};

export const precedenceAPI = {
  listBySite: async (siteId) => (await api.get(`/precedence/rules/site/${siteId}`)).data,
  create: async (payload) => (await api.post('/precedence/rules', payload)).data,
  autoGenerate: async (payload) => (await api.post('/precedence/auto-generate', payload)).data,
  validate: async (siteId) => (await api.get(`/precedence/validate/site/${siteId}`)).data,
};

// =============================================================================
// Pillar 3: Material Flow, Blending & Wash Plant
// =============================================================================

export const flowAPI = {
  listNetworks: async (siteId) => (await api.get(`/flow/networks/${siteId}`)).data,
  getNetworkFull: async (networkId) =>
    (await api.get(`/flow/networks/${networkId}/full`)).data,
  createNetwork: async (siteId, name, description = null) =>
    (
      await api.post('/flow/networks', null, {
        params: { site_id: siteId, name, ...(description ? { description } : {}) },
      })
    ).data,
  addNode: async (networkId, payload) =>
    (await api.post(`/flow/networks/${networkId}/nodes`, payload)).data,
  addArc: async (networkId, payload) =>
    (await api.post(`/flow/networks/${networkId}/arcs`, payload)).data,
  createArc: async (networkId, payload) =>
    (await api.post(`/flow/networks/${networkId}/arcs`, payload)).data,
  updateArc: async (arcId, payload) => (await api.put(`/flow/arcs/${arcId}`, payload)).data,
  deleteArc: async (arcId) => (await api.delete(`/flow/arcs/${arcId}`)).data,
  getArcObjectives: async (arcId) => (await api.get(`/flow/arcs/${arcId}/objectives`)).data,
  addArcObjective: async (arcId, payload) =>
    (await api.post(`/flow/arcs/${arcId}/objectives`, payload)).data,
  deleteObjective: async (objectiveId) =>
    (await api.delete(`/flow/objectives/${objectiveId}`)).data,
  simulateCircuit: async (payload, nodeId = null) =>
    (
      await api.post(
        nodeId ? `/flow/wash-plants/${nodeId}/simulate-circuit` : '/flow/wash-plants/simulate-circuit',
        payload
      )
    ).data,
  listProcessingCircuits: async (siteId) =>
    (await api.get(`/flow/processing-circuits/site/${siteId}`)).data,
  createProcessingCircuit: async (payload) =>
    (await api.post('/flow/processing-circuits', payload)).data,
  deleteProcessingCircuit: async (circuitId) =>
    (await api.delete(`/flow/processing-circuits/${circuitId}`)).data,
  simulateProcessingCircuit: async (payload) =>
    (await api.post('/flow/processing-circuits/simulate', payload)).data,
  saveLayout: async (networkId, layout) =>
    (await api.put(`/flow/networks/${networkId}/layout`, layout)).data,
  optimizeFlow: async (payload) => (await api.post('/flow/optimize', payload)).data,
  getFlowResults: async (scheduleVersionId) =>
    (await api.get(`/flow/results/${scheduleVersionId}`)).data,
};

export const stockpileAPI = {
  list: async (siteId = null) =>
    (await api.get('/stockpiles', { params: siteId ? { site_id: siteId } : {} })).data,
  getBalances: async (nodeId, scheduleVersionId, periodId = null) =>
    (
      await api.get(
        periodId
          ? `/stockpiles/${nodeId}/balance/${scheduleVersionId}/${periodId}`
          : `/stockpiles/${nodeId}/balance/${scheduleVersionId}`
      )
    ).data,
};

export const stagedStockpileAPI = {
  getByNode: async (nodeId) => (await api.get(`/staged-stockpiles/${nodeId}`)).data,
  listPiles: async (nodeId) => (await api.get(`/staged-stockpiles/${nodeId}/piles`)).data,
};

export const qualityAPI = {
  listFields: async (siteId = null) =>
    (await api.get('/quality/fields', { params: siteId ? { site_id: siteId } : {} })).data,
  getSpecs: async (siteId) => (await api.get(`/quality/site/${siteId}/specs`)).data,
  calculateBlend: async (payload) =>
    (await api.post('/quality/calculate-blend', payload)).data,
  simulate: async (payload) => (await api.post('/quality/simulate', payload)).data,
};

export const washTableAPI = {
  listBySite: async (siteId) => (await api.get(`/wash-plants/tables/site/${siteId}`)).data,
  getTable: async (tableId) => (await api.get(`/wash-plants/tables/${tableId}`)).data,
  createTable: async (payload) => (await api.post('/wash-plants/tables', payload)).data,
  importCsv: async (tableId, formData) =>
    (
      await api.post(`/wash-plants/tables/${tableId}/import-csv`, formData, {
        headers: { 'Content-Type': 'multipart/form-data' },
      })
    ).data,
};

export const demandAPI = {
  listSchedules: async (siteId) => (await api.get(`/demand/schedule/site/${siteId}`)).data,
  listOrders: async (siteId) => (await api.get(`/demand/orders/site/${siteId}`)).data,
};

// =============================================================================
// Reporting & CSV Export
// =============================================================================

export const reportingAPI = {
  getTypes: async () => (await api.get('/reporting/types')).data,
  getDashboard: async (scheduleVersionId) =>
    (await api.get(`/reporting/dashboard/${scheduleVersionId}`)).data,
  getProductionSummary: async (scheduleVersionId) =>
    (await api.get(`/reporting/summary/production/${scheduleVersionId}`)).data,
  exportReport: async (format, reportType, payload) =>
    (
      await api.post(`/reporting/export/${format}/${reportType}`, payload, {
        responseType: format === 'pdf' ? 'blob' : 'text',
      })
    ).data,
  getExecutivePack: async (siteId, scheduleVersionId = null, format = 'json') =>
    (
      await api.get(`/reporting/site/${siteId}/executive-pack`, {
        params: {
          ...(scheduleVersionId ? { schedule_version_id: scheduleVersionId } : {}),
          format,
        },
        responseType: format === 'json' ? 'json' : 'text',
      })
    ).data,
  generateComplianceReport: async (siteId, payload) =>
    (
      await api.post(`/reporting/site/${siteId}/compliance-report`, payload, {
        responseType: payload?.format && payload.format !== 'json' ? 'text' : 'json',
      })
    ).data,
};

export const reconciliationAPI = {
  surveyDeplete: async (payload) =>
    (await api.post('/reconciliation/survey-deplete', payload)).data,
  importActualsCsv: async (siteId, formData) =>
    (
      await api.post('/reconciliation/actuals-import', formData, {
        params: { site_id: siteId },
        headers: { 'Content-Type': 'multipart/form-data' },
      })
    ).data,
  getKpis: async (siteId, scheduleVersionId = null) =>
    (
      await api.get(`/reconciliation/site/${siteId}/kpis`, {
        params: scheduleVersionId ? { schedule_version_id: scheduleVersionId } : {},
      })
    ).data,
  adjustStockpile: async (payload) =>
    (await api.post('/reconciliation/stockpile-adjust', payload)).data,
};

export const adminAPI = {
  listUsers: async () => (await api.get('/admin/users')).data,
  createUser: async (payload) => (await api.post('/admin/users', payload)).data,
  updateUserRole: async (userId, role) =>
    (await api.put(`/admin/users/${userId}/role`, { role })).data,
  getAuditLogs: async (limit = 50) =>
    (await api.get('/admin/audit-logs', { params: { limit } })).data,
  getSystemHealth: async () => (await api.get('/admin/system-health')).data,
};

export const budgetAPI = {
  listScenarios: async (siteId, config = {}) =>
    (await api.get(`/budget/site/${siteId}/scenarios`, config)).data,
  createScenario: async (siteId, payload, config = {}) =>
    (await api.post(`/budget/site/${siteId}/scenarios`, payload, config)).data,
  updateScenario: async (scenarioId, payload, config = {}) =>
    (await api.put(`/budget/scenarios/${scenarioId}`, payload, config)).data,
  deleteScenario: async (scenarioId, config = {}) =>
    (await api.delete(`/budget/scenarios/${scenarioId}`, config)).data,
  evaluate: async (scenarioId, config = {}) =>
    (await api.post(`/budget/scenarios/${scenarioId}/evaluate`, null, config)).data,
  exportReport: async (scenarioId, format = 'csv', config = {}) =>
    (
      await api.get(`/budget/scenarios/${scenarioId}/export`, {
        responseType: 'text',
        ...config,
        params: { format, ...(config?.params || {}) },
      })
    ).data,
  runMonteCarlo: async (scenarioId, payload = { iterations: 1000 }, config = {}) =>
    (await api.post(`/budget/scenarios/${scenarioId}/monte-carlo`, payload, { timeout: 60000, ...config })).data,
  compareScenarios: async (siteId, config = {}) =>
    (await api.post(`/budget/site/${siteId}/compare`, null, config)).data,
};

export const csvExportAPI = {
  listTemplates: async () => (await api.get('/csv/templates')).data,
};

export const scheduleExportAPI = {
  listFormats: async (versionId) =>
    (await api.get(`/schedule/versions/${versionId}/export/formats`)).data,
  fetchExportBlob: async (versionId, format, params = {}, config = {}) =>
    api.get(`/schedule/versions/${versionId}/export`, {
      ...config,
      params: { format, ...params },
      responseType: 'blob',
      timeout: 120000,
    }),
  downloadExport: async (versionId, format, params = {}, config = {}) => {
    const resp = await api.get(`/schedule/versions/${versionId}/export`, {
      ...config,
      params: { format, ...params },
      responseType: 'blob',
      timeout: 120000,
    });
    const cd = resp?.headers?.['content-disposition'] || resp?.headers?.['Content-Disposition'] || '';
    const match = /filename="?([^";]+)"?/i.exec(cd);
    const extMap = {
      html_deck: 'html',
      pdf: 'pdf',
      xlsx: 'xlsx',
      dxf: 'dxf',
      geojson: 'geojson',
      msp_xml: 'xml',
      csv_zip: 'zip',
    };
    const filename = match?.[1] || `schedule_${String(versionId).slice(0, 8)}.${extMap[format] || format}`;
    const url = URL.createObjectURL(resp.data);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
    return filename;
  },
};

export default api;
