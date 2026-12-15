# ♟️ ChessMind 3D

**ChessMind 3D** — інтерактивні 3D-шахи у браузері з адаптивним AI-суперником на базі **Stockfish 19**, персональним AI-тренером (текстом і голосом наживо), автоматичним розбором партій та системою прогресу.

[Паспорт проєкту (PROJECT_PASSPORT.md)](PROJECT_PASSPORT.md)
---

## Основні можливості

### 🎮 3D-дошка та комфорт гри
- **Реалістична 3D-сцена** на Three.js з деревʼяною фактурою дошки, підсвіткою легальних ходів, взяття, шаху та останнього ходу.
- **Швидкі ракурси камери:** вид за Білих, за Чорних, зверху або ізометрія — плюс вільне обертання мишею.
- **Zen-режим:** приховує бічні панелі, щоб нічого не відволікало від партії.

### 🧠 Адаптивний суперник і режими гри
- **4 рівні складності:** `Початківець`, `Середній` (адаптивний ELO 1100–1850), `Високий`, `Експерт` або власний рейтинг.
- **5 стилів гри AI:** збалансований, агресивний, захисний, тактичний, позиційний (або випадковий).
- **Ігрові режими:**
  - **Класика** — гра без таймера;
  - **Бліц (`5+3`)** та **Рапід (`10+5`)** — партії з контролем часу;
  - **Задача** — тактичні позиції (мат по 8-й горизонталі, вилки, атака на `f7`);
  - **Виживання** — 3 життя, кожна помилка або зівок забирає одне життя;
  - **Виклик** — складні ендшпілі та мітельшпілі;
  - **Власні правила** — налаштування часу, ELO або стартової позиції у форматі FEN.

### Персональний AI-тренер (текст і голос)
- **Розумні підказки:** Stockfish 19 підсвічує найкращий хід на дошці та формує базове шаблонне зведення (baseline без LLM), а розгорнуте пояснення ідеї надає AI-тренер у чаті.
- **Чат з тренером:** ставте запитання щодо поточної позиції українською — тренер підлаштовує пояснення під ваш рівень.
- **Живий голосовий тренер:** спілкуйтеся голосом через мікрофон у реальному часі — тренер бачить вашу дошку та останню помилку.

### Історія, аналіз і прогрес
- **Автоматичний постаналіз:** після кожної партії рушій рахує точність (`%`), знаходить неточності/помилки/зівки та показує кращі альтернативи.
- **Перегляд партій крок за кроком:** перемикайтеся між півходами та аналізуйте ключові моменти на 3D-дошці.
- **PDF-звіти:** завантажуйте звіт щодо партії з графіком оцінки позиції або загальний звіт своєї статистики.
- **Гейміфікація:** адаптивний ELO, досвід (XP), рівні, серії перемог, досягнення та щоденні виклики.

---

## 🚀 Швидкий старт

### Що потрібно
- **Node.js** `20+` (рекомендовано `22+`)
- **Python** `3.11+` *(додаткові `pip`-пакети не потрібні — бекенд працює на стандартній бібліотеці)*

### Встановлення та запуск

1. **Клонуйте репозиторій:**

   ```bash
   git clone https://github.com/mmatko2027-afk/chessmind-ai.git
   ```

2. **Перейдіть у папку проєкту:**

   ```bash
   cd chessmind-ai
   ```

3. **Встановіть залежності Node.js:**

   ```bash
   npm install
   ```

4. **Налаштуйте змінні середовища:**

   Створіть файл `.env` на основі `.env.example` та заповніть необхідні параметри.

   Обов'язково задайте:
   - `JWT_SECRET` — постійний секретний ключ для підпису JWT-токенів (мінімум 32 символи). Не змінюйте його між перезапусками сервера, інакше користувачам доведеться авторизуватися повторно.
   - `ADMIN_LOGIN_SECRET` — секрет для входу адміністратора (мінімум 32 символи).
   - `ADMIN_EMAIL` — валідна адреса головного адміністратора. Без неї Python-бекенд завершується з кодом 78.
   - `GEMINI_API_KEY` — ключ Gemini API, якщо потрібні зовнішні AI-відповіді.

5. **Запустіть проєкт у режимі розробки:**

   ```bash
   npm run dev
   ```

6. **Відкрийте ChessMind 3D у браузері:**

   http://localhost:3000

### Зупинка сервера

Щоб зупинити сервер, натисніть `Ctrl + C` у терміналі.

---

## Налаштування AI

### Windows

Скопіюйте `.env.example` у `.env` і додайте `GEMINI_API_KEY`. Для ручного запуску Python-бекенду через Node:

```powershell
$env:PYTHON_BIN = "python"
npm run dev
```

`server.ts` автоматично запускає `python` на Windows і `python3` на інших системах; `PYTHON_BIN` можна задати для нестандартного шляху до Python. Бекенд потребує Python 3.11+ і не має зовнішніх pip-залежностей.

### Моделі Gemini

| Змінна | Модель | Призначення |
|---|---|---|
| `GEMINI_PRIMARY_MODEL` | `gemini-3.1-flash-lite` | Configured text model. Model availability and response-schema support must be verified with the provider. |
| `GEMINI_FALLBACK_MODEL` | `gemini-4-neon` | Текстова резервна модель у ланцюжку резервування. |
| `GEMINI_SECONDARY_MODEL` | `gemini-4-hydrogen` | Додаткова текстова модель у ланцюжку резервування. |
| `GEMINI_LIVE_MODEL` | `gemini-4-live` | Окрема модель для голосового Live API; не використовується для текстових відповідей із JSON schema. |

Ідентифікатори й можливості звіряйте з [каталогом моделей Gemini](https://ai.google.dev/gemini-api/docs/models) та [цінами Gemini API](https://ai.google.dev/gemini-api/docs/pricing). Застосунок не виконує обов'язкову перевірку доступності моделі через зовнішній каталог. Таблиця в `backend/config.py` є локальною конфігурацією цін для обліку, а не підтвердженням актуальних тарифів провайдера; її можна перевизначити через `AI_MODEL_PRICING_JSON`.

### Як працює AI-тренер

- До тренера передаються FEN, сторона ходу, історія партії, легальні ходи в SAN/UCI із `chess_core.py`, а також оцінка й найкращий хід Stockfish 19.
- Кнопка **«Підказка»** використовує тільки локальний Stockfish 19 і не викликає Gemini; текстові запитання тренеру залишаються окремою AI-функцією.
- Версія промпту повертається в `prompt_version` (`coach-v1.3`).Запит гравця передається окремо в `<player_question>`; кутові дужки в тексті запиту екрануються, а інструкції моделі наказують трактувати його лише як шахове запитання.
- Рекомендований хід передається в окремому полі `suggested_move` і перевіряється проти легальних SAN; текст пояснення може вільно згадувати поля дошки. Суфікси шаху/мату нормалізуються, а відповідь віддає точний SAN. Нелегальний або відсутній хід замінюється рекомендацією Stockfish і позначається `suggestion_valid: false`; `matches_stockfish` показує збіг із ходом рушія.
- Денний і місячний ліміти запитів та бюджети блокують зовнішні звернення. Коли дозволено `allow_local_fallback`, тренер може відповісти локальним mock без витрат на Gemini; вимкнений fallback повертає помилку ліміту/провайдера.

### Runtime provenance, billing, and security

- Position evaluation tries local Stockfish first, then the Lichess cloud evaluation endpoint, then a local material heuristic. Coach responses and the UI identify the source as `stockfish`, `cloud`, `heuristic`, or `unknown`. The dedicated **Hint** action requires local Stockfish and returns an availability error when it is unavailable.
- A legal SAN/UCI recommendation is validated against the current legal move list. Concrete “best move” and “mate in N” claims are compared with available engine analysis where possible; other natural-language strategic explanations are not automatically verified.
- Text, STT, TTS, and Live Voice usage is settled against the quota reservation in SQLite. Live Voice uses provider-reported text and audio token counts separately and applies the matching modality rates. If completed-turn modality metadata is missing, Live Voice stops; token counts remain zero/unavailable, while the full reserved cost ceiling is settled conservatively. Audio bytes are not converted into invented token counts. STT/TTS retain explicitly marked approximate fallbacks when provider counts are unavailable; estimates are not provider-confirmed token counts. An overage is recorded in full and affects later quota checks.
- Configured token prices are application estimates. Unknown models without configured prices are not sent to providers. `AI_MODEL_PRICING_JSON` accepts explicit per-million-token input/output rates and optional modality rates (input_audio, input_text, output_audio, output_text). Gemini STT, TTS, and Live Voice use modality-specific accounting; published January 2027 schedule changes apply to listed models, but account pricing may differ and should be verified with the provider. Model availability is not checked automatically.
- The Node API applies per-process IP-based fixed-window limits to authentication, coach/AI, and administrative/expensive HTTP routes. Live Voice WebSockets separately limit audio to 900 messages/minute per session and 1,800/minute per IP, and context/control traffic to 60/minute per session and 240/minute per IP. Frames are bounded to 512 KiB; audio payloads are separately validated. These limits allow the client’s roughly 235 chunks/minute during a three-minute session while bounding abusive traffic. Counters reset on process restart. The Node server does not trust forwarded IP headers by default. For a deployment behind exactly one trusted reverse proxy, set `TRUST_PROXY=1`; use a specific hop count or trusted proxy CIDRs for other topologies. Never enable this when clients can bypass the proxy.
- Telemetry masks email addresses, bearer tokens, and recognized API-key patterns. In-memory telemetry is pruned after `TELEMETRY_RETENTION_DAYS` (default 30); audit records use `AUDIT_RETENTION_DAYS` (default 365). Expired reservations use `AI_RESERVATION_TTL_SECONDS` (default 300) and are periodically cleaned up.
- AI evaluation keeps provider-unavailable cases separate. Local legality and Stockfish move-quality comparisons (expected-move centipawn loss against the best line, with a 100 cp threshold) run independently where local Stockfish is available; unavailable engines are labeled unavailable. These checks do not count as AI-quality passes. Manual annotations remain separate from automated results. Invalid or unverified coach move recommendations fail closed without an actionable replacement move.
- The checked-in `evals/last_run.json` records the model used by that historical run (`gemini-3.8-flash`); it is not the current configured primary model (`gemini-3.1-flash-lite`). Its unavailable status does not establish current model availability or quality.
- The checked-in Gemini report records 18 unavailable cases and no passed or failed AI-quality cases because provider connectivity was blocked for that run. This is neither a quality pass nor a quality failure.

### Перевірка вручну

1. Відкрийте застосунок і переконайтеся, що першою доступна вкладка входу **«Гравець»**; створіть обліковий запис або увійдіть.
2. Створіть партію, зробіть кілька легальних ходів і перевірте синхронізацію дошки та історії.
3. Спробуйте передати нелегальний хід: сервер має відхилити його, не змінюючи партію.
4. Запросіть підказку й перевірте, що Stockfish підсвітив найкращий хід; ця кнопка працює без Gemini.
5. Поставте запитання в чаті, перегляньте аналіз завершеної партії та експортуйте PDF.
6. Увійдіть адміністратором із налаштованим `ADMIN_LOGIN_SECRET`; перевірте Usage, Routing, Telemetry, Users та Audit, включно з оновленням лімітів/роутингу.
7. Перед живою оцінкою переконайтеся, що доступні Gemini API key та квоти, і запустіть:

   ```powershell
   python -m evals.run_eval
   ```

   Оцінювання AI-тренера виконується за окремою рубрикою, яка перевіряє коректність шахових рекомендацій, використання переданого контексту, якість пояснень, дотримання структури відповіді та обробку помилок.

Результати eval-прогонів зберігаються у `evals/last_run.json` та `evals/report.md`. Кількість успішних тестів сама по собі не є доказом загальної якості мовної моделі.

### Відомі обмеження

- Python API використовує багатопотоковий `ThreadingHTTPServer`, тому може обробляти декілька HTTP-запитів одночасно в межах одного процесу. Водночас масштабування обмежене одним процесом Python, відсутністю зовнішніх worker-процесів і особливостями конкурентного доступу до SQLite; навантаження й кількість одночасних запитів обмежені.
- Position evaluation can fall back to cloud or heuristic analysis when the local Stockfish binary is unavailable; those sources are not Stockfish-confirmed. The dedicated Hint action requires local Stockfish.
- Зовнішні відповіді Gemini залежать від доступності API, налаштованого ключа та квот. Локальний mock не замінює повноцінний аналіз рушія.
- `chess.js` відповідає за шахову логіку інтерфейсу, а `chess_core.py` окремо перевіряє ходи на сервері; клієнтська перевірка не є межею довіри.

## Розгортання

### Production-запуск

Для запуску застосунку в production-режимі виконайте:

```bash
npm ci
npm run build
```

Перед запуском налаштуйте обов'язкові змінні середовища:
- `JWT_SECRET` — постійний секретний ключ довжиною щонайменше 32 символи.
- `ADMIN_LOGIN_SECRET` — секрет доступу адміністратора довжиною щонайменше 32 символи.
- `ADMIN_EMAIL` — валідна адреса головного адміністратора.

Значення `JWT_SECRET` має залишатися незмінним між перезапусками сервера, інакше раніше видані JWT-токени стануть недійсними.

Запустіть сервер:

```bash
NODE_ENV=production npm start
```

Після запуску застосунок буде доступний за адресою:

`http://localhost:3000`

### Docker

У корені репозиторію вже міститься готовий `Dockerfile`. Для створення Docker-образу виконайте:

```dockerfile
FROM node:22-bookworm-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY package*.json ./
RUN npm ci

COPY . .

RUN npm run build

RUN mkdir -p /app/data && chown node:node /app/data

ENV NODE_ENV=production
ENV CHESSMIND_DB_PATH=/app/data/chessmind.db

EXPOSE 3000
VOLUME ["/app/data"]

USER node

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 CMD ["node", "-e", "fetch('http://127.0.0.1:3000/health').then(r => process.exit(r.ok ? 0 : 1)).catch(() => process.exit(1))"]

CMD ["npm", "start"]
```

Збірка Docker-образу:

```bash
docker build -t chessmind:latest .
```

Запуск контейнера:

```bash
docker run -d \
  --name chessmind \
  -p 3000:3000 \
  -e JWT_SECRET="your-jwt-secret-at-least-32-characters" \
  -e ADMIN_LOGIN_SECRET="your-admin-secret-at-least-32-characters" \
  -e ADMIN_EMAIL="admin@example.com" \
  -e GEMINI_API_KEY="your-gemini-api-key" \
  chessmind:latest
```

Перевірка роботи:

```bash
docker ps
docker logs chessmind
```

Відкрийте `http://localhost:3000` у браузері.

Секрети та API-ключі потрібно передавати через змінні середовища, а не записувати безпосередньо в Dockerfile.
