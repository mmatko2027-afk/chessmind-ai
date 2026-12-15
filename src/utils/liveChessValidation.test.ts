import { describe, expect, it } from 'vitest';
import { hasExplicitLiveRecommendation, isLiveOutputVerifiable, validateLiveRecommendation, validateLiveRecommendations } from './liveChessValidation';

const startFen = 'rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1';

describe('Live chess recommendation validation', () => {
  it('checks explicit SAN and UCI recommendations against the supplied server position', () => {
    expect(validateLiveRecommendation('I recommend e4.', startFen)).toMatchObject({ legal: true, san: 'e4' });
    expect(validateLiveRecommendation('Play e2e4.', startFen)).toMatchObject({ legal: true, san: 'e4' });
    expect(validateLiveRecommendation('Play e2e5.', startFen)?.legal).toBe(false);
    expect(validateLiveRecommendation('I recommend Qh5.', startFen)?.legal).toBe(false);
    expect(validateLiveRecommendation('Рекомендую Qh5.', startFen)?.legal).toBe(false);
  });

  it('leaves ordinary conversation unclassified', () => {
    expect(validateLiveRecommendation('The position looks comfortable for you.', startFen)).toBeNull();
    expect(hasExplicitLiveRecommendation('The position looks comfortable for you.')).toBe(false);
  });

  it('recognizes explicit recommendations even when no authoritative position exists', () => {
    expect(hasExplicitLiveRecommendation('I recommend e4.')).toBe(true);
  });

  it('recognizes Ukrainian piece names and square descriptions', () => {
    expect(validateLiveRecommendation('Рекомендую кінь f3.', startFen)).toMatchObject({ legal: true, san: 'Nf3' });
    const openFen = '4k3/8/8/8/8/8/8/4KB2 w - - 0 1';
    expect(validateLiveRecommendation('Слон на c4.', openFen)).toMatchObject({ legal: true, san: 'Bc4' });
    expect(validateLiveRecommendation('Тура на h8.', startFen)?.legal).toBe(false);
  });

  it('validates indirect language and every move in a multi-move recommendation', () => {
    expect(validateLiveRecommendation('You should consider e4.', startFen)).toMatchObject({ legal: true, san: 'e4' });
    expect(validateLiveRecommendations('You can play e4 or d4.', startFen)).toEqual([
      { move: 'e4', legal: true, san: 'e4' },
      { move: 'd4', legal: true, san: 'd4' },
    ]);
    expect(validateLiveRecommendations('Try e4 or Qh5.', startFen).some((move) => !move.legal)).toBe(true);
  });

  it('does not classify historical notation without recommendation context', () => {
    expect(hasExplicitLiveRecommendation('Earlier you played e4, then your opponent played e5.')).toBe(false);
    expect(validateLiveRecommendations('Earlier you played e4, then your opponent played e5.', startFen)).toEqual([]);
    expect(hasExplicitLiveRecommendation('You should not play Qh5.')).toBe(false);
    expect(validateLiveRecommendations('Try e4 after your opponent played Qh5.', startFen)).toEqual([
      { move: 'e4', legal: true, san: 'e4' },
    ]);
  });

  it('supports postfixed “best” wording and fails closed on invalid FEN', () => {
    expect(validateLiveRecommendation('e4 is the best move.', startFen)).toMatchObject({ legal: true, san: 'e4' });
    expect(validateLiveRecommendations('I recommend e4.', 'bad fen')).toEqual([{ move: 'e4', legal: false }]);
  });

  it('does not forward speech audio whose transcript is unavailable', () => {
    expect(isLiveOutputVerifiable('', startFen, true)).toBe(false);
    expect(isLiveOutputVerifiable('Your position is comfortable.', null, false)).toBe(true);
    expect(isLiveOutputVerifiable('I recommend e4.', startFen, true)).toBe(true);
    expect(isLiveOutputVerifiable('I recommend Qh5.', startFen, false)).toBe(false);
  });
});
