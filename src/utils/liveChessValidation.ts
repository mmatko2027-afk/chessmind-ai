import { Chess } from 'chess.js';

export type LiveRecommendation = { move: string; legal: boolean; san?: string };

const CUE_RE = /\b(?:recommend(?:ation)?|suggest|play|try|consider|should|could|can|go with|go for|choose|best move|would play|would choose)\b|рекомендую|рекомендуй|зіграй|зіграйте|спробуй|можна зіграти|кращий хід|кращий варіант/giu;
const UKRAINIAN_MOVE_RE = /(король|ферзь|тура|слон|кінь|пішак)\s+(?:на\s+)?([a-h][1-8])\b/giu;
const MOVE_RE = /(?<![a-z0-9])(?:O-O(?:-O)?[+#]?|0-0(?:-0)?[+#]?|[KQRBN]?[a-h]?[1-8]?x[a-h][1-8](?:=[QRBN])?[+#]?|[KQRBN]?[a-h]?[1-8]?[a-h][1-8](?:=[QRBN])?[+#]?|[a-h][1-8][a-h][1-8][qrbn]?)(?![a-z0-9])/giu;
const BEST_AFTER_MOVE_RE = /((?:O-O(?:-O)?|0-0(?:-0)?|[KQRBN]?[a-h]?[1-8]?x?[a-h][1-8](?:=[QRBN])?[+#]?|[a-h][1-8][a-h][1-8][qrbn]?))\s+(?:is|looks|seems)\s+(?:the\s+)?(?:best|strongest|recommended|good|strong|natural)\b/giu;

function explicitMoveCandidates(text: string): string[] {
  const found: string[] = [];
  for (const clause of text.split(/[.!?;,\n]+/)) {
    const cues = [...clause.matchAll(CUE_RE)];
    for (const cue of cues) {
      if (/\b(?:not|never|don't|do not|shouldn't|wouldn't)\s*$/i.test(clause.slice(Math.max(0, (cue.index ?? 0) - 12), cue.index ?? 0))) continue;
      const start = (cue.index ?? 0) + cue[0].length;
      const segment = clause.slice(start);
      if (/^\s*(?:not|never|avoid)\b/i.test(segment)) continue;
      for (const match of segment.matchAll(MOVE_RE)) {
        const prefix = segment.slice(0, match.index ?? 0).slice(-32);
        if (/(?:король|ферзь|тура|слон|кінь|пішак)\s+(?:на\s+)?$/iu.test(prefix)) continue;
        // Exclude moves explicitly framed as history or as something to avoid.
        if (/\b(?:after|before|earlier|previously|played|plays|responded with|last move|not|never|avoid)\s*$/i.test(prefix)) continue;
        found.push(match[0]);
      }

      // Also support postfixed wording such as “e4 is the best move”.
      const prefix = clause.slice(0, cue.index ?? 0);
      if (/best move|best|strongest|recommended/i.test(cue[0])) {
        const preceding = [...prefix.matchAll(MOVE_RE)].at(-1)?.[0];
        if (preceding) found.push(preceding);
      }
    }
  }
  for (const match of text.matchAll(BEST_AFTER_MOVE_RE)) found.push(match[1]);
  for (const match of text.matchAll(UKRAINIAN_MOVE_RE)) {
    const piece = ({ король: 'K', ферзь: 'Q', тура: 'R', слон: 'B', кінь: 'N', пішак: '' } as Record<string, string>)[match[1].toLowerCase()];
    found.push(`${piece}${match[2]}`);
  }
  return [...new Set(found)];
}

export function hasExplicitLiveRecommendation(text: string): boolean {
  return explicitMoveCandidates(text).length > 0;
}

/** Validate every explicit recommendation independently against the same authoritative position. */
export function validateLiveRecommendations(
  text: string,
  authoritativeFen: string,
): LiveRecommendation[] {
  const candidates = explicitMoveCandidates(text);
  if (!candidates.length) return [];
  let chess: Chess;
  try {
    chess = new Chess(authoritativeFen);
  } catch {
    return candidates.map((move) => ({ move, legal: false }));
  }
  return candidates.map((move) => {
    try {
      const probe = new Chess(chess.fen());
      const uci = move.match(/^([a-h][1-8])([a-h][1-8])([qrbn])?$/i);
      const played = uci
        ? probe.move({ from: uci[1], to: uci[2], promotion: uci[3]?.toLowerCase() })
        : probe.move(move);
      return played ? { move, legal: true, san: played.san } : { move, legal: false };
    } catch {
      return { move, legal: false };
    }
  });
}

/** Audio without a transcript cannot be checked for spoken move recommendations. */
export function isLiveOutputVerifiable(
  text: string,
  authoritativeFen: string | null,
  hasAudio: boolean,
): boolean {
  if (hasAudio && !text.trim()) return false;
  if (!hasExplicitLiveRecommendation(text)) return true;
  if (!authoritativeFen) return false;
  const recommendations = validateLiveRecommendations(text, authoritativeFen);
  return recommendations.length > 0 && recommendations.every((recommendation) => recommendation.legal);
}

/** Backwards-compatible singular helper; any illegal recommendation fails closed. */
export function validateLiveRecommendation(
  text: string,
  authoritativeFen: string,
): LiveRecommendation | null {
  const results = validateLiveRecommendations(text, authoritativeFen);
  if (!results.length) return null;
  return results.find((result) => !result.legal) ?? results[0];
}
