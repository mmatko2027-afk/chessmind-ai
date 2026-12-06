import type { AdminPanelTabProps } from '../AdminPanel';

export function RoutingTab(props: AdminPanelTabProps) {
  const {
    primaryProvInput,
    setPrimaryProvInput,
    primaryModelInput,
    setPrimaryModelInput,
    fallbackProvInput,
    setFallbackProvInput,
    fallbackModelInput,
    setFallbackModelInput,
    fallbackEnabledInput,
    setFallbackEnabledInput,
    maxRetriesInput,
    setMaxRetriesInput,
    routingSaving,
    setRoutingSaving,
    aiRouting,
    onUpdateAiRouting,
    onResetCircuits
  } = props;

  return (
        <div className="flex-1 overflow-y-auto chessmind-scroll p-4 space-y-4 bg-[#090C11]">
          <div>
            <h2 className="text-sm font-semibold text-white">Динамічний роутинг моделей ШІ</h2>
            <p className="text-xs text-slate-400">
              Змінюйте основну, резервну моделі та політику повторів без перезапуску сервера.
            </p>
          </div>

          <div className="bg-[#121722] border border-white/[0.08] rounded-lg p-3 space-y-3 text-xs">
            <div className="grid grid-cols-2 gap-2">
              <label className="space-y-1">
                <span className="text-[11px] text-slate-400 block">Основний провайдер</span>
                <select
                  value={primaryProvInput}
                  onChange={(e) => setPrimaryProvInput(e.target.value)}
                  className="w-full bg-[#0B0E14] border border-white/10 rounded-lg px-2.5 py-1.5 text-white font-mono"
                >
                  {(aiRouting?.providers ?? []).map((p) => (
                    <option key={p.name} value={p.name}>
                      {p.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="space-y-1">
                <span className="text-[11px] text-slate-400 block">Основна модель</span>
                <input
                  type="text"
                  value={primaryModelInput}
                  onChange={(e) => setPrimaryModelInput(e.target.value)}
                  className="w-full bg-[#0B0E14] border border-white/10 rounded-lg px-2.5 py-1.5 text-white font-mono"
                />
              </label>
            </div>

            <div className="grid grid-cols-2 gap-2">
              <label className="space-y-1">
                <span className="text-[11px] text-slate-400 block">Резервний провайдер</span>
                <select
                  value={fallbackProvInput}
                  onChange={(e) => setFallbackProvInput(e.target.value)}
                  className="w-full bg-[#0B0E14] border border-white/10 rounded-lg px-2.5 py-1.5 text-white font-mono"
                >
                  {(aiRouting?.providers ?? []).map((p) => (
                    <option key={p.name} value={p.name}>
                      {p.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="space-y-1">
                <span className="text-[11px] text-slate-400 block">Резервна модель</span>
                <input
                  type="text"
                  value={fallbackModelInput}
                  onChange={(e) => setFallbackModelInput(e.target.value)}
                  className="w-full bg-[#0B0E14] border border-white/10 rounded-lg px-2.5 py-1.5 text-white font-mono"
                />
              </label>
            </div>

            <div className="flex items-center justify-between gap-2">
              <label className="flex items-center gap-2 text-[11px] text-slate-300 cursor-pointer">
                <input
                  type="checkbox"
                  checked={fallbackEnabledInput}
                  onChange={(e) => setFallbackEnabledInput(e.target.checked)}
                  className="accent-[#D4A359]"
                />
                <span>Автоперемикання між моделями</span>
              </label>

              <label className="flex items-center gap-1.5 text-[11px] text-slate-400">
                <span>Повторів:</span>
                <input
                  type="number"
                  min={0}
                  max={5}
                  value={maxRetriesInput}
                  onChange={(e) => setMaxRetriesInput(e.target.value)}
                  className="w-14 bg-[#0B0E14] border border-white/10 rounded px-2 py-1 text-white font-mono"
                />
              </label>
            </div>

            <button
              type="button"
              disabled={routingSaving}
              onClick={async () => {
                setRoutingSaving(true);
                try {
                  await onUpdateAiRouting({
                    primary_provider: primaryProvInput,
                    primary_model: primaryModelInput,
                    fallback_provider: fallbackProvInput,
                    fallback_model: fallbackModelInput,
                    fallback_enabled: fallbackEnabledInput,
                    max_retries: Number(maxRetriesInput) || 0,
                  });
                } finally {
                  setRoutingSaving(false);
                }
              }}
              className="w-full py-2 rounded-lg bg-[#D4A359] hover:bg-[#DFB26B] text-[#0B0E14] font-semibold text-xs transition-colors disabled:opacity-50"
            >
              {routingSaving ? 'Застосування...' : 'Застосувати конфігурацію наживо'}
            </button>
          </div>

          {/* Registered Providers & Task Capabilities */}
          <div className="bg-[#121722] border border-white/[0.08] rounded-lg p-3 space-y-2">
            <div className="text-xs font-semibold text-white">Провайдери та сумісність задач</div>
            <div className="space-y-1.5">
              {(aiRouting?.providers ?? []).map((p) => (
                <div
                  key={p.name}
                  className="rounded bg-[#0B0E14] border border-white/[0.06] px-2.5 py-2 text-[11px] font-mono flex items-center justify-between gap-2"
                >
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="text-white font-semibold">{p.name}</span>
                      <span className={p.configured ? 'text-emerald-400' : 'text-amber-400'}>
                        {p.configured ? 'ready' : 'no-key'}
                      </span>
                    </div>
                    <div className="text-slate-500 text-[10px]">
                      tasks: {p.supported_tasks.join(', ')}
                    </div>
                  </div>
                  <span className="text-slate-400">{p.default_model}</span>
                </div>
              ))}
            </div>
          </div>

          {/* Circuit Breaker States */}
          <div className="bg-[#121722] border border-white/[0.08] rounded-lg p-3 space-y-2">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold text-white">Circuit Breaker</span>
              <button
                type="button"
                onClick={onResetCircuits}
                className="px-2.5 py-1 rounded bg-[#1A2130] hover:bg-[#232D42] border border-white/10 text-[11px] text-slate-200"
              >
                Скинути стани
              </button>
            </div>
            {(aiRouting?.circuits ?? []).length === 0 ? (
              <p className="text-xs text-slate-500">Усі контури закриті (збоїв не зафіксовано).</p>
            ) : (
              <div className="space-y-1">
                {aiRouting!.circuits.map((c) => (
                  <div
                    key={c.key}
                    className="rounded bg-[#0B0E14] border border-white/[0.06] px-2.5 py-1.5 text-[11px] font-mono flex items-center justify-between"
                  >
                    <span className="text-slate-200">{c.key}</span>
                    <span
                      className={
                        c.state === 'open'
                          ? 'text-red-400'
                          : c.state === 'half-open'
                            ? 'text-amber-300'
                            : 'text-emerald-400'
                      }
                    >
                      {c.state} (err={c.failureCount})
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
  );
}
