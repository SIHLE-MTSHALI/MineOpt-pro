import React, { useCallback, useEffect, useState } from 'react';
import {
  CheckCircle2,
  Download,
  FileSpreadsheet,
  FileText,
  Printer,
  Server,
  ShieldCheck,
  UserPlus,
} from 'lucide-react';
import api, { adminAPI, reportingAPI } from '../../../services/api';
import { useSite } from '../../../context/SiteContext';
import { useToast } from '../../../context/ToastContext';
import { useWorkspaceStore } from '../../../store/workspaceStore';
import { BrandMark } from '../../common/BrandLogo';
import ReportPrintModal from '../../common/ReportPrintModal';

const ADMIN_TABS = [
  { id: 'overview', label: 'Governance & Executive Pack' },
  { id: 'compliance', label: 'SAMREC / JORC Compliance Report' },
];

export default function AdminPanel() {
  const { currentSiteId } = useSite();
  const { showToast } = useToast();
  const activeScheduleVersionId = useWorkspaceStore((s) => s.activeScheduleVersionId);
  const activeSubTabIntent = useWorkspaceStore((s) => s.activeSubTabIntent);

  const [subTab, setSubTab] = useState('overview');

  useEffect(() => {
    if (activeSubTabIntent?.mode === 'admin' && activeSubTabIntent?.subTab) {
      setSubTab(activeSubTabIntent.subTab);
    }
  }, [activeSubTabIntent]);
  const [users, setUsers] = useState([]);
  const [auditLogs, setAuditLogs] = useState([]);
  const [health, setHealth] = useState(null);
  const [packPreview, setPackPreview] = useState(null);
  const [printState, setPrintState] = useState({ open: false, loading: false, error: null, htmlContent: '' });

  const [newUsername, setNewUsername] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [newRole, setNewRole] = useState('planner');

  // SAMREC (2016) / SANS 10320 & JORC (2012) Compliance Studio State
  const [standard, setStandard] = useState('DUAL_JORC_SAMREC');
  const [cpName, setCpName] = useState('Lead Competent Person');
  const [cpBody, setCpBody] = useState('SACNASP / SAIMM / AusIMM');
  const [cpRegNum, setCpRegNum] = useState('400912/18');
  const [cpCompany, setCpCompany] = useState('MineOpt Technical Advisory');
  const [attrPct, setAttrPct] = useState('100');
  const [geoLossPct, setGeoLossPct] = useState('5.0');
  const [rpeeeStmt, setRpeeeStmt] = useState('');
  const [complianceReport, setComplianceReport] = useState(null);
  const [generatingComp, setGeneratingComp] = useState(false);

  const loadAll = useCallback(async () => {
    const [uRes, aRes, hRes] = await Promise.allSettled([
      adminAPI.listUsers(),
      adminAPI.getAuditLogs(40),
      adminAPI.getSystemHealth(),
    ]);
    if (uRes.status === 'fulfilled' && Array.isArray(uRes.value)) setUsers(uRes.value);
    if (aRes.status === 'fulfilled' && Array.isArray(aRes.value)) setAuditLogs(aRes.value);
    if (hRes.status === 'fulfilled') setHealth(hRes.value);
  }, []);

  useEffect(() => {
    let cancelled = false;
    Promise.allSettled([
      adminAPI.listUsers(),
      adminAPI.getAuditLogs(40),
      adminAPI.getSystemHealth(),
    ]).then(([uRes, aRes, hRes]) => {
      if (cancelled) return;
      if (uRes.status === 'fulfilled' && Array.isArray(uRes.value)) setUsers(uRes.value);
      if (aRes.status === 'fulfilled' && Array.isArray(aRes.value)) setAuditLogs(aRes.value);
      if (hRes.status === 'fulfilled') setHealth(hRes.value);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  const handleCreateUser = async (e) => {
    e.preventDefault();
    if (!newUsername.trim() || newPassword.length < 8) {
      showToast('Username and password (>=8 chars) required', 'error');
      return;
    }
    try {
      await adminAPI.createUser({
        username: newUsername.trim(),
        password: newPassword,
        role: newRole,
      });
      setNewUsername('');
      setNewPassword('');
      await loadAll();
      showToast(`Created user "${newUsername.trim()}" (${newRole})`, 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || 'User creation failed', 'error');
    }
  };

  const handleRoleChange = async (userId, role) => {
    try {
      await adminAPI.updateUserRole(userId, role);
      await loadAll();
      showToast(`Updated role to ${role}`, 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Role update failed', 'error');
    }
  };

  const handlePreviewExecutivePack = async () => {
    if (!currentSiteId) return;
    try {
      const data = await reportingAPI.getExecutivePack(
        currentSiteId,
        activeScheduleVersionId,
        'json'
      );
      setPackPreview(data);
      showToast('Executive Mine Plan Pack generated', 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Failed to generate Executive Pack', 'error');
    }
  };

  const handleDownloadExecutivePack = async (fmt) => {
    if (!currentSiteId) return;
    try {
      const blobOrText = await reportingAPI.getExecutivePack(
        currentSiteId,
        activeScheduleVersionId,
        fmt
      );
      const blob = new Blob([blobOrText], {
        type: fmt === 'html' ? 'text/html;charset=utf-8' : 'text/csv;charset=utf-8',
      });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `executive_pack_${currentSiteId.slice(0, 8)}.${fmt}`;
      a.click();
      URL.revokeObjectURL(url);
      showToast(`Downloaded Executive Pack (.${fmt})`, 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || `Failed to download .${fmt} pack`, 'error');
    }
  };

  const buildCompliancePayload = (format = 'json') => ({
    standard,
    format,
    schedule_version_id: activeScheduleVersionId || null,
    cp_metadata: {
      cp_name: cpName,
      cp_registration_body: cpBody,
      cp_registration_number: cpRegNum,
      company_name: cpCompany,
      attribution_pct: Number(attrPct) || 100,
    },
    modifying_overrides: {
      geological_loss_pct: Number(geoLossPct) || 5.0,
      ...(rpeeeStmt.trim() ? { rpeee_statement: rpeeeStmt.trim() } : {}),
    },
  });

  const requestComplianceReport = async (fmt = 'json') => {
    const payload = buildCompliancePayload(fmt);
    if (typeof reportingAPI?.generateComplianceReport === 'function') {
      return reportingAPI.generateComplianceReport(currentSiteId, payload);
    }
    const resp = await api.post(`/reporting/site/${currentSiteId}/compliance-report`, payload, {
      responseType: fmt !== 'json' ? 'text' : 'json',
    });
    return resp.data;
  };

  const handleGenerateCompliance = async () => {
    if (!currentSiteId) {
      showToast('Select a mine site first to compile a compliance report', 'warning');
      return;
    }
    setGeneratingComp(true);
    try {
      const res = await requestComplianceReport('json');
      setComplianceReport(res);
      showToast('SAMREC / JORC Compliance Report compiled cleanly', 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Failed to generate compliance report', 'error');
    } finally {
      setGeneratingComp(false);
    }
  };

  const downloadComplianceFile = (content, fmt) => {
    const mime =
      fmt === 'html'
        ? 'text/html;charset=utf-8'
        : fmt === 'csv'
          ? 'text/csv;charset=utf-8'
          : 'application/json;charset=utf-8';
    const blob = new Blob([content], { type: mime });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `samrec_jorc_report_${currentSiteId.slice(0, 8)}.${fmt}`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  };

  const handleExportCompliance = async (fmt, openForPrint = false) => {
    if (!currentSiteId) {
      showToast('Select a mine site first to export a compliance report', 'warning');
      return;
    }
    if (openForPrint && fmt === 'html') {
      setPrintState({ open: true, loading: true, error: null, htmlContent: '' });
      try {
        const data = await requestComplianceReport('html');
        setPrintState({ open: true, loading: false, error: null, htmlContent: data });
      } catch (err) {
        const msg = err?.response?.data?.detail || err?.message || 'Failed to prepare printable compliance report.';
        setPrintState({ open: true, loading: false, error: msg, htmlContent: '' });
        showToast(msg, 'error');
      }
      return;
    }
    try {
      const data = await requestComplianceReport(fmt);
      const content = fmt === 'json' ? JSON.stringify(data, null, 2) : data;
      downloadComplianceFile(content, fmt);
      showToast(`Exported Compliance Report (.${fmt.toUpperCase()})`, 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || `Failed to export .${fmt} report`, 'error');
    }
  };

  return (
    <div className="flex h-full flex-col bg-[var(--surface-1)] text-[var(--text-primary)] text-xs">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-hairline)] px-3 py-1.5">
        <div className="flex flex-wrap items-center gap-2">
          <BrandMark size={16} />
          <ShieldCheck className="h-3.5 w-3.5 text-[var(--accent-primary)]" />
          <span className="font-medium">Admin &amp; Compliance Reports</span>
          <div className="flex items-center gap-0.5 rounded-md border border-[var(--border-hairline)] bg-[var(--surface-0)] p-0.5">
            {ADMIN_TABS.map((t) => (
              <button
                key={t.id}
                type="button"
                onClick={() => setSubTab(t.id)}
                className={`rounded px-2 py-0.5 text-[11px] font-medium transition-colors ${
                  subTab === t.id
                    ? 'bg-[var(--accent-primary)] text-white'
                    : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
                }`}
              >
                {t.label}
              </button>
            ))}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {subTab === 'overview' ? (
            <>
              <button
                type="button"
                onClick={() => {
                  setSubTab('compliance');
                  handleGenerateCompliance();
                }}
                disabled={!currentSiteId}
                className="inline-flex h-6 items-center gap-1 rounded border border-amber-500/40 bg-amber-500/15 px-2 text-[11px] font-medium text-amber-300 hover:bg-amber-500/25 disabled:opacity-40"
              >
                <FileSpreadsheet className="h-3 w-3" /> Open SAMREC / JORC Studio
              </button>
              <button
                type="button"
                onClick={handlePreviewExecutivePack}
                disabled={!currentSiteId}
                className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 text-[11px] hover:bg-[var(--surface-3)] disabled:opacity-40"
              >
                <FileText className="h-3 w-3 text-sky-400" /> Preview Executive Pack
              </button>
              <button
                type="button"
                onClick={() => handleDownloadExecutivePack('html')}
                disabled={!currentSiteId}
                className="inline-flex h-6 items-center gap-1 rounded bg-[var(--accent-primary)] px-2.5 text-[11px] font-medium text-white hover:bg-[var(--accent-hover)] disabled:opacity-40"
              >
                <Download className="h-3 w-3" /> Export HTML Pack
              </button>
              <button
                type="button"
                onClick={() => handleDownloadExecutivePack('csv')}
                disabled={!currentSiteId}
                className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 text-[11px] hover:bg-[var(--surface-3)] disabled:opacity-40"
              >
                <Download className="h-3 w-3" /> Export CSV Pack
              </button>
            </>
          ) : (
            <>
              <button
                type="button"
                onClick={handleGenerateCompliance}
                disabled={!currentSiteId || generatingComp}
                className="inline-flex h-6 items-center gap-1 rounded bg-[var(--accent-primary)] px-2.5 text-[11px] font-medium text-white hover:bg-[var(--accent-hover)] disabled:opacity-40"
              >
                <FileSpreadsheet className="h-3 w-3" />
                {generatingComp ? 'Compiling…' : 'Generate Compliance Report'}
              </button>
              <button
                type="button"
                onClick={() => handleExportCompliance('html', true)}
                disabled={!currentSiteId}
                className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 text-[11px] hover:bg-[var(--surface-3)] disabled:opacity-40"
              >
                <Printer className="h-3 w-3 text-sky-400" /> Print / Save PDF
              </button>
              <button
                type="button"
                onClick={() => handleExportCompliance('html', false)}
                disabled={!currentSiteId}
                className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 text-[11px] hover:bg-[var(--surface-3)] disabled:opacity-40"
              >
                <Download className="h-3 w-3" /> HTML
              </button>
              <button
                type="button"
                onClick={() => handleExportCompliance('csv')}
                disabled={!currentSiteId}
                className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 text-[11px] hover:bg-[var(--surface-3)] disabled:opacity-40"
              >
                <Download className="h-3 w-3" /> CSV
              </button>
              <button
                type="button"
                onClick={() => handleExportCompliance('json')}
                disabled={!currentSiteId}
                className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 text-[11px] hover:bg-[var(--surface-3)] disabled:opacity-40"
              >
                <Download className="h-3 w-3" /> JSON
              </button>
            </>
          )}
        </div>
      </div>

      {/* System Health Bar */}
      <div className="flex flex-wrap items-center gap-4 border-b border-[var(--border-hairline)] bg-[var(--surface-0)]/50 px-3 py-1 text-[11px] tabular-nums">
        <span className="flex items-center gap-1">
          <Server className="h-3 w-3 text-emerald-400" />
          Engine: <strong className="uppercase">{health?.database_dialect || 'sqlite'}</strong>
        </span>
        <span>Sites: <strong>{health?.counts?.sites ?? 0}</strong></span>
        <span>Boreholes: <strong>{health?.counts?.boreholes ?? 0}</strong></span>
        <span>Tasks: <strong>{health?.counts?.tasks ?? 0}</strong></span>
        <span>Actuals: <strong>{health?.counts?.actual_records ?? 0}</strong></span>
        <span className="ml-auto text-[var(--text-muted)]">
          ECW Support:{' '}
          <strong className={health?.raster_capabilities?.ecw_readable ? 'text-emerald-400' : 'text-amber-400'}>
            {health?.raster_capabilities?.ecw_readable ? 'Read-Only Active (GDAL ECW)' : 'Checking GDAL bridge'}
          </strong>
        </span>
      </div>

      {/* Sub-Tab 1: Governance & Executive Pack */}
      {subTab === 'overview' && (
        <div className="flex-1 min-h-0 grid grid-cols-1 lg:grid-cols-2 gap-3 overflow-auto p-3">
          {/* RBAC Users */}
          <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/40 p-2.5 flex flex-col space-y-2">
            <div className="font-semibold">Users &amp; Role-Based Access Control ({users.length})</div>
            <form onSubmit={handleCreateUser} className="grid grid-cols-4 gap-1.5 text-[11px]">
              <input
                type="text"
                placeholder="Username"
                value={newUsername}
                onChange={(e) => setNewUsername(e.target.value)}
                className="h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-2"
              />
              <input
                type="password"
                placeholder="Password (8+)"
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
                className="h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-2"
              />
              <select
                value={newRole}
                onChange={(e) => setNewRole(e.target.value)}
                className="h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-1.5"
              >
                <option value="admin">Admin</option>
                <option value="planner">Planner</option>
                <option value="geologist">Geologist</option>
                <option value="viewer">Viewer</option>
              </select>
              <button
                type="submit"
                className="inline-flex h-6 items-center justify-center gap-1 rounded bg-[var(--accent-primary)] px-2 font-medium text-white"
              >
                <UserPlus className="h-3 w-3" /> Add User
              </button>
            </form>

            <div className="overflow-auto flex-1">
              <table className="w-full border-collapse text-left text-[11px]">
                <thead>
                  <tr className="border-b border-[var(--border-hairline)] text-[var(--text-muted)]">
                    <th className="py-1 px-2">Username</th>
                    <th className="py-1 px-2">Role</th>
                    <th className="py-1 px-2">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {users.map((u) => (
                    <tr key={u.user_id} className="border-b border-[var(--border-hairline)]/60">
                      <td className="py-1 px-2 font-medium">{u.username}</td>
                      <td className="py-1 px-2">
                        <select
                          aria-label={`Role for ${u.username}`}
                          value={u.roles?.[0] || 'planner'}
                          onChange={(e) => handleRoleChange(u.user_id, e.target.value)}
                          className="h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-1.5 text-[11px]"
                        >
                          <option value="admin">admin</option>
                          <option value="planner">planner</option>
                          <option value="geologist">geologist</option>
                          <option value="viewer">viewer</option>
                        </select>
                      </td>
                      <td className="py-1 px-2 text-emerald-400">
                        {u.is_active ? 'Active' : 'Disabled'}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          {/* Audit Logs & Executive Summary */}
          <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/40 p-2.5 flex flex-col space-y-2">
            {packPreview && (
              <div className="rounded border border-emerald-500/40 bg-emerald-500/10 p-2 text-[11px] tabular-nums space-y-0.5">
                <div className="flex items-center gap-1.5 font-semibold text-emerald-400">
                  <BrandMark size={14} />
                  <span>MINEOPT PRO Executive Pack — {packPreview.site?.name}</span>
                </div>
                <div>
                  Schedule: {packPreview.schedule?.total_tonnes?.toLocaleString()} t (SR{' '}
                  {packPreview.schedule?.stripping_ratio ?? '—'}) · Peak Fleet:{' '}
                  {packPreview.haulage?.peak_trucks_required} trucks · CHPP Product:{' '}
                  {packPreview.chpp?.total_product_tonnes?.toLocaleString()} t
                </div>
              </div>
            )}
            <div className="font-semibold">Security &amp; Engineering Audit Log ({auditLogs.length})</div>
            <div className="overflow-auto flex-1 space-y-1">
              {auditLogs.length === 0 ? (
                <div className="text-[var(--text-muted)] p-3 text-center">No audit entries logged yet.</div>
              ) : (
                auditLogs.map((log) => (
                  <div
                    key={log.audit_id}
                    className="flex items-center justify-between rounded border border-[var(--border-hairline)]/60 bg-[var(--surface-1)] px-2 py-1 text-[10px]"
                  >
                    <span>
                      <strong className="text-[var(--accent-primary)]">{log.action}</strong> ·{' '}
                      {log.username || 'system'} ({log.resource_type})
                    </span>
                    <span className="text-[var(--text-muted)] tabular-nums">
                      {log.timestamp ? log.timestamp.slice(0, 19).replace('T', ' ') : ''}
                    </span>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      )}

      {/* Sub-Tab 2: SAMREC / JORC Compliance Report Studio */}
      {subTab === 'compliance' && (
        <div className="flex-1 min-h-0 overflow-auto p-3 space-y-3">
          {/* Competent Person & Code Parameters */}
          <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/45 p-2.5 grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-7 gap-2 text-[11px]">
            <label className="block col-span-2">
              <span className="text-[var(--text-muted)]">Reporting Code Standard</span>
              <select
                aria-label="Compliance standard"
                value={standard}
                onChange={(e) => setStandard(e.target.value)}
                className="mt-0.5 h-6 w-full rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-1.5"
              >
                <option value="DUAL_JORC_SAMREC">Dual SAMREC (2016) + JORC (2012)</option>
                <option value="SAMREC_2016">SAMREC (2016) / SANS 10320:2020</option>
                <option value="JORC_2012">JORC Code (2012 Edition)</option>
              </select>
            </label>
            <label className="block">
              <span className="text-[var(--text-muted)]">Competent Person</span>
              <input value={cpName} onChange={(e) => setCpName(e.target.value)} className="mt-0.5 h-6 w-full rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-1.5" />
            </label>
            <label className="block">
              <span className="text-[var(--text-muted)]">Reg Body &amp; #</span>
              <div className="mt-0.5 flex gap-1">
                <input
                  aria-label="Registration body"
                  value={cpBody}
                  onChange={(e) => setCpBody(e.target.value)}
                  className="h-6 w-1/2 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-1"
                />
                <input
                  aria-label="Registration number"
                  value={cpRegNum}
                  onChange={(e) => setCpRegNum(e.target.value)}
                  className="h-6 w-1/2 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-1"
                />
              </div>
            </label>
            <label className="block">
              <span className="text-[var(--text-muted)]">Company</span>
              <input value={cpCompany} onChange={(e) => setCpCompany(e.target.value)} className="mt-0.5 h-6 w-full rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-1.5" />
            </label>
            <label className="block">
              <span className="text-[var(--text-muted)]">Geo Loss %</span>
              <input type="number" step="0.5" value={geoLossPct} onChange={(e) => setGeoLossPct(e.target.value)} className="mt-0.5 h-6 w-full rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-1.5 tabular-nums" />
            </label>
            <label className="block">
              <span className="text-[var(--text-muted)]">Attrib %</span>
              <input type="number" value={attrPct} onChange={(e) => setAttrPct(e.target.value)} className="mt-0.5 h-6 w-full rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-1.5 tabular-nums" />
            </label>
            <label className="block col-span-2 sm:col-span-4 lg:col-span-7">
              <span className="text-[var(--text-muted)]">Optional RPEEE Statement Override (SAMREC Cl. 20 / JORC Cl. 20)</span>
              <input
                value={rpeeeStmt}
                onChange={(e) => setRpeeeStmt(e.target.value)}
                placeholder="Auto-generated from site strip ratio, coal CV/Ash, and CHPP yield if blank…"
                className="mt-0.5 h-6 w-full rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-2"
              />
            </label>
          </div>

          {!complianceReport ? (
            <div className="rounded-lg border border-dashed border-[var(--border-hairline)] p-6 text-center text-[var(--text-muted)]">
              Click <strong>Generate Compliance Report</strong> above to compile your live SANS 10320 / SAMREC (2016) &amp; JORC (2012) Table 1 Technical Report.
            </div>
          ) : (
            <div className="space-y-3">
              {/* Waterfall Summary Strip */}
              <div className="grid grid-cols-2 sm:grid-cols-5 gap-2 text-[11px] tabular-nums">
                <div className="rounded border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2">
                  <div className="text-[9px] text-[var(--text-muted)] uppercase">GTIS (Gross In-Situ)</div>
                  <div className="text-sm font-semibold">{(complianceReport.totals.gtis_tonnes / 1e6).toFixed(2)} Mt</div>
                </div>
                <div className="rounded border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2">
                  <div className="text-[9px] text-[var(--text-muted)] uppercase">MTIS (Mineable In-Situ)</div>
                  <div className="text-sm font-semibold">{(complianceReport.totals.mtis_tonnes / 1e6).toFixed(2)} Mt</div>
                </div>
                <div className="rounded border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2">
                  <div className="text-[9px] text-[var(--text-muted)] uppercase">ROM Reserves (P+P)</div>
                  <div className="text-sm font-semibold text-amber-400">
                    {(complianceReport.totals.total_rom_reserves_tonnes / 1e6).toFixed(2)} Mt
                  </div>
                </div>
                <div className="rounded border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2">
                  <div className="text-[9px] text-[var(--text-muted)] uppercase">Saleable Product</div>
                  <div className="text-sm font-semibold text-emerald-400">
                    {(complianceReport.totals.saleable_product_tonnes / 1e6).toFixed(2)} Mt
                  </div>
                </div>
                <div className="rounded border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2">
                  <div className="text-[9px] text-[var(--text-muted)] uppercase">CHPP Yield / SR</div>
                  <div className="text-sm font-semibold text-sky-400">
                    {complianceReport.totals.chpp_yield_pct}% · {complianceReport.totals.overall_strip_ratio_bcm_t}
                  </div>
                </div>
              </div>

              {/* Seam-by-Seam Resource & Reserve Statement */}
              <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/40 p-2.5 overflow-auto">
                <div className="flex items-center justify-between mb-1.5">
                  <span className="font-semibold">Coal Resource &amp; Reserve Waterfall by Seam (Mt)</span>
                  <span className="text-[10px] text-[var(--text-muted)] font-mono">
                    SHA-256: {complianceReport.sha256_digest?.slice(0, 16)}…
                  </span>
                </div>
                <table className="w-full border-collapse text-left text-[11px] tabular-nums">
                  <thead>
                    <tr className="border-b border-[var(--border-hairline)] text-[var(--text-muted)]">
                      <th className="py-1 px-1.5">Seam</th>
                      <th className="py-1 px-1.5 text-right">GTIS</th>
                      <th className="py-1 px-1.5 text-right">TTIS</th>
                      <th className="py-1 px-1.5 text-right">Measured</th>
                      <th className="py-1 px-1.5 text-right">Indicated</th>
                      <th className="py-1 px-1.5 text-right">Inferred</th>
                      <th className="py-1 px-1.5 text-right">Proved ROM</th>
                      <th className="py-1 px-1.5 text-right">Probable ROM</th>
                      <th className="py-1 px-1.5 text-right">Saleable</th>
                      <th className="py-1 px-1.5 text-right">Ash %</th>
                      <th className="py-1 px-1.5 text-right">CV</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(complianceReport.seams || []).map((s) => (
                      <tr key={s.seam_name} className="border-b border-[var(--border-hairline)]/50">
                        <td className="py-1 px-1.5 font-medium">{s.seam_name}</td>
                        <td className="py-1 px-1.5 text-right">{(s.gtis_tonnes / 1e6).toFixed(2)}</td>
                        <td className="py-1 px-1.5 text-right">{(s.ttis_tonnes / 1e6).toFixed(2)}</td>
                        <td className="py-1 px-1.5 text-right">{(s.measured_tonnes / 1e6).toFixed(2)}</td>
                        <td className="py-1 px-1.5 text-right">{(s.indicated_tonnes / 1e6).toFixed(2)}</td>
                        <td className="py-1 px-1.5 text-right text-[var(--text-muted)]">{(s.inferred_tonnes / 1e6).toFixed(2)}</td>
                        <td className="py-1 px-1.5 text-right text-amber-400">{(s.proved_rom_tonnes / 1e6).toFixed(2)}</td>
                        <td className="py-1 px-1.5 text-right text-amber-300">{(s.probable_rom_tonnes / 1e6).toFixed(2)}</td>
                        <td className="py-1 px-1.5 text-right font-semibold text-emerald-400">{(s.saleable_tonnes / 1e6).toFixed(2)}</td>
                        <td className="py-1 px-1.5 text-right">{s.rom_ash_pct}</td>
                        <td className="py-1 px-1.5 text-right">{s.rom_cv_mj_kg}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              {/* JORC / SAMREC Table 1 Disclosure Matrix */}
              <div className="grid grid-cols-1 lg:grid-cols-2 gap-2.5">
                {(complianceReport.table_1 || []).map((sec) => (
                  <div key={sec.section_id} className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/40 p-2.5 space-y-1.5">
                    <div className="font-semibold text-[var(--accent-primary)]">{sec.title}</div>
                    {(sec.criteria || []).map((c, idx) => (
                      <div key={idx} className="rounded border border-[var(--border-hairline)]/60 bg-[var(--surface-1)] p-2 space-y-0.5">
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-medium text-[11px]">{c.criterion}</span>
                          <span className="inline-flex items-center gap-1 rounded bg-emerald-500/15 px-1.5 py-0.5 text-[9px] font-medium text-emerald-400">
                            <CheckCircle2 className="h-2.5 w-2.5" /> {c.status}
                          </span>
                        </div>
                        <p className="text-[10px] leading-relaxed text-[var(--text-secondary)]">
                          {c.commentary}
                        </p>
                      </div>
                    ))}
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
      <ReportPrintModal
        open={printState.open}
        title="SAMREC / JORC Draft Technical Memo"
        loading={printState.loading}
        error={printState.error}
        htmlContent={printState.htmlContent}
        onRetry={() => handleExportCompliance('html', true)}
        onDownloadHtml={() => downloadComplianceFile(printState.htmlContent, 'html')}
        onClose={() => setPrintState({ open: false, loading: false, error: null, htmlContent: '' })}
      />
    </div>
  );
}
