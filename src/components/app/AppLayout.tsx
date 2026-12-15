import { lazy, Suspense, type Dispatch, type FormEvent, type SetStateAction } from 'react';
import { LogOut, ShieldCheck, Trophy } from 'lucide-react';
const ChessBoard3D = lazy(() => import('../chess3d/ChessBoard3D').then((module) => ({ default: module.ChessBoard3D })));
const CoachPanel = lazy(() => import('../panels/CoachPanel').then((module) => ({ default: module.CoachPanel })));
const HistoryPanel = lazy(() => import('../panels/HistoryPanel').then((module) => ({ default: module.HistoryPanel })));
const AdminPanel = lazy(() => import('../panels/AdminPanel').then((module) => ({ default: module.AdminPanel })));
import { AuthModal } from '../auth/AuthModal';
import { MatchSetupSidebar } from '../game/MatchSetupSidebar';
import type { useAdminDashboard } from '../../hooks/useAdminDashboard';
import type { SelectedPieceInfo } from '../../utils/pieceGuides';
import type {
  CoachResponse,
  ErrorResponse,
  GameHistoryItem,
  GameLevel,
  GameMode,
  GameStateResponse,
  Playstyle,
  StarterMode,
  UserSession,
} from '../../types/chessmind';

export type SidebarTab = 'coach' | 'history' | 'admin';
export type AuthMode = 'admin' | 'login' | 'register';

interface AppLayoutState {
  activeTab: SidebarTab;
  zenMode: boolean;
  authChecked: boolean;
  user: UserSession | null;
  authMode: AuthMode;
  loginName: string;
  loginEmail: string;
  loginPassword: string;
  loginBusy: boolean;
  loginError: string | null;
  newGameOpen: boolean;
  selectedLevel: GameLevel;
  selectedMode: GameMode;
  selectedPlaystyle: Playstyle;
  selectedStarter: StarterMode;
  customTimeMins: number;
  customIncrementSec: number;
  customEloInput: number;
  customFenInput: string;
  creatingGame: boolean;
  game: GameStateResponse | null;
  moveBusy: boolean;
  selectedPiece: SelectedPieceInfo | null;
  hintMove: { from: string; to: string } | null;
  gameOverDismissedForId: string | null;
  coachResponse: CoachResponse | null;
  coachError: ErrorResponse | null;
  coachLoading: boolean;
  autoFallback: boolean;
  history: GameHistoryItem[];
  historyLoading: boolean;
  previewFen: string | null;
  bannerNotice: { kind: 'error' | 'info'; text: string } | null;
}

interface AppLayoutActions {
  setActiveTab: Dispatch<SetStateAction<SidebarTab>>;
  setZenMode: Dispatch<SetStateAction<boolean>>;
  setAuthMode: Dispatch<SetStateAction<AuthMode>>;
  setLoginName: Dispatch<SetStateAction<string>>;
  setLoginEmail: Dispatch<SetStateAction<string>>;
  setLoginPassword: Dispatch<SetStateAction<string>>;
  setLoginError: Dispatch<SetStateAction<string | null>>;
  setNewGameOpen: Dispatch<SetStateAction<boolean>>;
  setSelectedLevel: Dispatch<SetStateAction<GameLevel>>;
  setSelectedMode: Dispatch<SetStateAction<GameMode>>;
  setSelectedPlaystyle: Dispatch<SetStateAction<Playstyle>>;
  setSelectedStarter: Dispatch<SetStateAction<StarterMode>>;
  setCustomTimeMins: Dispatch<SetStateAction<number>>;
  setCustomIncrementSec: Dispatch<SetStateAction<number>>;
  setCustomEloInput: Dispatch<SetStateAction<number>>;
  setCustomFenInput: Dispatch<SetStateAction<string>>;
  setSelectedPiece: Dispatch<SetStateAction<SelectedPieceInfo | null>>;
  setAutoFallback: Dispatch<SetStateAction<boolean>>;
  setPreviewFen: Dispatch<SetStateAction<string | null>>;
  setGameOverDismissedForId: Dispatch<SetStateAction<string | null>>;
  handleLogout: () => Promise<void>;
  fetchHistory: () => Promise<void>;
  handleAttemptMove: (from: string, to: string, promotion?: string) => Promise<void>;
  handleAskCoach: (question: string) => Promise<CoachResponse | null>;
  handleRequestHint: () => Promise<void>;
  handleResignGame: () => Promise<void>;
  handleGoogleSuccess: (token: string, user: UserSession) => void;
  handleAuthSubmit: (event: FormEvent<HTMLFormElement>) => Promise<void>;
  createNewGame: (
    level: GameLevel,
    starterMode: StarterMode,
    mode?: GameMode,
    playstyle?: Playstyle,
  ) => Promise<void>;
}

interface AppLayoutProps {
  state: AppLayoutState;
  actions: AppLayoutActions;
  dashboard: ReturnType<typeof useAdminDashboard>;
}

const INITIAL_FEN = 'rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1';

export function AppLayout({ state, actions, dashboard }: AppLayoutProps) {
  const {
    activeTab,
    zenMode,
    authChecked,
    user,
    authMode,
    loginName,
    loginEmail,
    loginPassword,
    loginBusy,
    loginError,
    newGameOpen,
    selectedLevel,
    selectedMode,
    selectedPlaystyle,
    selectedStarter,
    customTimeMins,
    customIncrementSec,
    customEloInput,
    customFenInput,
    creatingGame,
    game,
    moveBusy,
    selectedPiece,
    hintMove,
    gameOverDismissedForId,
    coachResponse,
    coachError,
    coachLoading,
    autoFallback,
    history,
    historyLoading,
    previewFen,
    bannerNotice,
  } = state;
  const {
    setActiveTab,
    setZenMode,
    setAuthMode,
    setLoginName,
    setLoginEmail,
    setLoginPassword,
    setLoginError,
    setNewGameOpen,
    setSelectedLevel,
    setSelectedMode,
    setSelectedPlaystyle,
    setSelectedStarter,
    setCustomTimeMins,
    setCustomIncrementSec,
    setCustomEloInput,
    setCustomFenInput,
    setSelectedPiece,
    setAutoFallback,
    setPreviewFen,
    setGameOverDismissedForId,
    handleLogout,
    fetchHistory,
    handleAttemptMove,
    handleAskCoach,
    handleRequestHint,
    handleResignGame,
    handleAuthSubmit,
    createNewGame,
    handleGoogleSuccess,
  } = actions;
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
  } = dashboard;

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
      (move) =>
        move.color === game.player_color &&
        (move.quality === 'mistake' || move.quality === 'inaccuracy'),
    ).length ?? 0;
  const gameBlunders =
    game?.moves.filter((move) => move.color === game.player_color && move.quality === 'blunder')
      .length ?? 0;

  return (
    <div className="h-screen w-screen flex flex-col bg-[#0B0E14] text-[#E6E9EF] overflow-hidden">
      {/* Minimalist Top Bar */}
      <header className="h-14 px-6 border-b border-white/[0.08] bg-[#0F141E] flex items-center justify-between gap-6 shrink-0">
        <a
          href="#top"
          onClick={(event) => {
            event.preventDefault();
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
            onClick={() => setZenMode((value) => !value)}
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
        <section className="flex-1 min-w-0 min-h-0 relative overflow-hidden">
          {user ? (
          <Suspense fallback={<div className="h-full w-full bg-[#090D14]" aria-label="Loading chess scene" />}>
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
            onToggleZenMode={() => setZenMode((value) => !value)}
            onAttemptMove={handleAttemptMove}
            onSelectPiece={setSelectedPiece}
            capturedWhite={game?.captured.white || []}
            capturedBlack={game?.captured.black || []}
            status={game?.status || 'active'}
          />
          </Suspense>
          ) : <div className="h-full w-full bg-[#090D14]" />}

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
                <Suspense fallback={<div className="p-4 text-xs text-slate-400">Loading coach…</div>}>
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
                  userRole={state.user?.role === 'admin' ? 'admin' : 'player'}
                />
                </Suspense>
              )}

              {activeTab === 'history' && (
                <Suspense fallback={<div className="p-4 text-xs text-slate-400">Loading history…</div>}>
                <HistoryPanel
                  history={history}
                  loading={historyLoading}
                  onRefresh={fetchHistory}
                  onPreviewFen={setPreviewFen}
                />
                </Suspense>
              )}

              {activeTab === 'admin' && user?.role === 'admin' && (
                <Suspense fallback={<div className="p-4 text-xs text-slate-400">Loading administration…</div>}>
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
                </Suspense>
              )}
            </div>
          </aside>
        )}
      </main>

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
        onGoogleSuccess={handleGoogleSuccess}
      />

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
                  : game.status === 'timeout'
                    ? 'Час вичерпано.'
                    : game.status === 'resigned'
                      ? 'Партію завершено здачею.'
                      : game.status === 'survival_over'
                        ? 'Усі 3 життя вичерпано.'
                        : game.status === 'stalemate'
                          ? 'Пат. Нічия за правилами шахів.'
                          : 'Нічия за правилами шахів.'}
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
