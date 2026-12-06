import * as THREE from 'three';
import { Chess, type Square } from 'chess.js';
import type { SelectedPieceInfo } from '../../utils/pieceGuides';

interface BoardInteractionOptions {
  canvas: HTMLCanvasElement;
  camera: THREE.Camera;
  squareHitMeshes: THREE.Mesh[];
  getFen: () => string;
  getSelectedSquare: () => string | null;
  isDisabled: () => boolean;
  getPlayerColor: () => 'white' | 'black';
  getOpponent: () => 'stockfish' | 'maia' | 'human';
  setSelectedSquare: (square: string | null) => void;
  setLegalTargets: (squares: string[]) => void;
  setCaptureTargets: (squares: string[]) => void;
  setPromotionPending: (move: { from: string; to: string } | null) => void;
  onAttemptMove: (from: string, to: string) => void;
  onSelectPiece?: (info: SelectedPieceInfo | null) => void;
}

export function attachBoardInteraction({
  canvas,
  camera,
  squareHitMeshes,
  getFen,
  getSelectedSquare,
  isDisabled,
  getPlayerColor,
  getOpponent,
  setSelectedSquare,
  setLegalTargets,
  setCaptureTargets,
  setPromotionPending,
  onAttemptMove,
  onSelectPiece,
}: BoardInteractionOptions): () => void {
  const raycaster = new THREE.Raycaster();
  raycaster.layers.set(1);
  const pointer = new THREE.Vector2();
  let pointerDownPos = { x: 0, y: 0 };

  const onPointerDown = (event: PointerEvent) => {
    pointerDownPos = { x: event.clientX, y: event.clientY };
  };

  const clearSelection = () => {
    setSelectedSquare(null);
    setLegalTargets([]);
    setCaptureTargets([]);
    onSelectPiece?.(null);
  };

  const onPointerUp = (event: PointerEvent) => {
    if (isDisabled()) return;
    if (Math.hypot(event.clientX - pointerDownPos.x, event.clientY - pointerDownPos.y) > 6) return;

    const rect = canvas.getBoundingClientRect();
    pointer.x = ((event.clientX - rect.left) / rect.width) * 2 - 1;
    pointer.y = -((event.clientY - rect.top) / rect.height) * 2 + 1;
    raycaster.setFromCamera(pointer, camera);

    const hits = raycaster.intersectObjects(squareHitMeshes, false);
    if (hits.length === 0) return;

    const clickedSquare = hits[0].object.userData.square as Square;
    const chess = new Chess(getFen());
    const currentSelection = getSelectedSquare();

    if (currentSelection) {
      if (currentSelection === clickedSquare) {
        clearSelection();
        return;
      }

      const legalMoves = chess.moves({ square: currentSelection as Square, verbose: true });
      const matchingMoves = legalMoves.filter((move) => move.to === clickedSquare);
      if (matchingMoves.length > 0) {
        if (matchingMoves.some((move) => Boolean(move.promotion))) {
          setPromotionPending({ from: currentSelection, to: clickedSquare });
        } else {
          onAttemptMove(currentSelection, clickedSquare);
        }
        clearSelection();
        return;
      }
    }

    const piece = chess.get(clickedSquare);
    const allowedColor =
      getOpponent() === 'human'
        ? chess.turn()
        : getPlayerColor() === 'white'
          ? 'w'
          : 'b';
    if (piece && piece.color === chess.turn() && piece.color === allowedColor) {
      const moves = chess.moves({ square: clickedSquare, verbose: true });
      const quiet = moves.filter((move) => !move.captured).map((move) => move.to);
      const captures = moves.filter((move) => Boolean(move.captured)).map((move) => move.to);
      setSelectedSquare(clickedSquare);
      setLegalTargets(quiet);
      setCaptureTargets(captures);
      onSelectPiece?.({
        square: clickedSquare,
        type: piece.type,
        color: piece.color,
        legalCount: quiet.length,
        captureCount: captures.length,
      });
    } else {
      clearSelection();
    }
  };

  canvas.addEventListener('pointerdown', onPointerDown);
  canvas.addEventListener('pointerup', onPointerUp);
  return () => {
    canvas.removeEventListener('pointerdown', onPointerDown);
    canvas.removeEventListener('pointerup', onPointerUp);
  };
}
