import { Eye, EyeOff, RotateCcw, RefreshCw } from 'lucide-react';
import type { SelectedPieceInfo } from '../../utils/pieceGuides';

import type { Square } from 'chess.js';
import type { Dispatch, RefObject, SetStateAction } from 'react';
export interface BoardOverlayHUDProps {
  mountRef: RefObject<HTMLDivElement | null>;
  currentTurn: 'white' | 'black';
  starterNote: string;
  isCheck: boolean;
  selectedSquare: string | null;
  legalTargets: string[];
  captureTargets: string[];
  capturedWhite: string[];
  capturedBlack: string[];
  webglError: string | null;
  promotionPending: { from: string; to: string } | null;
  status: string;
  controlsCollapsed: boolean;
  cameraPreset: 'white' | 'black' | 'top' | 'iso';
  applyCameraPreset: (preset: 'white' | 'black' | 'top' | 'iso') => void;
  autoFlip: boolean;
  onToggleZenMode: () => void;
  zenMode: boolean;
  setPromotionPending: Dispatch<SetStateAction<{ from: string; to: string } | null>>;
  onAttemptMove: (from: string, to: string, promotion?: string) => Promise<void>;
  setControlsCollapsed: Dispatch<SetStateAction<boolean>>;
  setAutoFlip: Dispatch<SetStateAction<boolean>>;
}
const PIECE_UNICODE: Record<string, string> = {
  p: '♟',
  n: '♞',
  b: '♝',
  r: '♜',
  q: '♛',
};
export function BoardOverlayHUD({
  mountRef,
  currentTurn,
  starterNote,
  isCheck,
  selectedSquare,
  legalTargets,
  captureTargets,
  capturedWhite,
  capturedBlack,
  webglError,
  promotionPending,
  status,
  setPromotionPending,
  onAttemptMove,
  controlsCollapsed,
  setControlsCollapsed,
  cameraPreset,
  applyCameraPreset,
  setAutoFlip,
  autoFlip,
  onToggleZenMode,
  zenMode,
}: BoardOverlayHUDProps) {
  return (
    <div className="relative w-full h-full min-h-0 bg-[#0B0E14] overflow-hidden select-none">
      {/* Dedicated WebGL Mount Container */}
      <div ref={mountRef} className="w-full h-full overflow-hidden cursor-grab active:cursor-grabbing" />

      {/* Minimal Top-Left Unboxed Turn & Starter Readout */}
      <div className="pointer-events-none absolute top-4 left-4 right-4 flex items-start justify-between gap-4">
        <div className="bg-[#121722]/85 border border-white/10 rounded-lg px-3.5 py-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs max-w-[75%]">
          <span className="font-medium text-white whitespace-nowrap">
            {status === 'active'
              ? currentTurn === 'white'
                ? 'Хід білих'
                : 'Хід чорних'
              : status === 'checkmate'
                ? 'Мат'
                : 'Нічия'}
          </span>
          {starterNote && (
            <>
              <span className="text-slate-600" aria-hidden="true">
                ·
              </span>
              <span className="text-slate-300">{starterNote}</span>
            </>
          )}
          {isCheck && status === 'active' && (
            <>
              <span className="text-slate-600" aria-hidden="true">
                ·
              </span>
              <span className="font-semibold text-red-400 whitespace-nowrap">Шах королю</span>
            </>
          )}
          {selectedSquare && (
            <>
              <span className="text-slate-600" aria-hidden="true">
                ·
              </span>
              <span className="font-mono text-[#D4A359] tabular-nums whitespace-nowrap">
                {selectedSquare.toUpperCase()} ({legalTargets.length + captureTargets.length} ходів)
              </span>
            </>
          )}
        </div>

        {(capturedWhite.length > 0 || capturedBlack.length > 0) && (
          <div className="bg-[#121722]/85 border border-white/10 rounded-lg px-3 py-1.5 flex items-center gap-3 text-sm">
            {capturedWhite.length > 0 && (
              <span className="text-[#E8D3A2] tracking-wider" title="Збиті білими">
                {capturedWhite.map((p) => PIECE_UNICODE[p] || p).join('')}
              </span>
            )}
            {capturedWhite.length > 0 && capturedBlack.length > 0 && (
              <span className="text-slate-600 text-xs" aria-hidden="true">
                ·
              </span>
            )}
            {capturedBlack.length > 0 && (
              <span className="text-slate-400 tracking-wider" title="Збиті чорними">
                {capturedBlack.map((p) => PIECE_UNICODE[p] || p).join('')}
              </span>
            )}
          </div>
        )}
      </div>

      {/* WebGL Error Fallback */}
      {webglError && (
        <div className="absolute inset-0 flex items-center justify-center bg-[#0B0E14]/95 p-6 text-center">
          <div className="max-w-sm border border-white/10 bg-[#121722] rounded-xl p-5">
            <p className="text-sm text-slate-200">{webglError}</p>
          </div>
        </div>
      )}

      {/* Pawn Promotion Overlay Modal */}
      {promotionPending && (
        <div className="absolute inset-0 z-20 flex items-center justify-center bg-black/60">
          <div className="bg-[#121722] border border-white/15 rounded-xl p-5 shadow-2xl max-w-xs w-full">
            <h3 className="text-sm font-semibold text-white mb-1">Перетворення пішака</h3>
            <p className="text-xs text-slate-400 mb-4">
              Оберіть фігуру для поля {promotionPending.to.toUpperCase()}
            </p>
            <div className="grid grid-cols-4 gap-2">
              {[
                { key: 'q', label: 'Ферзь', symbol: '♛' },
                { key: 'r', label: 'Тура', symbol: '♜' },
                { key: 'b', label: 'Слон', symbol: '♝' },
                { key: 'n', label: 'Кінь', symbol: '♞' },
              ].map((opt) => (
                <button
                  key={opt.key}
                  type="button"
                  onClick={() => {
                    const p = promotionPending;
                    setPromotionPending(null);
                    onAttemptMove(p.from, p.to, opt.key);
                  }}
                  className="flex flex-col items-center justify-center py-2.5 px-2 rounded-lg bg-[#1A2130] hover:bg-[#D4A359]/20 border border-white/10 hover:border-[#D4A359]/60 text-white transition-colors"
                >
                  <span className="text-xl leading-none mb-1">{opt.symbol}</span>
                  <span className="text-[11px] text-slate-300">{opt.label}</span>
                </button>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* Collapsible Bottom Control Dock */}
      <div
        className={`absolute left-1/2 -translate-x-1/2 z-10 flex flex-col items-center transition-transform duration-200 ease-out ${
          controlsCollapsed ? 'bottom-0 translate-y-[calc(100%-32px)]' : 'bottom-4 translate-y-0'
        }`}
      >
        <button
          type="button"
          onClick={() => setControlsCollapsed((v) => !v)}
          className="px-3 py-1 rounded-t-lg bg-[#121722]/90 border border-b-0 border-white/10 text-[11px] font-medium text-slate-300 hover:text-white transition-colors whitespace-nowrap"
        >
          {controlsCollapsed ? '▴ Показати камеру' : '▾ Сховати камеру'}
        </button>

        <div className="bg-[#121722]/92 border border-white/10 rounded-xl px-2.5 py-2 flex items-center gap-1.5 shadow-xl max-w-[92vw] overflow-x-auto">
          {(
            [
              { id: 'white', label: 'Білі' },
              { id: 'black', label: 'Чорні' },
              { id: 'iso', label: 'Ізометрія' },
              { id: 'top', label: 'Зверху' },
            ] as const
          ).map((cam) => (
            <button
              key={cam.id}
              type="button"
              onClick={() => applyCameraPreset(cam.id)}
              className={`px-3 py-1.5 rounded-lg text-xs font-medium transition-colors whitespace-nowrap shrink-0 ${
                cameraPreset === cam.id
                  ? 'bg-[#D4A359] text-[#0B0E14]'
                  : 'text-slate-300 hover:bg-white/5 hover:text-white'
              }`}
            >
              {cam.label}
            </button>
          ))}

          <div className="w-px h-5 bg-white/10 mx-1 shrink-0" />

          <button
            type="button"
            onClick={() => setAutoFlip((v) => !v)}
            className={`px-3 py-1.5 rounded-lg text-xs font-medium flex items-center gap-1.5 transition-colors whitespace-nowrap shrink-0 ${
              autoFlip
                ? 'bg-emerald-500/20 text-emerald-300 border border-emerald-500/40'
                : 'text-slate-300 hover:bg-white/5 hover:text-white border border-transparent'
            }`}
            title="Автоматично розвертати дошку під активного гравця"
          >
            <RefreshCw className="w-3.5 h-3.5" />
            <span>Автоповорот</span>
          </button>

          <button
            type="button"
            onClick={() => applyCameraPreset(cameraPreset)}
            className="p-1.5 rounded-lg text-slate-300 hover:bg-white/5 hover:text-white transition-colors shrink-0"
            title="Скинути кут камери"
            aria-label="Скинути кут камери"
          >
            <RotateCcw className="w-3.5 h-3.5" />
          </button>

          <button
            type="button"
            onClick={onToggleZenMode}
            className="px-3 py-1.5 rounded-lg text-xs font-medium flex items-center gap-1.5 text-slate-300 hover:bg-white/5 hover:text-white transition-colors whitespace-nowrap shrink-0"
            title="Перемкнути повноекранний режим (клавіша H)"
          >
            {zenMode ? <Eye className="w-3.5 h-3.5" /> : <EyeOff className="w-3.5 h-3.5" />}
            <span>{zenMode ? 'Показати панель' : 'Тільки 3D'}</span>
          </button>
        </div>
      </div>
    </div>
  );
}