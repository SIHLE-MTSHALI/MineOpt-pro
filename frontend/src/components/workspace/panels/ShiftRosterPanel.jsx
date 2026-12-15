import React, { useEffect, useState } from 'react';
import { Users } from 'lucide-react';
import { calendarAPI, resourcesAPI } from '../../../services/api';
import { useSite } from '../../../context/SiteContext';

export default function ShiftRosterPanel() {
  const { currentSiteId } = useSite();
  const [resources, setResources] = useState([]);
  const [calendars, setCalendars] = useState([]);

  useEffect(() => {
    if (!currentSiteId) {
      return undefined;
    }
    let cancelled = false;
    Promise.allSettled([
      resourcesAPI.listBySite(currentSiteId),
      calendarAPI.getCalendars(currentSiteId),
    ]).then(([resOut, calOut]) => {
      if (cancelled) return;
      setResources(resOut.status === 'fulfilled' && Array.isArray(resOut.value) ? resOut.value : []);
      setCalendars(calOut.status === 'fulfilled' && Array.isArray(calOut.value) ? calOut.value : []);
    });
    return () => {
      cancelled = true;
    };
  }, [currentSiteId]);

  const visibleResources = currentSiteId ? resources : [];
  const visibleCalendars = currentSiteId ? calendars : [];

  return (
    <div className="flex h-full flex-col bg-[var(--surface-1)] text-[var(--text-primary)] text-xs">
      <div className="flex items-center justify-between border-b border-[var(--border-hairline)] px-3 py-1.5">
        <span className="flex items-center gap-2 font-medium">
          <Users className="h-3.5 w-3.5 text-[var(--accent-primary)]" />
          Shift & Crew Roster
        </span>
        <span className="text-[11px] text-[var(--text-muted)] tabular-nums">
          {visibleResources.length} equipment fleets · {visibleCalendars.length} calendars
        </span>
      </div>

      <div className="flex-1 overflow-auto p-3">
        {visibleResources.length === 0 ? (
          <div className="flex h-full items-center justify-center text-[var(--text-muted)]">
            No fleet resources registered for shift rostering yet.
          </div>
        ) : (
          <table className="w-full border-collapse text-left text-[11px] tabular-nums">
            <thead>
              <tr className="border-b border-[var(--border-hairline)] text-[var(--text-muted)]">
                <th className="py-1 px-2 font-medium">Resource Fleet</th>
                <th className="py-1 px-2 font-medium">Type</th>
                <th className="py-1 px-2 font-medium text-right">Base Rate</th>
                <th className="py-1 px-2 font-medium">Shift Roster Readiness</th>
              </tr>
            </thead>
            <tbody>
              {visibleResources.map((r) => (
                <tr key={r.resource_id} className="border-b border-[var(--border-hairline)]">
                  <td className="py-1.5 px-2 font-medium">{r.name}</td>
                  <td className="py-1.5 px-2 text-[var(--text-secondary)]">{r.resource_type}</td>
                  <td className="py-1.5 px-2 text-right">
                    {r.base_rate ?? '—'} {r.base_rate_units || ''}
                  </td>
                  <td className="py-1.5 px-2 text-[var(--text-muted)]">
                    Awaiting Milestone 4 OR-Tools crew assignment
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
