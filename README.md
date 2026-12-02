# ChessMind 3D — Гібридна версія (TypeScript UI + Python Backend + SQLite)

Чиста, готова до скачування та запуску гібридна версія **ChessMind 3D**, у якій:
- **TypeScript + React + Three.js + Tailwind (`src/`)** повністю збережені для 3D-шахівниці, анімацій, дизайну, панелей тренера, історії та адмін-консолі.
- **Python 3.11+ (`backend/`)** є основною мовою всієї серверної логіки без зайвих дублікатів і без зовнішніх pip-залежностей (чистий stdlib + SQLite + локальний Stockfish 19 WASM).
- **Тонкий шлюз (`server.ts`)** на порту `3000` підіймає Python-бекенд, обслуговує Vite/SPA, проксує `/api/*` + SSE і тримає WebSocket-мости для ходів та Gemini Live.

## Структура проєкту

```
├── src/                        # TypeScript React 3D Frontend (дизайн, 3D-дошка, панелі)
├── backend/                    # Основна серверна логіка на Python
│   ├── config.py               # Конфігурація моделей, тарифів, портів і секретів
│   ├── database.py             # SQLite сховище (data/chessmind.db, 8 таблиць)
│   ├── auth.py                 # scrypt, HS256 JWT, Refresh-ротація, CSRF, RBAC, Google OAuth
│   ├── chess_core.py           # Повні правила шахів FIDE на Python (FEN, SAN, UCI, нічиї)
│   ├── stockfish_engine.py     # UCI-процес Stockfish 19 WASM, MultiPV, стилі, антиповторення, softmax
│   ├── ai_gateway.py           # AI Gateway, Circuit Breaker, квоти, Gemini/OpenAI/Anthropic/Mock
│   ├── analysis_service.py     # Асинхронний постаналіз партій + PlayerStatsService
│   ├── pdf_service.py          # Генерація PDF-звітів з векторним графіком оцінки
│   ├── game_service.py         # Ігрові режими (classic, blitz, rapid, puzzle, survival, challenge, custom)
│   ├── telemetry.py            # Кільцевий буфер логів + SSE підписка
│   └── server.py               # Багатопотоковий Python HTTP/SSE сервер (127.0.0.1:8001)
├── server.ts                   # Тонкий Vite + WebSocket edge-сервер (порт 3000)
├── ChessMind_Architecture_Documentation.json # Повний технічний аудит і Q&A до захисту
├── .env.example                # Шаблон змінних середовища
└── package.json
```

## Як скачати і запустити локально

### Вимоги
- **Node.js** `>= 20` (рекомендовано `22+`)
- **Python** `>= 3.11` (додаткових `pip`-пакетів не потрібно!)

### Кроки запуску

1. Встановити Node-залежності (Vite, React, Three.js, Stockfish 19 WASM, `@google/genai`, `ws`):
   ```bash
   npm install
   ```
2. Скопіювати `.env.example` у `.env` і за потреби вказати `GEMINI_API_KEY`:
   ```bash
   cp .env.example .env
   ```
3. Запустити у режимі розробки (однією командою стартують і Node UI/WS, і Python-сервер):
   ```bash
   npm run dev
   ```
4. Відкрити у браузері: `http://localhost:3000`

### Production-збірка
```bash
npm run build
NODE_ENV=production npm start
```
