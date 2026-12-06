import type { Dispatch, SetStateAction } from 'react';
import { Shuffle } from 'lucide-react';
import type { GameLevel, GameMode, GameStateResponse, Playstyle, StarterMode, UserSession } from '../../types/chessmind';

const LEVEL_CARDS: Array<{ id: GameLevel; title: string; elo: string; desc: string }> = [
  {
    id: 'beginner',
    title: 'Початківець',
    elo: '800–1000 Elo',
    desc: 'Інтерактивні підказки про рух і взяття фігур під час гри.',
  },
  {
    id: 'intermediate',
    title: 'Середній',
    elo: '1100–1750 Elo',
    desc: 'Адаптивний суперник без повторів, підлаштовується під ваш стиль.',
  },
  {
    id: 'advanced',
    title: 'Високий',
    elo: '1800–2100 Elo',
    desc: 'Сильний Stockfish (глибина 13). Підказки лише за вашим запитом.',
  },
  {
    id: 'expert',
    title: 'Експерт',
    elo: '2300–2600+ Elo',
    desc: 'Повна потужність Stockfish 19 без обмежень (глибина 16+).',
  },
];

const GAME_MODE_OPTIONS: Array<{ id: GameMode; label: string }> = [
  { id: 'classic', label: 'Класика' },
  { id: 'blitz', label: 'Бліц (3+2)' },
  { id: 'rapid', label: 'Рапід (10+5)' },
  { id: 'puzzle', label: 'Тактика / Задачі' },
  { id: 'survival', label: 'Виживання (3 життя)' },
  { id: 'training', label: 'Тренування' },
  { id: 'challenge', label: 'Виклик' },
  { id: 'custom', label: 'Власні правила' },
];

const PLAYSTYLE_OPTIONS: Array<{ id: Playstyle; label: string }> = [
  { id: 'balanced', label: 'Збалансований' },
  { id: 'aggressive', label: 'Агресивний' },
  { id: 'defensive', label: 'Захисний' },
  { id: 'tactical', label: 'Тактичний' },
  { id: 'positional', label: 'Позиційний' },
  { id: 'random', label: 'Випадковий' },
];

interface MatchSetupSidebarProps {
  user: UserSession | null;
  isOpen: boolean;
  game: GameStateResponse | null;
  selectedLevel: GameLevel;
  setSelectedLevel: Dispatch<SetStateAction<GameLevel>>;
  selectedMode: GameMode;
  setSelectedMode: Dispatch<SetStateAction<GameMode>>;
  selectedPlaystyle: Playstyle;
  setSelectedPlaystyle: Dispatch<SetStateAction<Playstyle>>;
  selectedStarter: StarterMode;
  setSelectedStarter: Dispatch<SetStateAction<StarterMode>>;
  customTimeMins: number;
  setCustomTimeMins: Dispatch<SetStateAction<number>>;
  customIncrementSec: number;
  setCustomIncrementSec: Dispatch<SetStateAction<number>>;
  customEloInput: number;
  setCustomEloInput: Dispatch<SetStateAction<number>>;
  customFenInput: string;
  setCustomFenInput: Dispatch<SetStateAction<string>>;
  creatingGame: boolean;
  onClose: () => void;
  onCreateGame: (level: GameLevel, starter: StarterMode, mode: GameMode, playstyle: Playstyle) => Promise<void>;
}

export function MatchSetupSidebar({
  user, isOpen, game, selectedLevel, setSelectedLevel, selectedMode, setSelectedMode,
  selectedPlaystyle, setSelectedPlaystyle, selectedStarter, setSelectedStarter,
  customTimeMins, setCustomTimeMins, customIncrementSec, setCustomIncrementSec,
  customEloInput, setCustomEloInput, customFenInput, setCustomFenInput, creatingGame,
  onClose, onCreateGame,
}: MatchSetupSidebarProps) {
  if (!user || !isOpen) return null;
  return (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4 overflow-y-auto">
          <div className="w-full max-w-lg bg-[#121722] border border-white/15 rounded-xl p-5 shadow-2xl space-y-4 my-4 max-h-[92vh] overflow-y-auto chessmind-scroll">
            <div className="flex items-start justify-between gap-3">
              <div>
                <h2 className="text-base font-semibold text-white">
                  Нова партія · {user.username}
                </h2>
                <p className="text-xs text-slate-400 mt-0.5">
                  Оберіть складність, режим гри та стиль суперника.
                </p>
              </div>
              <div className="text-right text-[11px] font-mono shrink-0">
                <div className="text-[#D4A359] font-semibold">
                  Рівень {user.xp_level ?? 1} · {user.xp ?? 0} XP
                </div>
                <div className="text-slate-400">
                  Elo {user.adaptive_elo} · Серія {user.win_streak ?? 0}
                </div>
              </div>
            </div>

            {user.daily_challenge && (
              <div className="rounded-lg bg-[#0B0E14] border border-white/10 px-3 py-2 text-[11px] flex items-center justify-between gap-2">
                <span className="text-slate-300 truncate">{user.daily_challenge.title}</span>
                <span className="font-mono text-[#D4A359] shrink-0">
                  {user.daily_challenge.completed
                    ? `Виконано (+${user.daily_challenge.reward_xp} XP)`
                    : `${user.daily_challenge.progress}/${user.daily_challenge.target}`}
                </span>
              </div>
            )}

            {/* 4 Difficulty Levels */}
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
              {LEVEL_CARDS.map((lvl) => {
                const isRec = user.recommended_level === lvl.id;
                return (
                  <button
                    key={lvl.id}
                    type="button"
                    onClick={() => setSelectedLevel(lvl.id)}
                    className={`px-3 py-2.5 rounded-lg text-left border transition-colors ${
                      selectedLevel === lvl.id
                        ? 'bg-[#D4A359]/15 border-[#D4A359] text-white'
                        : 'bg-[#0B0E14] border-white/10 text-slate-300 hover:text-white'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-1">
                      <span className="text-xs font-semibold">{lvl.title}</span>
                      <span className="text-[10px] font-mono text-[#D4A359]">
                        {isRec ? `Реком. · ${lvl.elo}` : lvl.elo}
                      </span>
                    </div>
                    <div className="text-[11px] text-slate-400 mt-0.5 leading-snug">{lvl.desc}</div>
                  </button>
                );
              })}
            </div>

            {/* Game Modes */}
            <div>
              <div className="text-xs font-medium text-slate-300 mb-1.5">Режим гри</div>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-1.5">
                {GAME_MODE_OPTIONS.map((m) => (
                  <button
                    key={m.id}
                    type="button"
                    onClick={() => setSelectedMode(m.id)}
                    className={`px-2.5 py-1.5 rounded-lg text-[11px] font-medium border transition-colors ${
                      selectedMode === m.id
                        ? 'bg-[#D4A359]/15 border-[#D4A359] text-white'
                        : 'bg-[#0B0E14] border-white/10 text-slate-400 hover:text-white'
                    }`}
                  >
                    {m.label}
                  </button>
                ))}
              </div>
            </div>

            {selectedMode === 'custom' && (
              <div className="grid grid-cols-3 gap-2 bg-[#0B0E14] border border-white/10 rounded-lg p-3 text-xs">
                <label className="space-y-1">
                  <span className="text-[11px] text-slate-400">Хвилин</span>
                  <input
                    type="number"
                    min={1}
                    max={90}
                    value={customTimeMins}
                    onChange={(e) => setCustomTimeMins(Number(e.target.value) || 5)}
                    className="w-full bg-[#121722] border border-white/10 rounded px-2 py-1 text-white font-mono"
                  />
                </label>
                <label className="space-y-1">
                  <span className="text-[11px] text-slate-400">Інкремент (с)</span>
                  <input
                    type="number"
                    min={0}
                    max={60}
                    value={customIncrementSec}
                    onChange={(e) => setCustomIncrementSec(Number(e.target.value) || 0)}
                    className="w-full bg-[#121722] border border-white/10 rounded px-2 py-1 text-white font-mono"
                  />
                </label>
                <label className="space-y-1">
                  <span className="text-[11px] text-slate-400">Elo рушія</span>
                  <input
                    type="number"
                    min={800}
                    max={2800}
                    step={50}
                    value={customEloInput}
                    onChange={(e) => setCustomEloInput(Number(e.target.value) || 1500)}
                    className="w-full bg-[#121722] border border-white/10 rounded px-2 py-1 text-white font-mono"
                  />
                </label>
                <label className="col-span-3 space-y-1">
                  <span className="text-[11px] text-slate-400">Власний FEN (опційно)</span>
                  <input
                    type="text"
                    value={customFenInput}
                    onChange={(e) => setCustomFenInput(e.target.value)}
                    placeholder="Залиште порожнім для стандартної позиції"
                    className="w-full bg-[#121722] border border-white/10 rounded px-2 py-1 text-white font-mono text-[11px]"
                  />
                </label>
              </div>
            )}

            {/* Opponent Playstyle */}
            <div>
              <div className="text-xs font-medium text-slate-300 mb-1.5">Стиль суперника</div>
              <div className="grid grid-cols-3 gap-1.5">
                {PLAYSTYLE_OPTIONS.map((st) => (
                  <button
                    key={st.id}
                    type="button"
                    onClick={() => setSelectedPlaystyle(st.id)}
                    className={`px-2.5 py-1.5 rounded-lg text-[11px] font-medium border transition-colors ${
                      selectedPlaystyle === st.id
                        ? 'bg-[#D4A359]/15 border-[#D4A359] text-white'
                        : 'bg-[#0B0E14] border-white/10 text-slate-400 hover:text-white'
                    }`}
                  >
                    {st.label}
                  </button>
                ))}
              </div>
            </div>

            <div>
              <div className="text-xs font-medium text-slate-300 mb-1.5">Хто ходить першим</div>
              <div className="grid grid-cols-3 gap-2">
                {(
                  [
                    { id: 'random', label: 'Випадково', icon: true },
                    { id: 'white', label: 'Я (Білі)', icon: false },
                    { id: 'black', label: 'Суперник', icon: false },
                  ] as const
                ).map((st) => (
                  <button
                    key={st.id}
                    type="button"
                    onClick={() => setSelectedStarter(st.id)}
                    className={`px-3 py-2 rounded-lg text-xs font-medium border transition-colors flex items-center justify-center gap-1.5 ${
                      selectedStarter === st.id
                        ? 'bg-[#D4A359]/15 border-[#D4A359] text-white'
                        : 'bg-[#0B0E14] border-white/10 text-slate-400 hover:text-white'
                    }`}
                  >
                    {st.icon && <Shuffle className="w-3.5 h-3.5 text-[#D4A359]" />}
                    <span>{st.label}</span>
                  </button>
                ))}
              </div>
            </div>

            <div className="flex items-center justify-end gap-2 pt-1">
              {game && (
                <button
                  type="button"
                  onClick={() => onClose()}
                  className="px-4 py-2 rounded-lg text-xs font-medium text-slate-300 hover:bg-white/5 transition-colors"
                >
                  Скасувати
                </button>
              )}
              <button
                type="button"
                disabled={creatingGame}
                onClick={async () => {
                  await onCreateGame(selectedLevel, selectedStarter, selectedMode, selectedPlaystyle);
                  onClose();
                }}
                className="px-5 py-2.5 rounded-lg bg-[#D4A359] hover:bg-[#DFB26B] disabled:opacity-50 text-[#0B0E14] text-xs font-semibold transition-colors"
              >
                {creatingGame ? 'Запуск...' : 'Почати партію'}
              </button>
            </div>
          </div>
        </div>
  );
}
