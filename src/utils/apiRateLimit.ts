export type RateLimitEntry = { count: number; resetAt: number };

/** Fixed-window counter. Callers must build keys from trusted socket identity. */
export function consumeRateLimit(
  entries: Map<string, RateLimitEntry>,
  key: string,
  limit: number,
  windowMs: number,
  now = Date.now(),
): { allowed: boolean; remaining: number; resetAt: number } {
  let entry = entries.get(key);
  if (!entry || entry.resetAt <= now) {
    entry = { count: 0, resetAt: now + windowMs };
  }
  entry.count += 1;
  entries.set(key, entry);
  return {
    allowed: entry.count <= limit,
    remaining: Math.max(0, limit - entry.count),
    resetAt: entry.resetAt,
  };
}
