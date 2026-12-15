import { Chess } from 'chess.js';

export type LiveRecommendation = { move: string; legal: boolean; san?: string };
const LIVE_MOVE_RE = /(?:\b(?:play|try|recommend|recommendation is|best move is)\b|рекомендую|зіграй|кращий хід|кращий варіант)\s+(?:the move\s+)?([KQRBN]?[a-h]?[1-8]?x?[a-h][1-8](?:=[QRBN])?[+#]?|O-O(?:-O)?[+#]?|[a-h][1-8][a-h][1-8][qrbn]?)(?![a-z0-9])/iu;

export function hasExplicitLiveRecommendation(text: string): boolean {
  return LIVE_MOVE_RE.test(text);
}

/** Only recognize moves attached to explicit recommendation language. */
export function validateLiveRecommendation(
  text: string,
  authoritativeFen: string,
): LiveRecommendation | null {
  const match = text.match(LIVE_MOVE_RE);
  if (!match) return null;
  const move = match[1];
  try {
    const chess = new Chess(authoritativeFen);
    const uci = move.match(/^([a-h][1-8])([a-h][1-8])([qrbn])?$/i);
    const played = uci
      ? chess.move({ from: uci[1], to: uci[2], promotion: uci[3]?.toLowerCase() })
      : chess.move(move);
    return played ? { move, legal: true, san: played.san } : { move, legal: false };
  } catch {
    return { move, legal: false };
  }
}
