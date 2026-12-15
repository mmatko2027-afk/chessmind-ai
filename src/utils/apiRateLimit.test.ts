import { describe, expect, it } from 'vitest';
import { consumeRateLimit } from './apiRateLimit';

describe('API rate limit counter', () => {
  it('enforces limits and resets at the window boundary', () => {
    const entries = new Map();
    expect(consumeRateLimit(entries, 'login:127.0.0.1', 2, 1000, 10).allowed).toBe(true);
    expect(consumeRateLimit(entries, 'login:127.0.0.1', 2, 1000, 11).allowed).toBe(true);
    expect(consumeRateLimit(entries, 'login:127.0.0.1', 2, 1000, 12).allowed).toBe(false);
    expect(consumeRateLimit(entries, 'login:127.0.0.1', 2, 1000, 1010).allowed).toBe(true);
  });

  it('keeps identities and endpoint buckets independent', () => {
    const entries = new Map();
    consumeRateLimit(entries, 'ai:192.0.2.1', 1, 1000, 10);
    expect(consumeRateLimit(entries, 'ai:192.0.2.1', 1, 1000, 11).allowed).toBe(false);
    expect(consumeRateLimit(entries, 'ai:192.0.2.2', 1, 1000, 11).allowed).toBe(true);
    expect(consumeRateLimit(entries, 'login:192.0.2.1', 1, 1000, 11).allowed).toBe(true);
  });
});
