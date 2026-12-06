// скрипт React/TypeScript для головного компонента додатку ChessMind, який керує станом користувача, ігровим процесом, підказками AI, історією ігор та адміністративними функціями.
import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import { LogOut, ShieldCheck, Trophy } from 'lucide-react';
import { ChessBoard3D } from './components/chess3d/ChessBoard3D';
import { CoachPanel } from './components/panels/CoachPanel';
import { HistoryPanel } from './components/panels/HistoryPanel';
import { AdminPanel } from './components/panels/AdminPanel';
import { AuthModal } from './components/auth/AuthModal';
import { MatchSetupSidebar } from './components/game/MatchSetupSidebar';
import { useGameWebSocket } from './hooks/useGameWebSocket';
import { useAdminDashboard } from './hooks/useAdminDashboard';
import { apiFetch, getAccessToken, refreshAccessToken, setAccessToken } from './utils/authClient';
import type { SelectedPieceInfo } from './utils/pieceGuides';
import type {
  AdminActivitySummary,
  AiRoutingConfig,
  AiRoutingConfigResponse,
  AiUsageDashboardResponse,
  AiUsageMetrics,
  AuditLogEntry,
  CoachResponse,
  EngineEvalSnapshot,
  ErrorResponse,
  GameHistoryItem,
  GameLevel,
  GameMode,
  GameStateResponse,
  HintResponse,
  MoveResponse,
  Playstyle,
  StarterMode,
  TelemetryLogEntry,
  UsagePeriod,
  UsageQuotaConfig,
  UserRole,
  UserSession,
} from './types/chessmind';

type SidebarTab = 'coach' | 'history' | 'admin';
type AuthMode = 'admin' | 'login' | 'register';
// Початковий FEN для шахової дошки (стандартна стартова позиція)
const INITIAL_FEN = 'rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1';

export default function App() {
  const [activeTab, setActiveTab] = useState<SidebarTab>('coach');
  const [zenMode, setZenMode] = useState(false);

  // Auth state
  const [authChecked, setAuthChecked] = useState(false);
  const [user, setUser] = useState<UserSession | null>(null);
  const [authMode, setAuthMode] = useState<AuthMode>('login');
  const [loginName, setLoginName] = useState('');
  const [loginEmail, setLoginEmail] = useState('');
  const [loginPassword, setLoginPassword] = useState('');
  const [loginBusy, setLoginBusy] = useState(false);
  const [loginError, setLoginError] = useState<string | null>(null);

  // Match setup
  const [newGameOpen, setNewGameOpen] = useState(false);
  const [selectedLevel, setSelectedLevel] = useState<GameLevel>('beginner');
  const [selectedMode, setSelectedMode] = useState<GameMode>('classic');
  const [selectedPlaystyle, setSelectedPlaystyle] = useState<Playstyle>('balanced');
  const [selectedStarter, setSelectedStarter] = useState<StarterMode>('random');
  const [customTimeMins, setCustomTimeMins] = useState(5);
  const [customIncrementSec, setCustomIncrementSec] = useState(3);
  const [customEloInput, setCustomEloInput] = useState(1500);
  const [customFenInput, setCustomFenInput] = useState('');
  const [creatingGame, setCreatingGame] = useState(false);

  // Active game & board state
  const [game, setGame] = useState<GameStateResponse | null>(null);
  const [moveBusy, setMoveBusy] = useState(false);
  const [selectedPiece, setSelectedPiece] = useState<SelectedPieceInfo | null>(null);
  const [hintMove, setHintMove] = useState<{ from: string; to: string } | null>(null);
  const [gameOverDismissedForId, setGameOverDismissedForId] = useState<string | null>(null);

  // Coach & model fallback state
  const [coachResponse, setCoachResponse] = useState<CoachResponse | null>(null);
  const [coachError, setCoachError] = useState<ErrorResponse | null>(null);
  const [coachLoading, setCoachLoading] = useState(false);
  const [autoFallback, setAutoFallback] = useState(true);

  // History state
  const [history, setHistory] = useState<GameHistoryItem[]>([]);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [previewFen, setPreviewFen] = useState<string | null>(null);

  // Notice banner
  const [bannerNotice, setBannerNotice] = useState<{
    kind: 'error' | 'info';
    text: string;
  } | null>(null);

  const initDoneRef = useRef(false);

  const showNotice = useCallback((kind: 'error' | 'info', text: string) => {
    setBannerNotice({ kind, text });
  }, []);

  const {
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
  } = useAdminDashboard(user, showNotice);

  useEffect(() => {
    if (!bannerNotice) return;
    const t = setTimeout(() => setBannerNotice(null), 4500);
    return () => clearTimeout(t);
  }, [bannerNotice]);

  const fetchHistory = useCallback(async () => {
    setHistoryLoading(true);
    try {
      const res = await apiFetch('/api/games/history');
      if (res.ok) {
        const data = (await res.json()) as { games?: GameHistoryItem[] };
        setHistory(data.games ?? []);
      }
    } finally {
      setHistoryLoading(false);
    }
  }, []);

  const { wsConnected, sendMove } = useGameWebSocket({
    gameId: game?.game_id ?? null,
    onGameState: useCallback(
      (nextState) => {
        setGame((prev) => {
          if (
            prev &&
            prev.game_id === nextState.game_id &&
            nextState.moves.length < prev.moves.length
          ) {
            return prev;
          }
          return nextState;
        });
        setMoveBusy(false);
        setHintMove(null);
        fetchHistory();
      },
      [fetchHistory],
    ),
    onError: useCallback(
      (err) => {
        setMoveBusy(false);
        showNotice('error', err.message);
      },
      [showNotice],
    ),
  });

  const loadSession = useCallback(async () => {
    const res = await apiFetch('/api/auth/me', {}, false);
    const data = (await res.json()) as {
      authenticated: boolean;
      user: UserSession | null;
    };

    if (data.authenticated && data.user) {
      setUser(data.user);
      if (data.user.recommended_level) {
        setSelectedLevel(data.user.recommended_level);
      }
      setNewGameOpen(true);
      fetchHistory();
      return true;
    }
    return false;
  }, [fetchHistory]);

  const refreshProgression = useCallback(async () => {
    if (!user) return;
    try {
      const res = await apiFetch('/api/games/progression');
      if (res.ok) {
        const prog = await res.json();
        setUser((prev) => (prev ? { ...prev, ...prog } : prev));
      }
    } catch {
      // Ignore
    }
  }, [user]);

  // Live chess clock client tick for Blitz/Rapid/Custom timed modes
  useEffect(() => {
    if (!game || game.status !== 'active' || !game.clocks) return;
    const interval = setInterval(() => {
      setGame((prev) => {
        if (!prev || prev.status !== 'active' || !prev.clocks) return prev;
        const turnKey = prev.current_turn === 'white' ? 'white_ms' : 'black_ms';
        const nextMs = Math.max(0, prev.clocks[turnKey] - 1000);
        return {
          ...prev,
          clocks: {
            ...prev.clocks,
            [turnKey]: nextMs,
          },
        };
      });
    }, 1000);
    return () => clearInterval(interval);
  }, [game?.game_id, game?.status, Boolean(game?.clocks)]);

  // Bootstrap session check
  useEffect(() => {
    if (initDoneRef.current) return;
    initDoneRef.current = true;

    (async () => {
      try {
        const ok = await loadSession();
        if (!ok) {
          const refreshed = await refreshAccessToken();
          if (refreshed) {
            await loadSession();
          }
        }
      } finally {
        setAuthChecked(true);
      }
    })();
  }, [loadSession]);

  const handleAuthSubmit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const isAdminLogin = authMode === 'admin';
    const email = loginEmail.trim().toLowerCase();
    if (!email || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
      setLoginError('Вкажіть коректну електронну адресу.');
      return;
    }
    if (isAdminLogin && loginName.trim().length < 2) {
      setLoginError('Введіть імʼя адміністратора.');
      return;
    }
    if (loginPassword.length < (isAdminLogin ? 32 : 8)) {
      setLoginError(
        isAdminLogin
          ? 'Секрет доступу має містити щонайменше 32 символи.'
          : 'Пароль повинен містити щонайменше 8 символів.',
      );
      return;
    }
    if (authMode === 'register' && loginName.trim().length < 2) {
      setLoginError('Введіть імʼя гравця (мінімум 2 символи).');
      return;
    }

    setLoginBusy(true);
    setLoginError(null);
    try {
      const endpoint = isAdminLogin
        ? '/api/auth/admin/login'
        : authMode === 'register'
          ? '/api/auth/register'
          : '/api/auth/login';
      const body = isAdminLogin
        ? { username: loginName.trim(), email, secret: loginPassword }
        : authMode === 'register'
          ? { username: loginName.trim(), email, password: loginPassword }
          : { email, password: loginPassword };

      const res = await apiFetch(
        endpoint,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        },
        false,
      );
      const data = (await res.json()) as {
        user?: UserSession;
        access_token?: string;
        error?: { message?: string };
      };
      if (res.ok && data.user) {
        if (data.access_token) setAccessToken(data.access_token);
        setUser(data.user);
        setLoginPassword('');
        setNewGameOpen(true);
        fetchHistory();
      } else if (data.error?.message) {
        setLoginError(data.error.message);
      }
    } finally {
      setLoginBusy(false);
    }
  };

  const handleLogout = async () => {
    await apiFetch('/api/auth/logout', { method: 'POST' }, false);
    setAccessToken(null);
    setUser(null);
    setGame(null);
    setPreviewFen(null);
    setActiveTab('coach');
    setNewGameOpen(false);
    clearAdminData();
  };

  const createNewGame = useCallback(
    async (
      level: GameLevel,
      starterMode: StarterMode,
      mode: GameMode = selectedMode,
      playstyle: Playstyle = selectedPlaystyle,
    ) => {
      setCreatingGame(true);
      try {
        const payload: Record<string, unknown> = {
          level,
          starter_mode: starterMode,
          game_mode: mode,
          playstyle,
        };
        if (mode === 'custom') {
          payload.time_minutes = customTimeMins;
          payload.increment_sec = customIncrementSec;
          payload.custom_elo = customEloInput;
          if (customFenInput.trim()) payload.custom_fen = customFenInput.trim();
        }
        const res = await apiFetch('/api/games', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        });
        if (res.ok) {
          const data = (await res.json()) as GameStateResponse;
          setGame(data);
          setPreviewFen(null);
          setActiveTab('coach');
          setCoachResponse(null);
          setCoachError(null);
          setHintMove(null);
          setGameOverDismissedForId(null);
          showNotice('info', data.starter_note);
          fetchHistory();
          refreshProgression();
        } else {
          const err = await res.json().catch(() => null);
          showNotice('error', err?.error?.message || 'Не вдалося створити партію.');
        }
      } finally {
        setCreatingGame(false);
      }
    },
    [
      selectedMode,
      selectedPlaystyle,
      customTimeMins,
      customIncrementSec,
      customEloInput,
      customFenInput,
      fetchHistory,
      refreshProgression,
      showNotice,
    ],
  );

  const handleResignGame = useCallback(async () => {
    if (!game || game.status !== 'active') return;
    const res = await apiFetch(`/api/games/${game.game_id}/resign`, { method: 'POST' });
    if (res.ok) {
      const data = (await res.json()) as GameStateResponse;
      setGame(data);
      fetchHistory();
      refreshProgression();
    }
  }, [game, fetchHistory, refreshProgression]);

  const handleAttemptMove = useCallback(
    async (from: string, to: string, promotion?: string) => {
      if (!game || moveBusy || previewFen) return;
      setMoveBusy(true);
      setHintMove(null);
      const uci = `${from}${to}${promotion ?? ''}`;

      if (wsConnected && sendMove(uci)) {
        return;
      }

      try {
        const res = await apiFetch(`/api/games/${game.game_id}/moves`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ move: uci }),
        });
        const data = await res.json();
        if (res.ok) {
          const moveData = data as MoveResponse;
          setGame(moveData);
          if (moveData.unlocked_achievements?.length) {
            showNotice('info', `Нове досягнення: ${moveData.unlocked_achievements[0].title}!`);
          }
          fetchHistory();
          refreshProgression();
        } else if (data.error) {
          showNotice('error', data.error.message);
        }
      } finally {
        setMoveBusy(false);
      }
    },
    [game, moveBusy, previewFen, wsConnected, sendMove, fetchHistory, refreshProgression, showNotice],
  );

  const handleAskCoach = useCallback(
    async (question: string): Promise<CoachResponse | null> => {
      setCoachLoading(true);
      setCoachError(null);
      try {
        const res = await apiFetch('/api/coach/explain', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            game_id: game?.game_id ?? null,
            question,
            position: game?.fen ?? 'current',
            auto_fallback: autoFallback,
          }),
        });
        const data = await res.json();
        if (res.ok) {
          setCoachResponse(data as CoachResponse);
          refreshAdminTelemetry();
          return data as CoachResponse;
        } else {
          setCoachError(data as ErrorResponse);
          return null;
        }
      } finally {
        setCoachLoading(false);
      }
    },
    [game, autoFallback, refreshAdminTelemetry],
  );

  const handleRequestHint = useCallback(async () => {
    if (!game || game.status !== 'active') return;
    if (hintMove) {
      setHintMove(null);
      return;
    }
    setCoachLoading(true);
    setCoachError(null);
    try {
      const res = await apiFetch('/api/coach/hint', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          game_id: game.game_id,
          auto_fallback: autoFallback,
        }),
      });
      const data = await res.json();
      if (res.ok) {
        const hintRes = data as HintResponse;
        setGame((prev) => (prev ? { ...prev, engine_eval: hintRes.engine_eval } : prev));
        if (hintRes.hint_move) {
          setHintMove({
            from: hintRes.hint_move.from,
            to: hintRes.hint_move.to,
          });
        }
        setCoachResponse(hintRes.coach);
        refreshAdminTelemetry();
      } else {
        setCoachError(data as ErrorResponse);
      }
    } finally {
      setCoachLoading(false);
    }
  }, [game, hintMove, autoFallback, refreshAdminTelemetry]);

  const tabs: Array<{ id: SidebarTab; label: string }> = [
    { id: 'coach', label: 'Партія' },
    { id: 'history', label: 'Історія' },
    ...(user?.role === 'admin' ? ([{ id: 'admin', label: 'Адмін-панель' }] as const) : []),
  ];

  const isGameOver = Boolean(game && game.status !== 'active');
  const showGameOverModal =
    isGameOver && game && gameOverDismissedForId !== game.game_id && !newGameOpen;

  const gameMistakes =
    game?.moves.filter(
      (m) => m.color === game.player_color && (m.quality === 'mistake' || m.quality === 'inaccuracy'),
    ).length ?? 0;
  const gameBlunders =
    game?.moves.filter((m) => m.color === game.player_color && m.quality === 'blunder').length ?? 0;

  return (
    <div className="h-screen w-screen flex flex-col bg-[#0B0E14] text-[#E6E9EF] overflow-hidden">
      {/* Minimalist Top Bar */}
      <header className="h-14 px-6 border-b border-white/[0.08] bg-[#0F141E] flex items-center justify-between gap-6 shrink-0">
        <a
          href="#top"
          onClick={(e) => {
            e.preventDefault();
            setZenMode(false);
          }}
          className="flex items-center gap-2 text-lg font-bold tracking-tight text-white font-display whitespace-nowrap shrink-0"
        >
          <svg
            viewBox="0 0 24 24"
            className="w-5 h-5 text-[#D4A359] shrink-0"
            fill="currentColor"
            aria-hidden="true"
          >
            <circle cx="12" cy="6.5" r="3" />
            <rect x="8.5" y="9.9" width="7" height="1.6" rx="0.8" />
            <path d="M9.6 11.9h4.8l1.7 5.6H7.9l1.7-5.6Z" />
            <rect x="6" y="18.2" width="12" height="2.6" rx="1" />
          </svg>
          <span>ChessMind</span>
        </a>

        <nav className="flex items-center gap-6 text-sm font-medium">
          {tabs.map((item) => {
            const isActive = !zenMode && activeTab === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => {
                  setActiveTab(item.id);
                  setZenMode(false);
                  if (item.id !== 'history') {
                    setPreviewFen(null);
                  }
                  if (item.id === 'history') {
                    fetchHistory();
                  }
                  if (item.id === 'admin') {
                    refreshAdminTelemetry();
                    refreshAdminData();
                  }
                }}
                className={`py-1 border-b-2 transition-colors whitespace-nowrap shrink-0 ${
                  isActive
                    ? 'border-[#D4A359] text-white'
                    : 'border-transparent text-slate-400 hover:text-white'
                }`}
              >
                {item.label}
              </button>
            );
          })}
          <button
            type="button"
            onClick={() => setZenMode((v) => !v)}
            className={`hidden sm:inline-block py-1 border-b-2 transition-colors whitespace-nowrap shrink-0 ${
              zenMode
                ? 'border-[#D4A359] text-white'
                : 'border-transparent text-slate-400 hover:text-white'
            }`}
          >
            3D-сцена
          </button>
        </nav>

        <div className="flex items-center gap-3 shrink-0">
          {user && (
            <div className="hidden md:flex items-center gap-2 text-xs">
              <div className="text-right leading-tight">
                <div className="flex items-center justify-end gap-1.5">
                  <span className="font-semibold text-white">{user.username}</span>
                  {user.role === 'admin' && (
                    <span className="px-1.5 py-0.5 rounded bg-[#D4A359]/20 border border-[#D4A359]/45 text-[#D4A359] font-mono text-[10px] font-semibold tracking-wider">
                      ADMIN
                    </span>
                  )}
                </div>
                <div className="text-[11px] font-mono text-slate-400">{user.email}</div>
              </div>
            </div>
          )}

          <button
            type="button"
            disabled={!user}
            onClick={() => setNewGameOpen(true)}
            className="px-4 py-2 rounded-lg bg-[#D4A359] hover:bg-[#DFB26B] disabled:opacity-40 text-[#0B0E14] text-xs font-semibold transition-colors whitespace-nowrap shrink-0"
          >
            Нова партія
          </button>
        </div>
      </header>

      {/* Main Split Workspace */}
      <main className="flex-1 min-h-0 flex flex-col lg:flex-row relative overflow-hidden">
        {/* Primary 3D Chessboard Stage */}
        <section className="flex-1 min-w-0 min-h-0 relative overflow-hidden">
          <ChessBoard3D
            gameId={game?.game_id}
            fen={previewFen || game?.fen || INITIAL_FEN}
            currentTurn={game?.current_turn || 'white'}
            playerColor={game?.player_color || 'white'}
            opponent={game?.opponent || 'maia'}
            starterNote={previewFen ? 'Режим перегляду історії партії' : game?.starter_note}
            isCheck={!previewFen && (game?.is_check || false)}
            lastMove={previewFen ? null : game?.last_move || null}
            hintMove={previewFen ? null : hintMove}
            disabled={!user || !game || moveBusy || game.status !== 'active' || Boolean(previewFen)}
            zenMode={zenMode}
            onToggleZenMode={() => setZenMode((v) => !v)}
            onAttemptMove={handleAttemptMove}
            onSelectPiece={setSelectedPiece}
            capturedWhite={game?.captured.white || []}
            capturedBlack={game?.captured.black || []}
            status={game?.status || 'active'}
          />

          {bannerNotice && (
            <div
              className={`absolute top-16 left-4 z-20 max-w-md rounded-lg px-3.5 py-2.5 text-xs border shadow-lg ${
                bannerNotice.kind === 'error'
                  ? 'bg-red-950/90 border-red-500/40 text-red-100'
                  : 'bg-[#121722]/95 border-[#D4A359]/40 text-slate-100'
              }`}
            >
              {bannerNotice.text}
            </div>
          )}
        </section>

        {/* Right Minimalist Sidebar */}
        {!zenMode && (
          <aside className="w-full lg:w-[430px] xl:w-[470px] h-[46vh] lg:h-full border-t lg:border-t-0 lg:border-l border-white/[0.08] bg-[#121722] flex flex-col min-h-0 shrink-0">
            <div className="px-4 py-2.5 border-b border-white/[0.07] flex items-center justify-between gap-2 text-[11px] text-slate-400 shrink-0">
              <div className="flex items-center gap-2 min-w-0 truncate">
                {user && (
                  <>
                    <span className="font-semibold text-white truncate">{user.username}</span>
                    {user.role === 'admin' && (
                      <span className="px-1.5 py-0.5 rounded bg-[#D4A359]/20 border border-[#D4A359]/40 text-[#D4A359] font-mono text-[10px] font-semibold tracking-wider shrink-0">
                        ADMIN
                      </span>
                    )}
                    <span className="text-slate-500 font-mono truncate">{user.email}</span>
                  </>
                )}
              </div>

              {user && (
                <div className="flex items-center gap-2 shrink-0">
                  {user.role === 'admin' && (
                    <span
                      className="text-emerald-400 flex items-center gap-1"
                      title="Розширені права доступу адміністратора"
                    >
                      <ShieldCheck className="w-3.5 h-3.5" />
                      <span className="hidden sm:inline">Повний доступ</span>
                    </span>
                  )}
                  <button
                    type="button"
                    onClick={handleLogout}
                    className="text-slate-400 hover:text-white flex items-center gap-1 transition-colors"
                    title="Вийти"
                  >
                    <LogOut className="w-3 h-3" />
                    <span>Вийти</span>
                  </button>
                </div>
              )}
            </div>

            <div className="flex-1 min-h-0">
              {activeTab === 'coach' && (
                <CoachPanel
                  game={game}
                  selectedPiece={selectedPiece}
                  coachResponse={coachResponse}
                  coachError={coachError}
                  coachLoading={coachLoading}
                  autoFallback={autoFallback}
                  onToggleAutoFallback={setAutoFallback}
                  onAskCoach={handleAskCoach}
                  onRequestHint={handleRequestHint}
                  onResignGame={handleResignGame}
                  hintActive={Boolean(hintMove)}
                />
              )}

              {activeTab === 'history' && (
                <HistoryPanel
                  history={history}
                  loading={historyLoading}
                  onRefresh={fetchHistory}
                  onPreviewFen={setPreviewFen}
                />
              )}

              {activeTab === 'admin' && user?.role === 'admin' && (
                <AdminPanel
                  currentUser={user}
                  logs={logs}
                  usage={usage}
                  sseConnected={sseConnected}
                  filterRequestId={filterRequestId}
                  onChangeFilterRequestId={setFilterRequestId}
                  onClearLogs={handleClearLogs}
                  onUpdateTokenLimit={handleUpdateTokenLimit}
                  users={adminUsers}
                  primaryAdminEmail={primaryAdminEmail}
                  auditLogs={auditLogs}
                  activity={adminActivity}
                  onRefreshAdminData={refreshAdminData}
                  onChangeUserRole={handleChangeUserRole}
                  usageDashboard={usageDashboard}
                  usagePeriod={usagePeriod}
                  usageUserFilter={usageUserFilter}
                  usageProviderFilter={usageProviderFilter}
                  onChangeUsageFilters={handleChangeUsageFilters}
                  onSaveQuotas={handleSaveQuotas}
                  aiRouting={aiRouting}
                  onUpdateAiRouting={handleUpdateAiRouting}
                  onResetCircuits={handleResetCircuits}
                />
              )}
            </div>
          </aside>
        )}
      </main>

      {/* Step 1: Admin environment credentials or player account */}
      <AuthModal
        visible={authChecked && !user}
        authMode={authMode}
        setAuthMode={setAuthMode}
        loginName={loginName}
        setLoginName={setLoginName}
        loginEmail={loginEmail}
        setLoginEmail={setLoginEmail}
        loginPassword={loginPassword}
        setLoginPassword={setLoginPassword}
        loginBusy={loginBusy}
        loginError={loginError}
        setLoginError={setLoginError}
        onSubmit={handleAuthSubmit}
      />

      {/* Step 2: Difficulty, Playstyle & Mode Setup Modal */}
      <MatchSetupSidebar
        user={user}
        isOpen={newGameOpen}
        game={game}
        selectedLevel={selectedLevel}
        setSelectedLevel={setSelectedLevel}
        selectedMode={selectedMode}
        setSelectedMode={setSelectedMode}
        selectedPlaystyle={selectedPlaystyle}
        setSelectedPlaystyle={setSelectedPlaystyle}
        selectedStarter={selectedStarter}
        setSelectedStarter={setSelectedStarter}
        customTimeMins={customTimeMins}
        setCustomTimeMins={setCustomTimeMins}
        customIncrementSec={customIncrementSec}
        setCustomIncrementSec={setCustomIncrementSec}
        customEloInput={customEloInput}
        setCustomEloInput={setCustomEloInput}
        customFenInput={customFenInput}
        setCustomFenInput={setCustomFenInput}
        creatingGame={creatingGame}
        onClose={() => setNewGameOpen(false)}
        onCreateGame={createNewGame}
      />

      {/* End-of-Game Modal (Victory / Defeat / Draw) */}
      {showGameOverModal && game && (
        <div className="fixed inset-0 z-40 flex items-center justify-center bg-black/65 p-4">
          <div className="w-full max-w-sm bg-[#121722] border border-white/15 rounded-xl p-6 shadow-2xl space-y-4 text-center">
            <Trophy
              className={`w-9 h-9 mx-auto ${
                game.winner === game.player_color
                  ? 'text-[#D4A359]'
                  : game.winner === 'draw'
                    ? 'text-slate-300'
                    : 'text-red-400'
              }`}
            />
            <div>
              <h2 className="text-lg font-bold text-white">
                {game.winner === 'draw'
                  ? 'Нічия!'
                  : game.winner === game.player_color
                    ? 'Перемога!'
                    : 'Партію завершено'}
              </h2>
              <p className="text-xs text-slate-400 mt-1">
                {game.status === 'checkmate'
                  ? game.winner === game.player_color
                    ? 'Ви поставили мат супернику.'
                    : 'Суперник поставив мат.'
                  : 'Пат або нічия за правилами шахів.'}
              </p>
            </div>

            <div className="grid grid-cols-3 gap-2 text-xs bg-[#0B0E14] border border-white/[0.08] rounded-lg p-3 tabular-nums">
              <div>
                <div className="text-[11px] text-slate-400">Ходів</div>
                <div className="font-mono font-semibold text-white mt-0.5">{game.moves.length}</div>
              </div>
              <div>
                <div className="text-[11px] text-slate-400">Неточності</div>
                <div className="font-mono font-semibold text-amber-300 mt-0.5">{gameMistakes}</div>
              </div>
              <div>
                <div className="text-[11px] text-slate-400">Грубі</div>
                <div className="font-mono font-semibold text-red-400 mt-0.5">{gameBlunders}</div>
              </div>
            </div>

            <div className="flex items-center gap-2 pt-1">
              <button
                type="button"
                onClick={() => {
                  setGameOverDismissedForId(game.game_id);
                  setActiveTab('history');
                  fetchHistory();
                }}
                className="flex-1 py-2.5 px-3 rounded-lg bg-[#1A2130] hover:bg-[#232D42] border border-white/10 text-xs font-medium text-white transition-colors"
              >
                Історія та розбір
              </button>
              <button
                type="button"
                onClick={() => {
                  setGameOverDismissedForId(game.game_id);
                  setNewGameOpen(true);
                }}
                className="flex-1 py-2.5 px-3 rounded-lg bg-[#D4A359] hover:bg-[#DFB26B] text-[#0B0E14] text-xs font-semibold transition-colors"
              >
                Нова партія
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
