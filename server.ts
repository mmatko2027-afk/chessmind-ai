// скрипт TypeScript для запуску гібридного серверу ChessMind, який проксіює REST API та WebSocket-з'єднання до Python-бекенду, керує процесом Python, обробляє аутентифікацію користувачів та інтегрується з Gemini Live Voice Coach через @google/genai.
import 'dotenv/config';
import { spawn, type ChildProcess } from 'node:child_process';
import crypto from 'node:crypto';
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { GoogleGenAI, Modality, type LiveServerMessage } from '@google/genai';
import express, { type Request, type Response } from 'express';
import { WebSocketServer, type WebSocket } from 'ws';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const PORT = Number(process.env.PORT) || 3000;
const PYTHON_PORT = Number(process.env.PYTHON_BACKEND_PORT) || 8001;
const PYTHON_HOST = '127.0.0.1';
const GEMINI_VOICE_MODEL =
  process.env.GEMINI_LIVE_MODEL?.trim() ||
  process.env.GEMINI_VOICE_MODEL?.trim() ||
  'gemini-4-live';
const MAX_LIVE_SESSION_MS = 180_000;
const MAX_RESTART_ATTEMPTS = 5;

let pythonProc: ChildProcess | null = null;
let restartAttempts = 0;
let shuttingDown = false;

function startPythonBackend(): void {
  const pyBin = process.env.PYTHON_BIN || (process.platform === 'win32' ? 'python' : 'python3');
  pythonProc = spawn(pyBin, ['-u', '-m', 'backend.server'], {
    cwd: __dirname,
    env: {
      ...process.env,
      PYTHON_BACKEND_PORT: String(PYTHON_PORT),
      PYTHONUTF8: '1',
    },
    stdio: ['ignore', 'pipe', 'pipe'],
  });

  pythonProc.stdout?.on('data', (chunk: Buffer) => {
    const text = chunk.toString('utf-8').trim();
    if (text) console.log(`[python] ${text}`);
  });
  pythonProc.stderr?.on('data', (chunk: Buffer) => {
    const text = chunk.toString('utf-8').trim();
    if (text) console.error(`[python:err] ${text}`);
  });
  pythonProc.on('exit', (code) => {
    if (shuttingDown) return;
    if (code === 78) {
      console.error('[python] fatal configuration error (exit 78); stopping hybrid server.');
      process.exit(1);
    }
    if (restartAttempts >= MAX_RESTART_ATTEMPTS) {
      console.error(`[python] exceeded ${MAX_RESTART_ATTEMPTS} restart attempts; exiting.`);
      process.exit(1);
    }
    const delayMs = Math.min(16000, 1000 * 2 ** restartAttempts);
    restartAttempts += 1;
    console.error(`[python] exited (${code}); retry #${restartAttempts} in ${delayMs}ms...`);
    setTimeout(startPythonBackend, delayMs);
  });
}

async function waitForPythonHealth(timeoutMs = 10000): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const ok = await new Promise<boolean>((resolve) => {
        const req = http.get(
          { hostname: PYTHON_HOST, port: PYTHON_PORT, path: '/health', timeout: 800 },
          (res) => {
            res.resume();
            resolve(res.statusCode === 200);
          },
        );
        req.on('error', () => resolve(false));
        req.on('timeout', () => {
          req.destroy();
          resolve(false);
        });
      });
      if (ok) {
        restartAttempts = 0;
        return;
      }
    } catch {
      // Retry
    }
    await new Promise((r) => setTimeout(r, 200));
  }
  throw new Error(`Python backend did not respond on ${PYTHON_HOST}:${PYTHON_PORT}`);
}

function proxyToPython(req: Request, res: Response): void {
  const headers: http.OutgoingHttpHeaders = { ...req.headers };
  delete headers.connection;
  headers['x-forwarded-host'] = req.headers['x-forwarded-host'] || req.headers.host || `localhost:${PORT}`;
  headers['x-forwarded-proto'] =
    req.headers['x-forwarded-proto'] || (req.secure ? 'https' : 'http');

  const proxyReq = http.request(
    {
      hostname: PYTHON_HOST,
      port: PYTHON_PORT,
      path: req.originalUrl,
      method: req.method,
      headers,
    },
    (proxyRes) => {
      res.status(proxyRes.statusCode || 502);
      for (const [k, v] of Object.entries(proxyRes.headers)) {
        if (v !== undefined && k.toLowerCase() !== 'transfer-encoding') {
          res.setHeader(k, v);
        }
      }
      if (typeof res.flushHeaders === 'function') {
        res.flushHeaders();
      }
      proxyRes.pipe(res);
    },
  );

  proxyReq.on('error', (err) => {
    if (!res.headersSent) {
      res.status(502).json({
        error: {
          kind: 'python_backend_unavailable',
          message: `Python backend недоступний: ${err.message}`,
          retryable: true,
          request_id: String(req.header('X-Request-ID') || '-'),
        },
      });
    } else {
      res.end();
    }
  });

  req.pipe(proxyReq);
}

async function callPythonJson<T>(
  method: string,
  targetPath: string,
  headers: Record<string, string>,
  body?: unknown,
): Promise<{ status: number; data: T }> {
  const payload = body !== undefined ? JSON.stringify(body) : undefined;
  return new Promise((resolve, reject) => {
    const reqHeaders: http.OutgoingHttpHeaders = { ...headers };
    if (payload !== undefined) {
      reqHeaders['content-type'] = 'application/json';
      reqHeaders['content-length'] = Buffer.byteLength(payload);
    }
    const req = http.request(
      {
        hostname: PYTHON_HOST,
        port: PYTHON_PORT,
        path: targetPath,
        method,
        headers: reqHeaders,
      },
      (res) => {
        const chunks: Buffer[] = [];
        res.on('data', (c: Buffer) => chunks.push(c));
        res.on('end', () => {
          const text = Buffer.concat(chunks).toString('utf-8');
          try {
            resolve({ status: res.statusCode || 500, data: JSON.parse(text) as T });
          } catch {
            resolve({ status: res.statusCode || 500, data: {} as T });
          }
        });
      },
    );
    req.on('error', reject);
    if (payload !== undefined) req.write(payload);
    req.end();
  });
}

function extractWsAuthHeaders(req: http.IncomingMessage): {
  headers: Record<string, string>;
  token: string;
} {
  const headers: Record<string, string> = {};

  if (req.headers.cookie) {
    headers.cookie = req.headers.cookie;
  }

  const protocols = String(
    req.headers['sec-websocket-protocol'] || '',
  )
    .split(',')
    .map((value) => value.trim())
    .filter(Boolean);

  const tokenProtocol = protocols.find((value) =>
    value.startsWith('bearer.'),
  );

  if (tokenProtocol) {
    const token = tokenProtocol.slice('bearer.'.length);

    if (/^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/.test(token)) {
      headers.authorization = `Bearer ${token}`;
    }
  }

  if (req.headers.cookie) {
    headers.cookie = req.headers.cookie;
  }

  return { headers, token: headers.authorization ? 'provided' : '' };
}

async function startServer() {
  const activeLiveUsers = new Set<string>();
  startPythonBackend();
  await waitForPythonHealth();

  const app = express();
  app.set('trust proxy', 1);

  // Proxy REST, SSE telemetry, PDF exports, and Health directly to Python backend
  app.all('/health', proxyToPython);
  app.use('/api', proxyToPython);

  const distPath = path.resolve(__dirname, 'dist');
  const isProd = process.env.NODE_ENV === 'production' && fs.existsSync(distPath);

  if (!isProd) {
    const { createServer: createViteServer } = await import('vite');
    const vite = await createViteServer({
      server: { middlewareMode: true, hmr: process.env.DISABLE_HMR !== 'true' },
      appType: 'spa',
    });
    app.use(vite.middlewares);
  } else {
    app.use(express.static(distPath));
    app.get('*', (_req, res) => {
      res.sendFile(path.join(distPath, 'index.html'));
    });
  }

  const server = http.createServer(app);
  const wsOptions = {
    noServer: true,
    handleProtocols: (protocols: Set<string>) =>
      protocols.has('chessmind') ? 'chessmind' : false,
  };

  const gameWss = new WebSocketServer(wsOptions);
  const liveWss = new WebSocketServer(wsOptions);

  // WebSocket 1: Chess Moves -> bridged to authoritative Python backend
  gameWss.on('connection', async (ws: WebSocket, req: http.IncomingMessage) => {
    const pathname = (req.url || '').split('?')[0];
    const gameId = decodeURIComponent(pathname.replace('/ws/games/', ''));
    const { headers } = extractWsAuthHeaders(req);

    try {
      const authRes = await callPythonJson<{ game?: unknown; error?: { message: string } }>(
        'GET',
        `/internal/ws/auth?game_id=${encodeURIComponent(gameId)}`,
        headers,
      );
      if (authRes.status !== 200 || !authRes.data.game) {
        ws.send(
          JSON.stringify({
            type: 'error',
            payload: authRes.data.error || {
              kind: 'unauthorized',
              message: 'Доступ до WebSocket гри відхилено.',
              retryable: false,
              request_id: '-',
            },
          }),
        );
        ws.close();
        return;
      }
      ws.send(JSON.stringify({ type: 'game_state', payload: authRes.data.game }));
    } catch {
      ws.close();
      return;
    }

    ws.on('message', async (raw) => {
      try {
        const msg = JSON.parse(raw.toString()) as { type?: string; move?: string };
        if (msg.type === 'sync') {
          const syncRes = await callPythonJson<{ game?: unknown }>(
            'GET',
            `/internal/ws/auth?game_id=${encodeURIComponent(gameId)}`,
            headers,
          );
          if (syncRes.status === 200 && syncRes.data.game) {
            ws.send(JSON.stringify({ type: 'game_state', payload: syncRes.data.game }));
          }
        } else if (msg.type === 'make_move' && msg.move) {
          const mvRes = await callPythonJson<{ error?: unknown }>(
            'POST',
            `/internal/ws/games/${encodeURIComponent(gameId)}/move`,
            headers,
            { move: msg.move },
          );
          if (mvRes.status === 200) {
            ws.send(JSON.stringify({ type: 'move_applied', payload: mvRes.data }));
          } else {
            ws.send(
              JSON.stringify({
                type: 'error',
                payload: mvRes.data.error || {
                  kind: 'move_failed',
                  message: 'Не вдалося виконати хід.',
                  retryable: false,
                  request_id: '-',
                },
              }),
            );
          }
        }
      } catch {
        // Ignore malformed messages
      }
    });
  });

    // WebSocket 2: Gemini Live Voice Coach (server-side @google/genai, authorized via Python)
  liveWss.on('connection', async (clientWs: WebSocket, req: http.IncomingMessage) => {
    const { headers } = extractWsAuthHeaders(req);
    let userId = '';

    try {
      const authRes = await callPythonJson<{
        user?: { username?: string; user_id?: string };
        error?: { message?: string };
      }>(
        'GET',
        '/internal/ws/live/auth',
        headers,
      );

      if (authRes.status !== 200 || !authRes.data.user) {
        const message =
          authRes.status === 429
            ? authRes.data.error?.message || 'Вичерпано ліміт голосового AI.'
            : 'Необхідна авторизація для голосового тренера.';

        clientWs.send(
          JSON.stringify({
            type: 'error',
            code: authRes.status === 429 ? 'budget_exceeded' : 'unauthorized',
            message,
          }),
        );

        clientWs.close();
        return;
      }

      userId = authRes.data.user.user_id || '';

      if (!userId) {
        clientWs.close();
        return;
      }

      if (activeLiveUsers.has(userId)) {
        clientWs.send(
          JSON.stringify({
            type: 'error',
            code: 'session_already_active',
            message: 'У вас уже відкрита активна голосова сесія.',
          }),
        );

        clientWs.close();
        return;
      }

      activeLiveUsers.add(userId);
    } catch {
      clientWs.close();
      return;
    }

    try {
    const apiKey = (process.env.GEMINI_API_KEY || '').trim();
    if (!apiKey) {
      activeLiveUsers.delete(userId);

      clientWs.send(
        JSON.stringify({
          type: 'error',
          message: 'GEMINI_API_KEY не налаштовано на сервері. Додайте ключ у Secrets для голосового режиму.',
        }),
      );

      clientWs.close();
      return;
    }

    const aiClient = new GoogleGenAI({
      apiKey,
      httpOptions: {
        apiVersion: 'v1beta',
        headers: {
          'User-Agent': 'aistudio-build',
        },
      },
    });

    type LiveSessionType = Awaited<ReturnType<typeof aiClient.live.connect>>;
    let liveSession: LiveSessionType | null = null;

    let sessionStartedAt = 0;
    const sessionUsage = {
      promptTokenCount: 0,
      responseTokenCount: 0,
    };

    let pendingTurnUsage: {
      promptTokenCount: number;
      responseTokenCount: number;
    } | null = null;

    let sessionTimer: ReturnType<typeof setTimeout> | null = null;

    try {
      liveSession = await aiClient.live.connect({
        model: GEMINI_VOICE_MODEL,
        config: {
          responseModalities: [Modality.AUDIO],
          inputAudioTranscription: {},
          outputAudioTranscription: {},
          systemInstruction:
            'Ти — живий українськомовний шаховий тренер ChessMind. Відповідай лаконічно (2-3 речення). Аналізуй поточну позицію за FEN, враховуй рівень гравця, найкращий хід Stockfish, оцінку позиції та матову оцінку. Не вигадуй ходи або результати аналізу. Якщо даних недостатньо, прямо скажи про це. Використовуй лише легальні шахові ходи.',
        },
        callbacks: {
          onmessage: (message: LiveServerMessage) => {
          if (clientWs.readyState !== clientWs.OPEN) return;


          if (message.usageMetadata) {
            pendingTurnUsage = {
              promptTokenCount: message.usageMetadata.promptTokenCount ?? 0,
              responseTokenCount: message.usageMetadata.responseTokenCount ?? 0,
            };
          }

          const content = message.serverContent;

          if (content?.turnComplete && pendingTurnUsage) {
            sessionUsage.promptTokenCount += pendingTurnUsage.promptTokenCount;
            sessionUsage.responseTokenCount += pendingTurnUsage.responseTokenCount;
            pendingTurnUsage = null;
          }
            if (content?.inputTranscription?.text) {
              clientWs.send(JSON.stringify({ inputTranscript: content.inputTranscription.text }));
            }
            if (content?.outputTranscription?.text) {
              clientWs.send(JSON.stringify({ outputTranscript: content.outputTranscription.text }));
            }
            const parts = content?.modelTurn?.parts || [];
            for (const part of parts) {
              if (part.inlineData?.data) {
                clientWs.send(JSON.stringify({ audio: part.inlineData.data }));
              }
            }
            if (content?.interrupted) {
              clientWs.send(JSON.stringify({ interrupted: true }));
            }
          },
          onerror: (error) => {
            clientWs.send(
              JSON.stringify({
                type: 'error',
                message: `Збій голосового каналу Gemini Live (${crypto.randomUUID().slice(0, 8)}): ${error.message.slice(0, 200)}`,
              }),
            );
          },
        },
      });
      
      

      sessionStartedAt = Date.now();

      sessionTimer = setTimeout(() => {
        if (clientWs.readyState === clientWs.OPEN) {
          clientWs.send(
            JSON.stringify({
              type: 'error',
              code: 'session_timeout',
              message: 'Досягнуто максимальну тривалість голосової сесії (3 хвилини).',
            }),
          );
        }

        try {
          liveSession?.close();
        } catch {
          // Ignore close errors
        }

        if (clientWs.readyState === clientWs.OPEN) {
          clientWs.close(1000, 'Live session time limit reached');
        }
      }, MAX_LIVE_SESSION_MS);

      clientWs.send(JSON.stringify({ type: 'ready', model: GEMINI_VOICE_MODEL }));
    } catch (err) {
      activeLiveUsers.delete(userId);

      clientWs.send(
        JSON.stringify({
          type: 'error',
          message: `Не вдалося запустити Gemini Live: ${err instanceof Error ? err.message : 'error'}`,
        }),
      );

      clientWs.close();
      return;
    }

    clientWs.on('message', (raw) => {
      if (!liveSession) return;
      try {
        const msg = JSON.parse(raw.toString()) as {
          type?: string;
          audio?: string;
          fen?: string;
          level?: string;
          last_mistake?: string | null;
          bestmove_san?: string | null;
          evaluation?: number | null;
          mate?: number | null;
        };
        if (msg.type === 'audio' && msg.audio) {
          liveSession.sendRealtimeInput({
            audio: { data: msg.audio, mimeType: 'audio/pcm;rate=16000' },
          });
        } else if (msg.type === 'context' && msg.fen) {
          const safeFen = String(msg.fen).replace(/[<>]/g, '').slice(0, 120);
          const safeLevel = String(msg.level ?? 'intermediate').replace(/[<>]/g, '').slice(0, 24);
          const safeMistake = msg.last_mistake
            ? String(msg.last_mistake).replace(/[<>]/g, '').slice(0, 300)
            : '';
          const safeBestMove = msg.bestmove_san
            ? String(msg.bestmove_san).replace(/[<>]/g, '').slice(0, 20)
            : 'невідомий';

          const safeEval =
            typeof msg.evaluation === 'number' && Number.isFinite(msg.evaluation)
              ? msg.evaluation
              : null;

          const safeMate =
            typeof msg.mate === 'number' && Number.isFinite(msg.mate)
              ? msg.mate
              : null;

          const ctxText = `
          Поточна позиція FEN: ${safeFen}.
          Рівень гравця: ${safeLevel}.
          Найкращий хід Stockfish: ${safeBestMove}.
          Оцінка позиції: ${safeEval ?? 'невідома'}.
          Оцінка мату: ${safeMate !== null ? `мат за ${safeMate} ходів` : 'немає даних про мат'}.
          ${safeMistake ? `Зауваження Stockfish: ${safeMistake}` : ''}
          Використовуй лише легальні шахові ходи.
          Не вигадуй ходи.
          Якщо даних недостатньо, скажи про це.
          `;
          liveSession.sendRealtimeInput({ text: ctxText });
        }
      } catch {
        // Ignore malformed frame
      }
    });

    clientWs.on('close', async () => {
      if (sessionTimer) {
        clearTimeout(sessionTimer);
        sessionTimer = null;
      }

      try {
        liveSession?.close();
      } catch {
        // Ignore close errors
      }

      const durationMs = sessionStartedAt
        ? Date.now() - sessionStartedAt
        : 0;

      try {
        await callPythonJson(
          'POST',
          '/internal/ws/live/usage',
          headers,
          {
            usageMetadata: sessionUsage,
            duration_ms: durationMs,
          },
        );
      } catch (error) {
        console.error('[live] Failed to report session usage:', error);
      } finally {
        activeLiveUsers.delete(userId);
      }
    });
    } catch (error) {
      console.error('[live] Unexpected session error:', error);

      if (clientWs.readyState === clientWs.OPEN) {
        clientWs.close(1011, 'Live session error');
      }

      activeLiveUsers.delete(userId);
    }
  });

  server.on('upgrade', (request, socket, head) => {
    const pathname = (request.url || '').split('?')[0];
    if (pathname.startsWith('/ws/games/')) {
      gameWss.handleUpgrade(request, socket, head, (ws) => {
        gameWss.emit('connection', ws, request);
      });
    } else if (pathname === '/ws/live-coach') {
      liveWss.handleUpgrade(request, socket, head, (ws) => {
        liveWss.emit('connection', ws, request);
      });
    } else {
      socket.destroy();
    }
  });

  server.listen(PORT, '0.0.0.0', () => {
    console.log(`ChessMind Hybrid listening on http://0.0.0.0:${PORT} (Python logic on :${PYTHON_PORT})`);
  });

  const cleanup = () => {
    shuttingDown = true;
    try {
      pythonProc?.kill('SIGTERM');
    } catch {
      // Ignore
    }
    process.exit(0);
  };
  process.on('SIGINT', cleanup);
  process.on('SIGTERM', cleanup);
}

startServer().catch((err) => {
  console.error('Failed to start ChessMind Hybrid:', err);
  process.exit(1);
});
