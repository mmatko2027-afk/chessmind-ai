import type { AdminPanelTabProps } from '../AdminPanel';

export function AuditTab(props: AdminPanelTabProps) {
  const {
    activity,
    auditLogs
  } = props;

  return (
        <div className="flex-1 overflow-y-auto chessmind-scroll p-4 space-y-4 bg-[#090C11]">
          {activity && (
            <div className="space-y-2">
              <h2 className="text-sm font-semibold text-white">Ігрова активність платформи</h2>
              <div className="grid grid-cols-4 gap-2">
                <div className="bg-[#121722] border border-white/[0.08] rounded-lg px-2.5 py-2">
                  <div className="text-[11px] text-slate-400">Користувачів</div>
                  <div className="text-sm font-mono font-semibold text-white tabular-nums mt-0.5">
                    {activity.total_users}
                  </div>
                </div>
                <div className="bg-[#121722] border border-white/[0.08] rounded-lg px-2.5 py-2">
                  <div className="text-[11px] text-slate-400">Партій</div>
                  <div className="text-sm font-mono font-semibold text-[#D4A359] tabular-nums mt-0.5">
                    {activity.total_games}
                  </div>
                </div>
                <div className="bg-[#121722] border border-white/[0.08] rounded-lg px-2.5 py-2">
                  <div className="text-[11px] text-slate-400">Завершено</div>
                  <div className="text-sm font-mono font-semibold text-emerald-400 tabular-nums mt-0.5">
                    {activity.completed_games}
                  </div>
                </div>
                <div className="bg-[#121722] border border-white/[0.08] rounded-lg px-2.5 py-2">
                  <div className="text-[11px] text-slate-400">Ходів</div>
                  <div className="text-sm font-mono font-semibold text-sky-400 tabular-nums mt-0.5">
                    {activity.total_moves}
                  </div>
                </div>
              </div>
            </div>
          )}

          <div className="space-y-2">
            <h3 className="text-xs font-semibold text-slate-200 uppercase tracking-wider">
              Журнал системних подій (Audit Log)
            </h3>
            {auditLogs.length === 0 ? (
              <div className="text-xs text-slate-500 text-center py-6">Подій ще немає.</div>
            ) : (
              <div className="space-y-1.5">
                {auditLogs.map((entry) => (
                  <div
                    key={entry.id}
                    className="rounded-md bg-[#121722] border border-white/[0.07] px-3 py-2 text-[11px] space-y-0.5"
                  >
                    <div className="flex items-center justify-between gap-2 font-mono">
                      <span className="text-[#D4A359] font-semibold">{entry.action}</span>
                      <span className="text-slate-500">{entry.timestamp.slice(0, 19).replace('T', ' ')}</span>
                    </div>
                    <div className="text-slate-300">{entry.details}</div>
                    <div className="text-slate-500 font-mono">
                      {entry.actor_name} ({entry.actor_email}) · req:{entry.request_id.slice(0, 8)}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
  );
}
