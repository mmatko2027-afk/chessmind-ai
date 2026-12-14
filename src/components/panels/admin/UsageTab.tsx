import type { AdminPanelTabProps } from '../AdminPanel';
import type { UsagePeriod } from '../../../types/chessmind';

const PERIOD_LABELS: Array<{ id: UsagePeriod; label: string }> = [
  { id: 'today', label: 'Сьогодні' },
  { id: 'week', label: 'Тиждень' },
  { id: 'month', label: 'Місяць' },
  { id: 'all', label: 'Весь час' },
];

export function UsageTab(props: AdminPanelTabProps) {
  const {
    usage,
    usagePeriod,
    onChangeUsageFilters,
    usageUserFilter,
    users,
    usageProviderFilter,
    usageDashboard,
    dailyReqInput,
    setDailyReqInput,
    dailyBudgetInput,
    setDailyBudgetInput,
    monthlyReqInput,
    setMonthlyReqInput,
    monthlyBudgetInput,
    setMonthlyBudgetInput,
    perUserDailyReqInput,
    setPerUserDailyReqInput,
    perUserDailyBudgetInput,
    setPerUserDailyBudgetInput,
    quotaSaving,
    handleQuotaSubmit,
  } = props;

  return (
        <div className="flex-1 overflow-y-auto chessmind-scroll p-4 space-y-4 bg-[#090C11]">
          <div className="space-y-2">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-sm font-semibold text-white">AI Usage Dashboard</h2>
              <span className="text-[11px] font-mono text-[#D4A359]">{usage.active_model}</span>
            </div>

            {/* Period selector */}
            <div className="grid grid-cols-4 gap-1 bg-[#0B0E14] border border-white/10 rounded-lg p-1">
              {PERIOD_LABELS.map((p) => (
                <button
                  key={p.id}
                  type="button"
                  onClick={() => onChangeUsageFilters({ period: p.id })}
                  className={`py-1 rounded-md text-[11px] font-medium transition-colors ${
                    usagePeriod === p.id
                      ? 'bg-[#1E2638] text-white'
                      : 'text-slate-400 hover:text-slate-200'
                  }`}
                >
                  {p.label}
                </button>
              ))}
            </div>

            <div className="space-y-2 pt-2 border-t border-white/[0.06]">
                  <div className="text-[11px] font-semibold text-slate-300">
                    Персональні денні ліміти для кожного користувача
                  </div>
                  <div className="grid grid-cols-2 gap-2 text-[11px]">
                    <label className="space-y-0.5">
                      <span className="text-slate-400 block">Запитів на користувача</span>
                      <input
                        type="number"
                        min={1}
                        step={1}
                        value={perUserDailyReqInput}
                        onChange={(e) => setPerUserDailyReqInput(e.target.value)}
                        className="w-full bg-[#0B0E14] border border-white/10 rounded px-2 py-1 font-mono text-white"
                      />
                    </label>
                    <label className="space-y-0.5">
                      <span className="text-slate-400 block">Бюджет на користувача ($)</span>
                      <input
                        type="number"
                        min={0.01}
                        step={0.01}
                        value={perUserDailyBudgetInput}
                        onChange={(e) => setPerUserDailyBudgetInput(e.target.value)}
                        className="w-full bg-[#0B0E14] border border-white/10 rounded px-2 py-1 font-mono text-white"
                      />
                    </label>
                  </div>
                </div>

            {/* User & Provider Filters */}
            <div className="grid grid-cols-2 gap-2">
              <select
                value={usageUserFilter}
                onChange={(e) => onChangeUsageFilters({ userId: e.target.value })}
                className="bg-[#121722] border border-white/10 rounded-lg px-2.5 py-1.5 text-[11px] text-slate-200"
              >
                <option value="">Усі користувачі</option>
                {users.map((u) => (
                  <option key={u.user_id} value={u.user_id}>
                    {u.username} ({u.email})
                  </option>
                ))}
              </select>

              <select
                value={usageProviderFilter}
                onChange={(e) => onChangeUsageFilters({ provider: e.target.value })}
                className="bg-[#121722] border border-white/10 rounded-lg px-2.5 py-1.5 text-[11px] text-slate-200"
              >
                <option value="">Усі провайдери</option>
                {(usageDashboard?.available_providers ?? ['gemini', 'mock']).map((prov) => (
                  <option key={prov} value={prov}>
                    {prov}
                  </option>
                ))}
              </select>
            </div>
          </div>

          {usageDashboard ? (
            <>
              {/* Summary KPIs */}
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                <div className="bg-[#121722] border border-white/[0.08] rounded-lg px-2.5 py-2">
                  <div className="text-[11px] text-slate-400">Запити</div>
                  <div className="text-sm font-mono font-semibold text-white tabular-nums mt-0.5">
                    {usageDashboard.summary.requests}
                  </div>
                </div>
                <div className="bg-[#121722] border border-white/[0.08] rounded-lg px-2.5 py-2">
                  <div className="text-[11px] text-slate-400">Токени (вх / вих)</div>
                  <div className="text-xs font-mono font-semibold text-[#D4A359] tabular-nums mt-0.5">
                    {usageDashboard.summary.input_tokens} / {usageDashboard.summary.output_tokens}
                  </div>
                </div>
                <div className="bg-[#121722] border border-white/[0.08] rounded-lg px-2.5 py-2">
                  <div className="text-[11px] text-slate-400">Витрати</div>
                  <div className="text-sm font-mono font-semibold text-emerald-400 tabular-nums mt-0.5">
                    ${usageDashboard.summary.total_cost.toFixed(4)}
                  </div>
                </div>
                <div className="bg-[#121722] border border-white/[0.08] rounded-lg px-2.5 py-2">
                  <div className="text-[11px] text-slate-400">Сер. затримка</div>
                  <div className="text-sm font-mono font-semibold text-sky-400 tabular-nums mt-0.5">
                    {usageDashboard.summary.avg_latency_ms} ms
                  </div>
                </div>
                <div className="bg-[#121722] border border-white/[0.08] rounded-lg px-2.5 py-2">
                  <div className="text-[11px] text-slate-400">Всього токенів</div>
                  <div className="text-sm font-mono font-semibold text-white tabular-nums mt-0.5">
                    {usageDashboard.summary.total_tokens}
                  </div>
                </div>
                <div className="bg-[#121722] border border-white/[0.08] rounded-lg px-2.5 py-2">
                  <div className="text-[11px] text-slate-400">Помилки</div>
                  <div className="text-sm font-mono font-semibold text-red-400 tabular-nums mt-0.5">
                    {usageDashboard.summary.error_count}
                  </div>
                </div>
                <div className="bg-[#121722] border border-white/[0.08] rounded-lg px-2.5 py-2">
                  <div className="text-[11px] text-slate-400">Повторні запити</div>
                  <div className="text-sm font-mono font-semibold text-amber-300 tabular-nums mt-0.5">
                    {usageDashboard.summary.retry_count}
                  </div>
                </div>
                <div className="bg-[#121722] border border-white/[0.08] rounded-lg px-2.5 py-2">
                  <div className="text-[11px] text-slate-400">Перемикання</div>
                  <div className="text-sm font-mono font-semibold text-sky-300 tabular-nums mt-0.5">
                    {usageDashboard.summary.switch_count}
                  </div>
                </div>
              </div>

              {/* Daily & Monthly Limits & Remaining */}
              <div className="bg-[#121722] border border-white/[0.08] rounded-lg p-3 space-y-2.5">
                <div className="text-xs font-semibold text-white">Денні та місячні ліміти</div>
                <div className="grid grid-cols-2 gap-2 text-[11px] font-mono tabular-nums">
                  <div className="bg-[#0B0E14] rounded-md p-2 border border-white/[0.06]">
                    <div className="text-slate-400">День (запити)</div>
                    <div className="text-white mt-0.5">
                      {usageDashboard.quota_status.daily_requests_used} /{' '}
                      {usageDashboard.quotas.daily_request_limit}
                    </div>
                    <div className="text-emerald-400 text-[10px]">
                      Залишок: {usageDashboard.quota_status.daily_requests_remaining}
                    </div>
                  </div>
                  <div className="bg-[#0B0E14] rounded-md p-2 border border-white/[0.06]">
                    <div className="text-slate-400">День (бюджет)</div>
                    <div className="text-white mt-0.5">
                      ${usageDashboard.quota_status.daily_cost_used.toFixed(4)} / $
                      {usageDashboard.quotas.daily_budget_usd.toFixed(2)}
                    </div>
                    <div className="text-emerald-400 text-[10px]">
                      Залишок: ${usageDashboard.quota_status.daily_budget_remaining.toFixed(4)}
                    </div>
                  </div>
                  <div className="bg-[#0B0E14] rounded-md p-2 border border-white/[0.06]">
                    <div className="text-slate-400">Місяць (запити)</div>
                    <div className="text-white mt-0.5">
                      {usageDashboard.quota_status.monthly_requests_used} /{' '}
                      {usageDashboard.quotas.monthly_request_limit}
                    </div>
                    <div className="text-emerald-400 text-[10px]">
                      Залишок: {usageDashboard.quota_status.monthly_requests_remaining}
                    </div>
                  </div>
                  <div className="bg-[#0B0E14] rounded-md p-2 border border-white/[0.06]">
                    <div className="text-slate-400">Місяць (бюджет)</div>
                    <div className="text-white mt-0.5">
                      ${usageDashboard.quota_status.monthly_cost_used.toFixed(4)} / $
                      {usageDashboard.quotas.monthly_budget_usd.toFixed(2)}
                    </div>
                    <div className="text-emerald-400 text-[10px]">
                      Залишок: ${usageDashboard.quota_status.monthly_budget_remaining.toFixed(4)}
                    </div>
                  </div>
                </div>

                <div className="grid grid-cols-4 gap-1.5 pt-1 text-[11px]">
                  <label className="space-y-0.5">
                    <span className="text-slate-400 block">Ден. req</span>
                    <input
                      type="number"
                      min={1}
                      value={dailyReqInput}
                      onChange={(e) => setDailyReqInput(e.target.value)}
                      className="w-full bg-[#0B0E14] border border-white/10 rounded px-2 py-1 font-mono text-white"
                    />
                  </label>
                  <label className="space-y-0.5">
                    <span className="text-slate-400 block">Ден. $</span>
                    <input
                      type="number"
                      min={0.01}
                      step={0.1}
                      value={dailyBudgetInput}
                      onChange={(e) => setDailyBudgetInput(e.target.value)}
                      className="w-full bg-[#0B0E14] border border-white/10 rounded px-2 py-1 font-mono text-white"
                    />
                  </label>
                  <label className="space-y-0.5">
                    <span className="text-slate-400 block">Міс. req</span>
                    <input
                      type="number"
                      min={1}
                      value={monthlyReqInput}
                      onChange={(e) => setMonthlyReqInput(e.target.value)}
                      className="w-full bg-[#0B0E14] border border-white/10 rounded px-2 py-1 font-mono text-white"
                    />
                  </label>
                  <label className="space-y-0.5">
                    <span className="text-slate-400 block">Міс. $</span>
                    <input
                      type="number"
                      min={0.01}
                      step={1}
                      value={monthlyBudgetInput}
                      onChange={(e) => setMonthlyBudgetInput(e.target.value)}
                      className="w-full bg-[#0B0E14] border border-white/10 rounded px-2 py-1 font-mono text-white"
                    />
                  </label>
                </div>
                <button
                  type="button"
                  disabled={quotaSaving}
                  onClick={handleQuotaSubmit}
                  className="w-full py-1.5 rounded-lg bg-[#1A2130] hover:bg-[#232D42] border border-white/10 text-xs text-slate-200 disabled:opacity-50"
                >
                  {quotaSaving ? 'Збереження...' : 'Оновити ліміти та бюджети'}
                </button>
              </div>

              {/* Per-Model Breakdown */}
              <div className="bg-[#121722] border border-white/[0.08] rounded-lg p-3 space-y-2">
                <div className="text-xs font-semibold text-white">За моделями</div>
                {usageDashboard.by_model.length === 0 ? (
                  <p className="text-xs text-slate-500">Записів за обраний період немає.</p>
                ) : (
                  <div className="space-y-1.5">
                    {usageDashboard.by_model.map((m) => (
                      <div
                        key={`${m.provider}:${m.model}`}
                        className="rounded-md bg-[#0B0E14] border border-white/[0.06] px-2.5 py-2 text-[11px] font-mono tabular-nums space-y-0.5"
                      >
                        <div className="flex items-center justify-between">
                          <span className="text-white font-semibold">{m.model}</span>
                          <span className="text-[#D4A359]">{m.provider}</span>
                        </div>
                        <div className="flex items-center justify-between text-slate-400">
                          <span>
                            {m.requests} req · {m.input_tokens}↗ {m.output_tokens}↘ tok
                          </span>
                          <span className="text-emerald-400">${m.cost.toFixed(4)}</span>
                        </div>
                        <div className="flex items-center justify-between text-slate-500">
                          <span>avg {m.avg_latency_ms}ms · err {m.errors}</span>
                          <span>retry {m.retries} · switch {m.switches_to_model}</span>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {/* Per-Provider & Per-User */}
              {usageDashboard.by_provider.length > 0 && (
                <div className="bg-[#121722] border border-white/[0.08] rounded-lg p-3 space-y-2">
                  <div className="text-xs font-semibold text-white">За провайдерами</div>
                  <div className="space-y-1 text-[11px] font-mono tabular-nums">
                    {usageDashboard.by_provider.map((p) => (
                      <div
                        key={p.provider}
                        className="flex items-center justify-between bg-[#0B0E14] border border-white/[0.06] rounded px-2.5 py-1.5"
                      >
                        <span className="text-slate-200">{p.provider}</span>
                        <span className="text-slate-400">
                          {p.requests} req · {p.total_tokens} tok · ${p.cost.toFixed(4)} · {p.avg_latency_ms}ms
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {usageDashboard.by_user.length > 0 && (
                <div className="bg-[#121722] border border-white/[0.08] rounded-lg p-3 space-y-2">
                  <div className="text-xs font-semibold text-white">За користувачами</div>
                  <div className="space-y-1 text-[11px] font-mono tabular-nums">
                    {usageDashboard.by_user.map((u) => (
                      <div
                        key={u.user_id}
                        className="flex items-center justify-between bg-[#0B0E14] border border-white/[0.06] rounded px-2.5 py-1.5 gap-2"
                      >
                        <span className="text-slate-200 truncate">{u.username}</span>
                        <span className="text-slate-400 shrink-0">
                          {u.requests} req · {u.total_tokens} tok · ${u.cost.toFixed(4)}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {/* Recent Request History */}
              <div className="bg-[#121722] border border-white/[0.08] rounded-lg p-3 space-y-2">
                <div className="text-xs font-semibold text-white">Історія AI-запитів</div>
                {usageDashboard.recent_events.length === 0 ? (
                  <p className="text-xs text-slate-500">Історія запитів порожня.</p>
                ) : (
                  <div className="space-y-1.5 max-h-56 overflow-y-auto chessmind-scroll">
                    {usageDashboard.recent_events.map((ev) => (
                      <div
                        key={ev.id}
                        className="rounded bg-[#0B0E14] border border-white/[0.06] px-2.5 py-1.5 text-[11px] font-mono space-y-0.5"
                      >
                        <div className="flex items-center justify-between">
                          <span className={ev.success ? 'text-emerald-400' : 'text-red-400'}>
                            [{ev.task_type}] {ev.model}
                          </span>
                          <span className="text-slate-500">
                            {ev.timestamp.slice(11, 19)} · {ev.latency_ms}ms
                          </span>
                        </div>
                        <div className="flex items-center justify-between text-slate-400">
                          <span>
                            {ev.username || ev.user_id} · {ev.input_tokens}↗/{ev.output_tokens}↘
                          </span>
                          <span>${ev.cost.toFixed(4)}</span>
                        </div>
                        {(ev.switched_from_model || ev.error_kind) && (
                          <div className="text-amber-300 text-[10px]">
                            {ev.switched_from_model ? `switch from ${ev.switched_from_model}` : ''}{' '}
                            {ev.error_kind ? `err:${ev.error_kind}` : ''}
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </>
          ) : (
            <div className="text-xs text-slate-500 py-8 text-center">Завантаження метрик...</div>
          )}
        </div>
  );
}
