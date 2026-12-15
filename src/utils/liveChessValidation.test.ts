import { describe, expect, it } from 'vitest';
import { hasExplicitLiveRecommendation, validateLiveRecommendation } from './liveChessValidation';

const startFen = 'rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1';

describe('Live chess recommendation validation', () => {
  it('checks explicit SAN and UCI recommendations against the supplied server position', () => {
    expect(validateLiveRecommendation('I recommend e4.', startFen)).toMatchObject({ legal: true, san: 'e4' });
    expect(validateLiveRecommendation('Play e2e4.', startFen)).toMatchObject({ legal: true, san: 'e4' });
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
});
