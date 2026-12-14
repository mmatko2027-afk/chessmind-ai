import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import { AppLayout, type AuthMode, type SidebarTab } from './components/app/AppLayout';
import { useGameWebSocket } from './hooks/useGameWebSocket';
import { useAdminDashboard } from './hooks/useAdminDashboard';
import { apiFetch, getAccessToken, refreshAccessToken, setAccessToken } from './utils/authClient';
import type { SelectedPieceInfo } from './utils/pieceGuides';
import type {
  CoachResponse,
  ErrorResponse,
  GameHistoryItem,
  GameLevel,
  GameMode,
  GameStateResponse,
  HintResponse,
  MoveResponse,
  Playstyle,
  StarterMode,
  UserSession,
} from './types/chessmind';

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
  const coachHistoryRef = useRef<Array<{ role: string; text: string }>>([]);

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
  const timeoutRequestedRef = useRef<string | null>(null);

  const showNotice = useCallback((kind: 'error' | 'info', text: string) => {
    setBannerNotice({ kind, text });
  }, []);

  const dashboard = useAdminDashboard(user, showNotice);
  const { refreshAdminTelemetry, clearAdminData } = dashboard;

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

        if (nextState.status !== 'active') {
          refreshProgression();
        }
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
  

  // Confirm timeout on the server when the active player's clock reaches zero
  useEffect(() => {
    if (!game || game.status !== 'active' || !game.clocks) return;

    const turnKey = game.current_turn === 'white' ? 'white_ms' : 'black_ms';

    if (game.clocks[turnKey] > 0) return;
    if (timeoutRequestedRef.current === game.game_id) return;

    timeoutRequestedRef.current = game.game_id;

    const confirmTimeout = async () => {
      try {
        const res = await apiFetch(
          `/api/games/${game.game_id}/timeout`,
          { method: 'POST' },
        );

        if (!res.ok) {
          throw new Error('Failed to confirm game timeout.');
        }

        const updatedGame = (await res.json()) as GameStateResponse;

        if (updatedGame.status === 'active') {
          timeoutRequestedRef.current = null;
          setGame(updatedGame);
          return;
        }

        setGame(updatedGame);
        fetchHistory();
        refreshProgression();
      } catch (error) {
        console.error('Failed to confirm game timeout:', error);
        showNotice('error', 'Не вдалося підтвердити завершення часу на сервері.');
      }
    };

    confirmTimeout();
  }, [game, fetchHistory, refreshProgression, showNotice]);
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

  const handleGoogleSuccess = useCallback(
    (token: string, googleUser: UserSession) => {
      setAccessToken(token);
      setUser(googleUser);
      setLoginPassword('');
      setLoginError(null);
      setNewGameOpen(true);
      fetchHistory();
    },
    [fetchHistory],
  );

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
            conversation_history: coachHistoryRef.current,
          }),
        });
        const data = await res.json();
        if (res.ok) {
          const response = data as CoachResponse;
          setCoachResponse(response);
          coachHistoryRef.current = [
            ...coachHistoryRef.current,
            { role: 'user', text: question },
            { role: 'assistant', text: response.answer || '' },
          ].slice(-6);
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

  return (
    <AppLayout
      state={{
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
        
      }}
      actions={{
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
        
      }}
      dashboard={dashboard}
    />
  );
}
