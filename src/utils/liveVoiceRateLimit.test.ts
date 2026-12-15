import { describe, expect, it } from 'vitest';
import { consumeRateLimit, type RateLimitEntry } from './apiRateLimit';

describe('Live Voice streaming limits', () => {
  it('allows a normal three-minute stream of 4096-sample, 16 kHz chunks', () => {
    const perSession = new Map<string, RateLimitEntry>();
    const perIp = new Map<string, RateLimitEntry>();
    // 4096 samples take 256 ms, or about 235 messages per minute.
    for (let second = 0; second < 180; second++) {
      for (let chunk = 0; chunk < 4; chunk++) {
        const now = second * 1000 + chunk * 250;
        expect(consumeRateLimit(perSession, 'session', 900, 60_000, now).allowed).toBe(true);
        expect(consumeRateLimit(perIp, 'ip', 1800, 60_000, now).allowed).toBe(true);
      }
    }
  });

  it('restricts abusive session and shared-IP traffic', () => {
    const perSession = new Map<string, RateLimitEntry>();
    const perIp = new Map<string, RateLimitEntry>();
    for (let i = 0; i < 900; i++) consumeRateLimit(perSession, 'session', 900, 60_000, 1);
    expect(consumeRateLimit(perSession, 'session', 900, 60_000, 1).allowed).toBe(false);
    for (let i = 0; i < 1800; i++) consumeRateLimit(perIp, 'ip', 1800, 60_000, 1);
    expect(consumeRateLimit(perIp, 'ip', 1800, 60_000, 1).allowed).toBe(false);
  });
});
