import { useEffect, useMemo, useState, type Dispatch, type SetStateAction } from 'react';
import {
  Activity,
  BarChart3,
  Cpu,
  RefreshCw,
  Shield,
  ShieldCheck,
  Trash2,
  Users,
  X,
} from 'lucide-react';
import { AuditTab } from './admin/AuditTab';
import { RoutingTab } from './admin/RoutingTab';
import { TelemetryTab } from './admin/TelemetryTab';
import { UsageTab } from './admin/UsageTab';
import { UsersTab } from './admin/UsersTab';
import type {
  AdminActivitySummary,
  AiRoutingConfig,
  AiRoutingConfigResponse,
  AiUsageDashboardResponse,
  AiUsageMetrics,
  AuditLogEntry,
  TelemetryLevel,
  TelemetryLogEntry,
  UsagePeriod,
  UsageQuotaConfig,
  UserRole,
  UserSession,
} from '../../types/chessmind';

interface AdminPanelProps {
  currentUser: UserSession;
  logs: TelemetryLogEntry[];
  usage: AiUsageMetrics;
  sseConnected: boolean;
  filterRequestId: string;
  onChangeFilterRequestId: (id: string) => void;
  onClearLogs: () => Promise<void>;
  onUpdateTokenLimit: (limit: number, resetPrimary?: boolean) => Promise<void>;
  users: UserSession[];
  primaryAdminEmail: string;
  auditLogs: AuditLogEntry[];
  activity: AdminActivitySummary | null;
  onRefreshAdminData: () => Promise<void>;
  onChangeUserRole: (userId: string, role: UserRole) => Promise<void>;
  usageDashboard: AiUsageDashboardResponse | null;
  usagePeriod: UsagePeriod;
  usageUserFilter: string;
  usageProviderFilter: string;
  onChangeUsageFilters: (next: {
    period?: UsagePeriod;
    userId?: string;
    provider?: string;
  }) => void;
  onSaveQuotas: (patch: Partial<UsageQuotaConfig>) => Promise<void>;
  aiRouting: AiRoutingConfigResponse | null;
  onUpdateAiRouting: (patch: Partial<AiRoutingConfig>) => Promise<void>;
  onResetCircuits: () => Promise<void>;
}

export interface AdminPanelTabProps extends AdminPanelProps {
  levelFilter: 'ALL' | TelemetryLevel;
  setLevelFilter: Dispatch<SetStateAction<'ALL' | TelemetryLevel>>;
  limitInput: string;
  setLimitInput: Dispatch<SetStateAction<string>>;
  roleBusyId: string | null;
  dailyReqInput: string;
  setDailyReqInput: Dispatch<SetStateAction<string>>;
  dailyBudgetInput: string;
  setDailyBudgetInput: Dispatch<SetStateAction<string>>;
  monthlyReqInput: string;
  setMonthlyReqInput: Dispatch<SetStateAction<string>>;
  monthlyBudgetInput: string;
  setMonthlyBudgetInput: Dispatch<SetStateAction<string>>;
  quotaSaving: boolean;
  handleQuotaSubmit: () => Promise<void>;
  primaryProvInput: string;
  setPrimaryProvInput: Dispatch<SetStateAction<string>>;
  primaryModelInput: string;
  setPrimaryModelInput: Dispatch<SetStateAction<string>>;
  fallbackProvInput: string;
  setFallbackProvInput: Dispatch<SetStateAction<string>>;
  fallbackModelInput: string;
  setFallbackModelInput: Dispatch<SetStateAction<string>>;
  fallbackEnabledInput: boolean;
  setFallbackEnabledInput: Dispatch<SetStateAction<boolean>>;
  maxRetriesInput: string;
  setMaxRetriesInput: Dispatch<SetStateAction<string>>;
  routingSaving: boolean;
  setRoutingSaving: Dispatch<SetStateAction<boolean>>;
  filteredLogs: TelemetryLogEntry[];
  totalTokens: number;
  primaryTokens: number;
  tokenPct: number;
  handleRoleChange: (userId: string, role: UserRole) => Promise<void>;
  perUserDailyReqInput: string;
  setPerUserDailyReqInput: Dispatch<SetStateAction<string>>;
  perUserDailyBudgetInput: string;
  setPerUserDailyBudgetInput: Dispatch<SetStateAction<string>>;
}

type AdminSubTab = 'usage' | 'routing' | 'telemetry' | 'users' | 'audit';

export function AdminPanel({
  currentUser,
  logs,
  usage,
  sseConnected,
  filterRequestId,
  onChangeFilterRequestId,
  onClearLogs,
  onUpdateTokenLimit,
  users,
  primaryAdminEmail,
  auditLogs,
  activity,
  onRefreshAdminData,
  onChangeUserRole,
  usageDashboard,
  usagePeriod,
  usageUserFilter,
  usageProviderFilter,
  onChangeUsageFilters,
  onSaveQuotas,
  aiRouting,
  onUpdateAiRouting,
  onResetCircuits,
}: AdminPanelProps) {
  const [subTab, setSubTab] = useState<AdminSubTab>('usage');
  const [levelFilter, setLevelFilter] = useState<'ALL' | TelemetryLevel>('ALL');
  const [limitInput, setLimitInput] = useState(String(usage.model_token_limit));
  const [roleBusyId, setRoleBusyId] = useState<string | null>(null);

  const [dailyReqInput, setDailyReqInput] = useState(
    String(usageDashboard?.quotas.daily_request_limit ?? 200),
  );
  const [dailyBudgetInput, setDailyBudgetInput] = useState(
    String(usageDashboard?.quotas.daily_budget_usd ?? 5),
  );
  const [monthlyReqInput, setMonthlyReqInput] = useState(
    String(usageDashboard?.quotas.monthly_request_limit ?? 5000),
  );
  const [monthlyBudgetInput, setMonthlyBudgetInput] = useState(
    String(usageDashboard?.quotas.monthly_budget_usd ?? 100),
  );
  const [perUserDailyReqInput, setPerUserDailyReqInput] = useState(
    String(usageDashboard?.quotas.per_user_daily_request_limit ?? 40),
  );
  const [perUserDailyBudgetInput, setPerUserDailyBudgetInput] = useState(
    String(usageDashboard?.quotas.per_user_daily_budget_usd ?? 0.5),
  );
  const [quotaSaving, setQuotaSaving] = useState(false);

  const [primaryProvInput, setPrimaryProvInput] = useState(
    aiRouting?.config.primary_provider ?? 'gemini',
  );
  const [primaryModelInput, setPrimaryModelInput] = useState(
    aiRouting?.config.primary_model ?? 'gemini-3.1-flash-lite',
  );
  const [fallbackProvInput, setFallbackProvInput] = useState(
    aiRouting?.config.fallback_provider ?? 'gemini',
  );
  const [fallbackModelInput, setFallbackModelInput] = useState(
    aiRouting?.config.fallback_model ?? 'gemini-4-neon',
  );
  const [fallbackEnabledInput, setFallbackEnabledInput] = useState(
    aiRouting?.config.fallback_enabled ?? true,
  );
  const [maxRetriesInput, setMaxRetriesInput] = useState(
    String(aiRouting?.config.max_retries ?? 2),
  );
  const [routingSaving, setRoutingSaving] = useState(false);

  useEffect(() => {
    if (usageDashboard?.quotas) {
      setDailyReqInput(String(usageDashboard.quotas.daily_request_limit));
      setDailyBudgetInput(String(usageDashboard.quotas.daily_budget_usd));
      setMonthlyReqInput(String(usageDashboard.quotas.monthly_request_limit));
      setMonthlyBudgetInput(String(usageDashboard.quotas.monthly_budget_usd));
      setPerUserDailyReqInput(
        String(usageDashboard.quotas.per_user_daily_request_limit ?? 40),
      );
      setPerUserDailyBudgetInput(
        String(usageDashboard.quotas.per_user_daily_budget_usd ?? 0.5),
      );
    }
  }, [usageDashboard?.quotas]);

  useEffect(() => {
    if (aiRouting?.config) {
      setPrimaryProvInput(aiRouting.config.primary_provider);
      setPrimaryModelInput(aiRouting.config.primary_model);
      setFallbackProvInput(aiRouting.config.fallback_provider);
      setFallbackModelInput(aiRouting.config.fallback_model);
      setFallbackEnabledInput(aiRouting.config.fallback_enabled);
      setMaxRetriesInput(String(aiRouting.config.max_retries));
    }
  }, [aiRouting?.config]);

  const filteredLogs = useMemo(() => {
    return logs
      .filter((l) => (levelFilter === 'ALL' ? true : l.level === levelFilter))
      .filter((l) =>
        filterRequestId.trim()
          ? l.request_id.toLowerCase().includes(filterRequestId.trim().toLowerCase())
          : true,
      )
      .slice()
      .reverse();
  }, [logs, levelFilter, filterRequestId]);

  const totalTokens = usage.input_tokens + usage.output_tokens;
  const primaryStats = usage.by_model[usage.primary_model];
  const primaryTokens = primaryStats
    ? primaryStats.input_tokens + primaryStats.output_tokens
    : 0;
  const tokenPct = Math.min(
    100,
    usage.model_token_limit > 0 ? (primaryTokens / usage.model_token_limit) * 100 : 0,
  );

  const handleRoleChange = async (userId: string, nextRole: UserRole) => {
    setRoleBusyId(userId);
    try {
      await onChangeUserRole(userId, nextRole);
    } finally {
      setRoleBusyId(null);
    }
  };

    const handleQuotaSubmit = async () => {
    const perUserRequests = Number(perUserDailyReqInput);
    const perUserBudget = Number(perUserDailyBudgetInput);

    if (
      !Number.isInteger(perUserRequests) ||
      perUserRequests < 1 ||
      !Number.isFinite(perUserBudget) ||
      perUserBudget <= 0
    ) {
      return;
    }

    setQuotaSaving(true);
    try {
      await onSaveQuotas({
        daily_request_limit: Number(dailyReqInput) || 200,
        daily_budget_usd: Number(dailyBudgetInput) || 5,
        monthly_request_limit: Number(monthlyReqInput) || 5000,
        monthly_budget_usd: Number(monthlyBudgetInput) || 100,
        per_user_daily_request_limit: perUserRequests,
        per_user_daily_budget_usd: perUserBudget,
      });
    } finally {
      setQuotaSaving(false);
    }
  };

  const tabProps: AdminPanelTabProps = {
    currentUser, logs, usage, sseConnected, filterRequestId, onChangeFilterRequestId,
    onClearLogs, onUpdateTokenLimit, users, primaryAdminEmail, auditLogs, activity,
    onRefreshAdminData, onChangeUserRole, usageDashboard, usagePeriod, usageUserFilter,
    usageProviderFilter, onChangeUsageFilters, onSaveQuotas, aiRouting,
    onUpdateAiRouting, onResetCircuits, levelFilter, setLevelFilter, limitInput,
    setLimitInput, roleBusyId, dailyReqInput, setDailyReqInput, dailyBudgetInput,
    setDailyBudgetInput, monthlyReqInput, setMonthlyReqInput, monthlyBudgetInput,
    setMonthlyBudgetInput, quotaSaving, handleQuotaSubmit, primaryProvInput,
    setPrimaryProvInput, primaryModelInput, setPrimaryModelInput, fallbackProvInput,
    setFallbackProvInput, fallbackModelInput, setFallbackModelInput,
    fallbackEnabledInput, setFallbackEnabledInput, maxRetriesInput, setMaxRetriesInput,
    routingSaving, setRoutingSaving, filteredLogs, totalTokens, primaryTokens, tokenPct,
    handleRoleChange,
    perUserDailyReqInput,
    setPerUserDailyReqInput,
    perUserDailyBudgetInput,
    setPerUserDailyBudgetInput,
  };

  return (
    <div className="flex flex-col h-full overflow-hidden">
      {/* Sub-navigation for Admin Panel */}
      <div className="px-3 pt-3 pb-2 border-b border-white/[0.07] flex items-center justify-between gap-2 bg-[#0E131D] shrink-0">
        <div className="flex items-center gap-1 bg-[#0B0E14] border border-white/10 rounded-lg p-0.5 overflow-x-auto">
          <button
            type="button"
            onClick={() => {
              setSubTab('usage');
              onRefreshAdminData();
            }}
            className={`px-2 py-1 rounded-md text-[11px] font-medium flex items-center gap-1 transition-colors whitespace-nowrap ${
              subTab === 'usage'
                ? 'bg-[#1E2638] text-white'
                : 'text-slate-400 hover:text-slate-200'
            }`}
          >
            <BarChart3 className="w-3 h-3 text-[#D4A359]" />
            <span>Витрати ШІ</span>
          </button>
          <button
            type="button"
            onClick={() => {
              setSubTab('routing');
              onRefreshAdminData();
            }}
            className={`px-2 py-1 rounded-md text-[11px] font-medium flex items-center gap-1 transition-colors whitespace-nowrap ${
              subTab === 'routing'
                ? 'bg-[#1E2638] text-white'
                : 'text-slate-400 hover:text-slate-200'
            }`}
          >
            <Cpu className="w-3 h-3 text-[#D4A359]" />
            <span>Моделі</span>
          </button>
          <button
            type="button"
            onClick={() => setSubTab('telemetry')}
            className={`px-2 py-1 rounded-md text-[11px] font-medium flex items-center gap-1 transition-colors whitespace-nowrap ${
              subTab === 'telemetry'
                ? 'bg-[#1E2638] text-white'
                : 'text-slate-400 hover:text-slate-200'
            }`}
          >
            <Activity className="w-3 h-3 text-[#D4A359]" />
            <span>Логи</span>
          </button>
          <button
            type="button"
            onClick={() => {
              setSubTab('users');
              onRefreshAdminData();
            }}
            className={`px-2 py-1 rounded-md text-[11px] font-medium flex items-center gap-1 transition-colors whitespace-nowrap ${
              subTab === 'users'
                ? 'bg-[#1E2638] text-white'
                : 'text-slate-400 hover:text-slate-200'
            }`}
          >
            <Users className="w-3 h-3 text-[#D4A359]" />
            <span>Люди ({users.length})</span>
          </button>
          <button
            type="button"
            onClick={() => {
              setSubTab('audit');
              onRefreshAdminData();
            }}
            className={`px-2 py-1 rounded-md text-[11px] font-medium flex items-center gap-1 transition-colors whitespace-nowrap ${
              subTab === 'audit'
                ? 'bg-[#1E2638] text-white'
                : 'text-slate-400 hover:text-slate-200'
            }`}
          >
            <Shield className="w-3 h-3 text-[#D4A359]" />
            <span>Аудит</span>
          </button>
        </div>

        <button
          type="button"
          onClick={onRefreshAdminData}
          className="p-1.5 rounded-lg bg-[#1A2130] hover:bg-[#232D42] border border-white/10 text-slate-300 transition-colors shrink-0"
          title="Оновити адміністративні дані"
        >
          <RefreshCw className="w-3.5 h-3.5" />
        </button>
      </div>

      {subTab === 'routing' && <RoutingTab {...tabProps} />}

      {subTab === 'usage' && <UsageTab {...tabProps} />}

      {subTab === 'telemetry' && <TelemetryTab {...tabProps} />}

      {subTab === 'users' && <UsersTab {...tabProps} />}

      {subTab === 'audit' && <AuditTab {...tabProps} />}
    </div>
  );
}
