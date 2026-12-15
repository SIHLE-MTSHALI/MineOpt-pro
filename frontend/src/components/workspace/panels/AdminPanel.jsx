import React, { useCallback, useEffect, useState } from 'react';
import {
  Download,
  FileText,
  Server,
  ShieldCheck,
  UserPlus,
} from 'lucide-react';
import { adminAPI, reportingAPI } from '../../../services/api';
import { useSite } from '../../../context/SiteContext';
import { useToast } from '../../../context/ToastContext';
import { useWorkspaceStore } from '../../../store/workspaceStore';

export default function AdminPanel() {
  const { currentSiteId } = useSite();
  const { showToast } = useToast();
  const activeScheduleVersionId = useWorkspaceStore((s) => s.activeScheduleVersionId);

  const [users, setUsers] = useState([]);
  const [auditLogs, setAuditLogs] = useState([]);
  const [health, setHealth] = useState(null);
  const [packPreview, setPackPreview] = useState(null);

  const [newUsername, setNewUsername] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [newRole, setNewRole] = useState('planner');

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

  return (
    <div className="flex h-full flex-col bg-[var(--surface-1)] text-[var(--text-primary)] text-xs">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-hairline)] px-3 py-1.5">
        <div className="flex items-center gap-2">
          <ShieldCheck className="h-3.5 w-3.5 text-[var(--accent-primary)]" />
          <span className="font-medium">Enterprise Admin, RBAC Audit &amp; Executive Reporting</span>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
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

      {/* Main Content */}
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
              <div className="font-semibold text-emerald-400">
                Executive Pack — {packPreview.site?.name}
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
    </div>
  );
}
