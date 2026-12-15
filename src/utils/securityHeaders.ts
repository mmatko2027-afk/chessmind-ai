export const SECURITY_HEADERS = {
  'X-Content-Type-Options': 'nosniff',
  'Referrer-Policy': 'strict-origin-when-cross-origin',
  'X-Frame-Options': 'DENY',
  'Content-Security-Policy': [
    "default-src 'self'", "base-uri 'self'", "object-src 'none'",
    "frame-ancestors 'none'", "script-src 'self'", "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
    "img-src 'self' data: blob:", "font-src 'self' data: https://fonts.gstatic.com",
    "media-src 'self' blob:", "worker-src 'self' blob:", "connect-src 'self' ws: wss:",
  ].join('; '),
} as const;

export const DEVELOPMENT_SECURITY_HEADERS = {
  ...SECURITY_HEADERS,
  'Content-Security-Policy': SECURITY_HEADERS['Content-Security-Policy']
    .replace("script-src 'self'", "script-src 'self' 'unsafe-inline'"),
} as const;
