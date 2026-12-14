import { useCallback, useEffect, useState } from 'react';
import { apiFetch } from '../utils/authClient';
import type {
  AdminActivitySummary,
  AiRoutingConfig,
  AiRoutingConfigResponse,
  AiUsageDashboardResponse,
  AiUsageMetrics,
  AuditLogEntry,
  TelemetryLogEntry,
  UsagePeriod,
  UsageQuotaConfig,
  UserRole,
  UserSession,
} from '../types/chessmind';

const DEFAULT_USAGE: AiUsageMetrics = {
  usage_date: new Date().toISOString().slice(0, 10),
  request_count: 0,
  total_cost: 0,
  input_tokens: 0,
  output_tokens: 0,
  daily_ai_request_limit: 100,
  daily_ai_budget: 1.0,
  avg_latency_ms: 0,
  total_http_requests: 0,
  error_count: 0,
  active_model: 'gemini-3.1-flash-lite',
  primary_model: 'gemini-3.1-flash-lite',
  fallback_model: 'gemini-4-neon',
  model_token_limit: 25000,
  fallback_triggered_count: 0,
  by_model: {},
};

export function useAdminDashboard(
  user: UserSession | null,
  showNotice: (kind: 'error' | 'info', text: string) => void,
) {
  const [logs, setLogs] = useState<TelemetryLogEntry[]>([]);
  const [usage, setUsage] = useState<AiUsageMetrics>(DEFAULT_USAGE);
  const [sseConnected, setSseConnected] = useState(false);
  const [filterRequestId, setFilterRequestId] = useState('');
  const [adminUsers, setAdminUsers] = useState<UserSession[]>([]);
  const [primaryAdminEmail, setPrimaryAdminEmail] = useState('chess.m.m.mind@gmail.com');
  const [auditLogs, setAuditLogs] = useState<AuditLogEntry[]>([]);
  const [adminActivity, setAdminActivity] = useState<AdminActivitySummary | null>(null);
  const [usageDashboard, setUsageDashboard] = useState<AiUsageDashboardResponse | null>(null);
  const [usagePeriod, setUsagePeriod] = useState<UsagePeriod>('today');
  const [usageUserFilter, setUsageUserFilter] = useState('');
  const [usageProviderFilter, setUsageProviderFilter] = useState('');
  const [aiRouting, setAiRouting] = useState<AiRoutingConfigResponse | null>(null);

  const refreshAdminTelemetry = useCallback(async () => {
    if (!user?.is_admin) return;
    try {
      const res = await apiFetch('/api/telemetry/logs');
      if (!res.ok) return;
      const data = await res.json();
      setLogs(data.logs ?? []);
      if (data.usage) setUsage(data.usage);
    } catch {
      return;
    }
  }, [user?.is_admin]);

  const fetchUsageDashboard = useCallback(
    async (
      periodVal = usagePeriod,
      userVal = usageUserFilter,
      providerVal = usageProviderFilter,
    ) => {
      if (!user?.is_admin) return;
      const params = new URLSearchParams({ period: periodVal });
      if (userVal) params.set('user_id', userVal);
      if (providerVal) params.set('provider', providerVal);
      const res = await apiFetch(`/api/admin/usage/dashboard?${params.toString()}`);
      if (res.ok) {
        setUsageDashboard((await res.json()) as AiUsageDashboardResponse);
      }
    },
    [user?.is_admin, usagePeriod, usageUserFilter, usageProviderFilter],
  );

  const refreshAdminData = useCallback(async () => {
    if (!user?.is_admin) return;
    try {
      const [usersRes, auditRes, activityRes, aiCfgRes] = await Promise.all([
        apiFetch('/api/admin/users'),
        apiFetch('/api/admin/audit-logs'),
        apiFetch('/api/admin/activity'),
        apiFetch('/api/admin/ai-config'),
      ]);
      if (usersRes.ok) {
        const data = await usersRes.json();
        setAdminUsers(data.users ?? []);
        if (data.primary_admin_email) setPrimaryAdminEmail(data.primary_admin_email);
      }
      if (auditRes.ok) {
        const data = await auditRes.json();
        setAuditLogs(data.logs ?? []);
      }
      if (activityRes.ok) {
        setAdminActivity((await activityRes.json()) as AdminActivitySummary);
      }
      if (aiCfgRes.ok) {
        setAiRouting((await aiCfgRes.json()) as AiRoutingConfigResponse);
      }
      await fetchUsageDashboard();
    } catch {
      return;
    }
  }, [user?.is_admin, fetchUsageDashboard]);

  useEffect(() => {
    if (!user?.is_admin) {
      setSseConnected(false);
      return;
    }

    void refreshAdminTelemetry();
    void refreshAdminData();

    let disposed = false;
    let reconnectTimer: number | null = null;
    let controller: AbortController | null = null;
    let retryCount = 0;

    const connect = async () => {
      if (disposed) return;
      controller = new AbortController();
      try {
        const response = await apiFetch('/api/telemetry/stream', {
          headers: { Accept: 'text/event-stream' },
          signal: controller.signal,
        });
        if (!response.ok) {
          setSseConnected(false);
          if (response.status === 401) return;
          if (retryCount < 3) {
            retryCount += 1;
            reconnectTimer = window.setTimeout(connect, 3000);
          }
          return;
        }
        if (!response.body) {
          setSseConnected(false);
          return;
        }

        setSseConnected(true);
        retryCount = 0;
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = '';

        while (!disposed) {
          const { done, value } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const blocks = buffer.split('\n\n');
          buffer = blocks.pop() || '';
          for (const block of blocks) {
            const dataLine = block
              .split('\n')
              .find((line) => line.startsWith('data: '));
            if (!dataLine) continue;
            try {
              const entry = JSON.parse(dataLine.slice(6)) as TelemetryLogEntry;
              setLogs((previous) => {
                if (previous.some((log) => log.id === entry.id)) return previous;
                const next = [...previous, entry];
                return next.length > 350 ? next.slice(next.length - 350) : next;
              });
              void refreshAdminTelemetry();
            } catch {
              // Ignore malformed SSE entries.
            }
          }
        }
      } catch (error) {
        if (error instanceof DOMException && error.name === 'AbortError') return;
        setSseConnected(false);
        if (!disposed && retryCount < 3) {
          retryCount += 1;
          reconnectTimer = window.setTimeout(connect, 3000);
        }
      } finally {
        setSseConnected(false);
      }
    };

    void connect();

    return () => {
      disposed = true;
      controller?.abort();
      if (reconnectTimer !== null) window.clearTimeout(reconnectTimer);
    };
  }, [user?.is_admin, refreshAdminTelemetry, refreshAdminData]);

  const handleClearLogs = useCallback(async () => {
    const res = await apiFetch('/api/telemetry/logs', { method: 'DELETE' });
    if (res.ok) {
      const data = await res.json();
      setLogs(data.logs ?? []);
      if (data.usage) setUsage(data.usage);
      void refreshAdminData();
    }
  }, [refreshAdminData]);

  const handleUpdateTokenLimit = useCallback(
    async (limit: number, resetPrimary?: boolean) => {
      const res = await apiFetch('/api/admin/settings', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ model_token_limit: limit, reset_active_model: resetPrimary }),
      });
      if (res.ok) {
        const data = await res.json();
        if (data.usage) setUsage(data.usage);
        showNotice('info', 'Налаштування ліміту токенів оновлено.');
        void refreshAdminData();
      }
    },
    [showNotice, refreshAdminData],
  );

  const handleChangeUserRole = useCallback(
    async (userId: string, role: UserRole) => {
      const res = await apiFetch(`/api/admin/users/${encodeURIComponent(userId)}/role`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ role }),
      });
      const data = await res.json();
      if (res.ok) {
        showNotice('info', `Роль користувача оновлено на ${role}.`);
        await refreshAdminData();
      } else {
        showNotice('error', data?.error?.message || 'Не вдалося змінити роль.');
      }
    },
    [refreshAdminData, showNotice],
  );

  const handleChangeUsageFilters = useCallback(
    (next: { period?: UsagePeriod; userId?: string; provider?: string }) => {
      const period = next.period ?? usagePeriod;
      const userId = next.userId !== undefined ? next.userId : usageUserFilter;
      const provider = next.provider !== undefined ? next.provider : usageProviderFilter;
      if (next.period !== undefined) setUsagePeriod(next.period);
      if (next.userId !== undefined) setUsageUserFilter(next.userId);
      if (next.provider !== undefined) setUsageProviderFilter(next.provider);
      void fetchUsageDashboard(period, userId, provider);
    },
    [usagePeriod, usageUserFilter, usageProviderFilter, fetchUsageDashboard],
  );

  const handleSaveQuotas = useCallback(
    async (patch: Partial<UsageQuotaConfig>) => {
      const res = await apiFetch('/api/admin/usage/limits', {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(patch),
      });
      if (res.ok) {
        showNotice('info', 'Ліміти та бюджети AI оновлено.');
        await refreshAdminData();
      } else {
        showNotice('error', 'Не вдалося оновити ліміти.');
      }
    },
    [refreshAdminData, showNotice],
  );

  const handleUpdateAiRouting = useCallback(
    async (patch: Partial<AiRoutingConfig>) => {
      const res = await apiFetch('/api/admin/ai-config', {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(patch),
      });
      if (res.ok) {
        setAiRouting((await res.json()) as AiRoutingConfigResponse);
        showNotice('info', 'Конфігурацію моделей оновлено без перезапуску.');
        void refreshAdminTelemetry();
      } else {
        showNotice('error', 'Не вдалося оновити конфігурацію моделей.');
      }
    },
    [refreshAdminTelemetry, showNotice],
  );

  const handleResetCircuits = useCallback(async () => {
    const res = await apiFetch('/api/admin/ai-config/reset-circuits', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({}),
    });
    if (res.ok) {
      showNotice('info', 'Circuit Breaker стани скинуто.');
      await refreshAdminData();
    }
  }, [refreshAdminData, showNotice]);

  const clearAdminData = () => {
    setAdminUsers([]);
    setAuditLogs([]);
    setAdminActivity(null);
  };

  return {
    logs,
    usage,
    sseConnected,
    filterRequestId,
    setFilterRequestId,
    adminUsers,
    primaryAdminEmail,
    auditLogs,
    adminActivity,
    usageDashboard,
    usagePeriod,
    usageUserFilter,
    usageProviderFilter,
    aiRouting,
    refreshAdminTelemetry,
    refreshAdminData,
    handleClearLogs,
    handleUpdateTokenLimit,
    handleChangeUserRole,
    handleChangeUsageFilters,
    handleSaveQuotas,
    handleUpdateAiRouting,
    handleResetCircuits,
    clearAdminData,
  };
}
