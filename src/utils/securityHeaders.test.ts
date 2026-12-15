import { describe, expect, it } from 'vitest';
import { DEVELOPMENT_SECURITY_HEADERS, SECURITY_HEADERS } from './securityHeaders';

describe('production security header policy', () => {
  it('sets content sniffing, referrer, and frame protections', () => {
    expect(SECURITY_HEADERS['X-Content-Type-Options']).toBe('nosniff');
    expect(SECURITY_HEADERS['Referrer-Policy']).toBe('strict-origin-when-cross-origin');
    expect(SECURITY_HEADERS['X-Frame-Options']).toBe('DENY');
    expect(SECURITY_HEADERS['Content-Security-Policy']).toContain("frame-ancestors 'none'");
  });

  it('allows same-origin app assets, WebSocket connections, and current inline styles', () => {
    const policy = SECURITY_HEADERS['Content-Security-Policy'];
    expect(policy).toContain("script-src 'self'");
    expect(policy).toContain("style-src 'self' 'unsafe-inline'");
    expect(policy).toContain('https://fonts.googleapis.com');
    expect(policy).toContain('https://fonts.gstatic.com');
    expect(policy).toContain('connect-src \'self\' ws: wss:');
    expect(policy).toContain('img-src \'self\' data: blob:');
    expect(policy).toContain("worker-src 'self' blob:");
  });

  it('allows the React Refresh preamble only in development', () => {
    const policy = DEVELOPMENT_SECURITY_HEADERS['Content-Security-Policy'];
    expect(policy).toContain("script-src 'self' 'unsafe-inline'");
    expect(SECURITY_HEADERS['Content-Security-Policy']).not.toContain("script-src 'self' 'unsafe-inline'");
  });
});
