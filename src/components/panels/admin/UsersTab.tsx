import type { AdminPanelTabProps } from '../AdminPanel';
import { ShieldCheck } from 'lucide-react';

export function UsersTab(props: AdminPanelTabProps) {
  const {
    users,
    primaryAdminEmail,
    currentUser,
    roleBusyId,
    handleRoleChange
  } = props;

  return (
        <div className="flex-1 overflow-y-auto chessmind-scroll p-4 space-y-3 bg-[#090C11]">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-sm font-semibold text-white">Користувачі та ролі RBAC</h2>
              <p className="text-xs text-slate-400">
                Серверне керування правами доступу. Головний адмін захищений.
              </p>
            </div>
          </div>

          {users.length === 0 ? (
            <div className="text-xs text-slate-500 text-center py-8">Користувачів поки немає.</div>
          ) : (
            <div className="space-y-2">
              {users.map((u) => {
                const isPrimary = u.email.toLowerCase() === primaryAdminEmail.toLowerCase();
                const isSelf = u.user_id === currentUser.user_id;
                const locked = isPrimary || isSelf;
                return (
                  <div
                    key={u.user_id}
                    className="rounded-lg bg-[#121722] border border-white/[0.08] p-3 space-y-2"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <span className="text-xs font-semibold text-white truncate">
                            {u.username}
                          </span>
                          <span
                            className={`px-1.5 py-0.5 rounded text-[10px] font-mono uppercase tracking-wider ${
                              u.role === 'admin'
                                ? 'bg-[#D4A359]/20 text-[#D4A359] border border-[#D4A359]/40'
                                : 'bg-slate-800 text-slate-300 border border-white/10'
                            }`}
                          >
                            {u.role}
                          </span>
                        </div>
                        <div className="text-[11px] font-mono text-slate-400 truncate mt-0.5">
                          {u.email}
                        </div>
                      </div>

                      <div className="shrink-0 flex items-center gap-1.5">
                        {locked ? (
                          <span className="text-[10px] text-slate-500 flex items-center gap-1">
                            <ShieldCheck className="w-3.5 h-3.5 text-[#D4A359]" />
                            <span>Захищено</span>
                          </span>
                        ) : (
                          <button
                            type="button"
                            disabled={roleBusyId === u.user_id}
                            onClick={() =>
                              handleRoleChange(u.user_id, u.role === 'admin' ? 'player' : 'admin')
                            }
                            className="px-2.5 py-1 rounded-md bg-[#1A2130] hover:bg-[#232D42] border border-white/10 text-[11px] text-slate-200 disabled:opacity-50"
                          >
                            {u.role === 'admin' ? 'Зробити player' : 'Надати admin'}
                          </button>
                        )}
                      </div>
                    </div>

                    <div className="flex items-center justify-between text-[11px] text-slate-400 font-mono tabular-nums pt-1 border-t border-white/[0.05]">
                      <span>
                        Auth: {u.auth_provider === 'google' ? 'Google OAuth' : 'Local'}
                        {u.email_verified ? ' (verified)' : ''}
                      </span>
                      <span>
                        {u.games_played} партій · {u.adaptive_elo} Elo
                      </span>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
  );
}
