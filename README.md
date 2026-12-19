# SWANITH // ORBIT

An immersive 3D portfolio for **Swanith Pidugu — Applied AI Engineer**, with a
resume-grounded chat guide and a Telegram-operated control panel.

Every word of copy is sourced from `swanith_pidugu (1).pdf`; nothing is invented.
A procedurally-built robot called **Zefi** acts as the guide: it follows you through
seven scenes, explains each one, and **speaks the pitch out loud** using the
browser's text-to-speech engine.

Three pieces, three hosts:

```
 Vercel (static)            Render (FastAPI)              Supabase (Postgres)
 frontend/                  backend/                      sessions, turns,
 index.html + site-config   chat · downloads · bot        replies, sources
        └──── /api/* ────────────▶│────── SQL ───────────▶│
                                  │
                                  └── webhook ──▶ Telegram (the admin console)
```

---

## Run it locally

```bash
cd ~/portfolio/backend
python3.12 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m uvicorn app.main:app --reload --port 8000
```

Open **<http://localhost:8000>**. In development the API also serves the page, so
`/visit/<slug>` behaves exactly like the deployed site — no Vercel, no tunnel.

Prefer the real split? Serve the `frontend/` folder on any static host and set
`API_BASE` in `frontend/site-config.js` to `http://localhost:8000`.

**It runs with nothing configured.** With an empty `.env` you get the page, a chat
bot that answers from the resume knowledge base with deterministic replies, and a
browser-local transcript. Postgres, OpenRouter and Telegram switch on the moment
their keys exist.

`GET /api/health` reports exactly which integrations are live.

---

## Deploy

### 1. Supabase — the database

Create a project, then either:

- **nothing** — the backend creates every table on first boot (`create_all`), or
- paste `backend/db/schema.sql` into the SQL editor if you prefer to see it.

Copy **Project settings → Database → Connection string (URI)** into `DATABASE_URL`.
`postgresql://` and `postgres://` are normalised automatically.

**Pick the region deliberately.** Supabase cannot change a project's region after
creation, and round trips dominate every request: this backend runs ~6–10 SQL
statements per API call, so a database 150 ms away makes every chat turn 2 s
slower before the model is even called. Put Supabase in `ap-southeast-1`
(Singapore) and Render in `singapore`, which is also the closest Render region to
India. A 145 ms round trip becomes roughly 5 ms.

**Use the Session pooler string, not the direct one.** Supabase's direct host
(`db.<ref>.supabase.co`) is often IPv6-only and Render cannot reliably reach it.
The connection string labelled **Session pooler** (port 5432,
`aws-0-<region>.pooler.supabase.com`) is IPv4 and works from Render. The
transaction pooler (6543) also works but disables prepared statements.

Every table has RLS enabled with **no policies**, so only the service-role
connection your server holds can touch it. Nothing is reachable from a browser.

### 2. Render — the backend

`render.yaml` (at the repo root) is a blueprint: point Render at the repo and it
creates the service. Or by hand:

| Setting | Value |
|---|---|
| Root directory | `backend` |
| Build command | `pip install -r requirements.txt` |
| Start command | `uvicorn app.main:app --host 0.0.0.0 --port $PORT` |
| Health check | `/api/health` |

Then set the environment variables from `backend/.env.example`. Minimum for the
full system: `DATABASE_URL`, `PUBLIC_URL`, `API_BASE_URL`, `ADMIN_API_KEY`,
`TELEGRAM_BOT_TOKEN`, `TELEGRAM_OWNER_ID`, `TELEGRAM_WEBHOOK_SECRET`,
`OPENROUTER_API_KEY`. Leave `VISIT_SECRET` generated rather than blank in
production — it salts the IP hashes used by the rate limiters and must survive
restarts.

### 3. Vercel — the frontend

Import the repo and set the project's **Root Directory** to `frontend`. It is
static: `index.html`, `site-config.js`, `resume.pdf`, `vercel.json`.

- `frontend/vercel.json` rewrites `/api/*` to the Render service and `/visit/*` to
  `index.html`, so campaign links are real URLs that never 404.
- Leave `API_BASE` empty in `frontend/site-config.js` so the rewrite proxies
  (same-origin, and Vercel's geo headers reach the backend). Setting it to the
  Render URL bypasses the proxy and loses the city/country on resume-download
  notifications.
- Set `ALLOWED_ORIGINS` on Render to your Vercel domain.

### 4. Telegram — the console

1. `@BotFather` → `/newbot` → copy the token into `TELEGRAM_BOT_TOKEN`.
2. `@userinfobot` → your numeric id into `TELEGRAM_OWNER_ID`.
3. Generate a secret (`openssl rand -hex 32`) into `TELEGRAM_WEBHOOK_SECRET`.

With `TELEGRAM_MODE=webhook` the backend registers
`API_BASE_URL + /api/telegram/webhook` with Telegram at boot, and every delivery
must carry the matching `X-Telegram-Bot-Api-Secret-Token`. `TELEGRAM_MODE=poll`
pulls updates itself instead and needs no public URL — useful on a laptop.

Message the bot `/start`. That chat is now the dashboard.

---

## Environment

| Variable | Meaning |
|---|---|
| `ENV` | `production` turns off the dev static mount and enables prod warnings |
| `PUBLIC_URL` | The site's public URL. Campaign links are `PUBLIC_URL/visit/<slug>` |
| `API_BASE_URL` | This service's public URL; used for the webhook and deep links |
| `ALLOWED_ORIGINS` | Comma-separated browser origins, or `*` |
| `DATABASE_URL` | Supabase/Postgres URI. Blank → SQLite at `backend/orbit.db` |
| `VISIT_SECRET` | HMAC key that salts IP hashes for the rate limiters. Generated if blank |
| `ADMIN_API_KEY` | `X-Admin-Key` for `/api/sources/*` |
| `TELEGRAM_BOT_TOKEN` | BotFather token |
| `TELEGRAM_OWNER_ID` | Your numeric id. Everyone else is ignored |
| `TELEGRAM_MODE` | `webhook` (production) or `poll` (laptop) |
| `TELEGRAM_WEBHOOK_URL` | Optional override; defaults to `API_BASE_URL` + path |
| `TELEGRAM_WEBHOOK_SECRET` | Verifies every webhook delivery |
| `OPENROUTER_API_KEY` | The answering brain. Blank → deterministic KB answers |
| `OPENROUTER_MODEL` | Primary model. Default `nvidia/nemotron-3-ultra-550b-a55b:free` |
| `OPENROUTER_MODELS` | Comma-separated fallback chain, tried in order. Free models rate-limit per provider, so one is not enough |
| `OPENROUTER_TIMEOUT_MS` | Per-model ceiling, default 12000 |
| `OPENROUTER_BUDGET_MS` | Whole-chain ceiling before the KB answers, default 30000 |
| `OPENROUTER_EVAL_TIMEOUT_MS` | Per-model ceiling for onboarding reply evaluation, default 5000 |
| `OPENROUTER_EVAL_BUDGET_MS` | Whole-chain ceiling for onboarding evaluation, default 9000 |
| `CHAT_MAX_EXCHANGES` | Messages the AI answers before it steps aside (default 10) |
| `CHAT_SESSION_REUSE_HOURS` | How long a reopened panel resumes the same session |
| `CHAT_RATE_PER_MIN` | Per-visitor message rate limit |
| `OWNER_TZ` | Timezone for Telegram timestamps |

---

## What's in the page

| Section | Content |
|---|---|
| Hero | Name, positioning line, "Hear the pitch" (starts voice), résumé download |
| 01 Profile | Resume summary + perception / reasoning / delivery framing + key numbers |
| 02 Experience | CricClubs, Bigdoor IT Solutions, Infosys Springboard 6.0, education |
| 03 Projects | Live AI Commentary Engine (production), IgniteMate, PortfolioGen, AgroNexus |
| 04 Stack | Languages, backend, databases, cloud/DevOps, core CS, AI & ML |
| 05 Proof | 4 achievements + 4 certifications, each with its real verification link |
| 06 Contact | Email, phone, LinkedIn, GitHub, LeetCode |

Links were extracted from the PDF's annotation layer, so project/social/certificate
URLs are the real ones.

## The robot (Zefi)

- Built entirely from Three.js primitives at runtime — no model files, so no assets
  to load or break:
  - bevelled extruded shell for the head, glossy dark visor
  - emissive eyes that blink, track your cursor and squint when it makes a point
  - a five-bar equaliser "mouth" on the visor that lip-syncs while speaking
  - floating hands, hover ring, particle thruster, antenna bloom
- Framed in NDC space, so Zefi keeps its position relative to the screen at any
  window shape.
- Poses per section: large and waving in the hero, floating above the content
  cards while it points at the work, and stepping forward to close on contact
  (where the contact card narrows to leave Zefi a gutter).
- Local lights are re-scaled with Zefi so exposure stays constant when it shrinks.

## Voice

- Web Speech API (`speechSynthesis`). Prefers a natural en-GB/en-US system voice.
- Enable with the speaker button in Zefi's card, "Hear the pitch", or the `v` key.
- Choice is saved in `localStorage` and resumed on the next visit.
- While Zefi talks, the visor equaliser animates and the panel shows a live waveform.
- No network requests, no API keys, no audio files.

---

## Interaction map

| Action | Result |
|---|---|
| Scroll | Camera dollies through the neural corridor; Zefi re-poses and re-narrates |
| `Hear the pitch` | Enables voice and jumps to the narration |
| Speaker button / `v` | Toggle voice |
| `j` / `k` | Jump to next / previous section |
| Rail (right edge) | Click any scene |
| Zefi chips | "The builds" / "The stack" / "Hire me" shortcuts |
| `Ask Zefi` | Opens the console: name → organisation → questions |

Zefi's card auto-minimises into a slim pill while you scroll or after it finishes
a line, and expands on hover — so it never sits on top of the work you're reading.

---

## Technical notes

- Three.js `0.169.0` via jsDelivr + import map.
- Post-processing: `RenderPass → UnrealBloomPass → OutputPass → custom grade pass`
  (vignette, chromatic aberration, film grain).
- Environment: 2,600-point starfield, linked neural lattice, instanced data shards,
  shader floor grid, additive nebula sprites, and a fresnel-shielded hero core that
  dissolves as you leave the hero.
- Performance: pixel ratio capped, bloom skipped + lighter particle counts on
  mobile, rendering pauses when the tab is hidden.
- `prefers-reduced-motion` disables the grain, scanlines, camera easing and
  typewriter, and reduces particle counts.
- Accessibility: 100 Lighthouse (a11y, best-practices, SEO), real landmark
  structure, `aria-live` on Zefi's narration, keyboard navigation, visible focus,
  `prefers-reduced-motion` and `prefers-contrast` variants.
- Single self-contained `index.html`. No build step, no dependencies to install.

Adjust the narration script in `LINES` and the per-scene camera/robot keyframes in
`CAM_KEYS` / `BOT_KEYS` near the bottom of the file.

---

## Design system

The whole page runs on **one accent hue**. Everything at the token level is
grouped at the top of the `<style>` block, so retheming is a handful of lines.

| Token group | Rule |
|---|---|
| Warm greys | None. Every neutral is the same cool grey family, so nothing clashes with the cyan. |
| `--accent` + `--accent-04…40` | One hue (`#5ef2ff`) at fixed alpha steps. `--accent-dim` is a *tonal step of the same hue*, never a second colour — that is what stops the palette reading as a template. |
| Emphasis | Italic of the same typeface, tinted with the accent. No gradient text, no second typeface. |
| Radius | Actions are pills · cards `18px` · panels `14px` · chips `8px` · micro `4px`. There are no ad-hoc radii. |
| Elevation | Glass is reserved for the two things that actually float over the 3D scene (the nav and Zefi's panel). Content cards are solid with a hairline border — blurring every card is decoration, not hierarchy. |
| Interaction | Hover changes colour and border only; nothing jumps on hover. Press lands on press-in with a 120 ms scale, not on release. |
| Touch targets | Buttons, social chips and the rail all clear 44 px. Where a control must stay visually small (Zefi's chips), an invisible `::after` expands the hit area. |
| Numerals | Dates, CGPA and percentages are `tabular-nums` so columns line up. |

The 3D scene follows the same rule: the hero core is a deep teal rather than a
competing violet, and Zefi's rings and antenna bloom are the accent colour. The
only other hue left in the scene is Zefi's coral blush, which is character design,
not chrome.

---

## Campaign links & resume alerts

Every shareable link is a source:

```
https://your-domain/visit/microsoft
https://your-domain/visit/linkedin
https://your-domain/visit/kolkata-meetup
```

You never have to create one in advance — opening a new slug registers it. Or
create one from Telegram with `/addsource microsoft Microsoft Careers` and get the
URL back immediately. **No redeploy is involved: a source is a database row.**

### One notification: resume downloads

There is no visit or event analytics. The only visitor signal that reaches
Telegram is a resume download:

1. The browser's click handler on the résumé link posts `source`, `visitorId` and
   (if a chat is open) `sessionId` to `POST /api/resume/download` with `keepalive`.
2. The backend sends one Telegram message immediately with the source label and
   `/visit/<slug>`, the known name and organisation from the chat session (if
   any), the visitor id, and city/country from CDN edge headers when present.
3. Nothing is written to the database, and muted sources send nothing.

---

## The chat console (Zefi)

The widget bottom-right runs a small state machine:

```
name  →  organisation  →  free chat (AI answers up to CHAT_MAX_EXCHANGES)
                            │
                            └── past the cap: still open, still forwarded,
                                AI stays silent, you answer from Telegram
```

1. **Name and organisation are required first.** No question is answered before
   both are collected, so every conversation arrives with a human attached.
2. Each question is answered from the resume knowledge base via OpenRouter.
3. **Every visitor message is forwarded to Telegram in real time**, with or
   without an AI answer. There is no redirect and no handoff link that takes the
   visitor away from the page.
4. Past the cap the visitor is told once that it has gone to Swanith, the composer
   **stays open and keeps working**, and every further message keeps arriving in
   Telegram. The AI simply stops answering.
5. **Exactly one reply is ever shown per turn — whichever lands first.** If you
   answer from Telegram first the AI answer is discarded; if the AI already
   answered, your reply is refused with a clear notice.
6. Reopening the panel resumes the same conversation for
   `CHAT_SESSION_REUSE_HOURS`, so the budget cannot be reset by closing and
   reopening the widget.
7. **The visible transcript lives in browser `localStorage`** (`orbit:chat`):
   greeting, re-asks, system notices, and the conversation itself. The browser
   sends recent transcript history with each message so the model has context.
   The server stores only session state, visitor turns (for forwarding and the
   *Let AI answer* button), and one reply per turn.

The first-wins guarantee is enforced by the database, not by application logic: a
unique constraint on `chat_replies.turn_id` means a second writer physically
cannot insert a reply. Two racers always produce one visible answer.

### When the model is unavailable

If OpenRouter is missing, slow (15 s timeout), rate limited or erroring, the bot
falls back to deterministic answers built from the same resume chunks — retrieval
over ~20 sections with a BM25-style scorer, no network. A visitor always gets a
grounded answer, never a stack trace, and nothing is ever invented: comp, notice
period, relocation and start dates are always deferred to you.

---

## Telegram control panel

Talk to your bot. Only `TELEGRAM_OWNER_ID` is obeyed; every other sender is
ignored silently rather than told the bot exists.

| Command | What it does |
|---|---|
| `/start` | The menu: sources and help |
| `/help` | Every command |
| `/sources` | Every campaign link |
| `/addsource <slug> [Label]` | Create a source and get its URL instantly |
| `/link <slug>` | The URL again, with a copy button |
| `/mute <slug>` · `/unmute <slug>` | Silence resume-download notifications for a source |
| `/ai on` · `/ai off` | Toggle automatic answers globally |
| `/block <id>` · `/unblock <id>` | Stop a visitor chatting |
| `/id` | Your own Telegram id |

**Answering a visitor personally:** reply to their forwarded message. The reply is
routed to that exact turn and appears in their panel attributed to you. Each
forwarded message also carries *I'll answer* / *Let AI answer* buttons.

---

## Admin API

For debugging or anything built later. Guarded by `X-Admin-Key`.

| Endpoint | Purpose |
|---|---|
| `GET /api/sources` | Sources with URLs |
| `POST /api/sources` | Create a source |
| `POST /api/sources/{slug}/mute` | Mute or unmute resume-download notifications |
| `POST /api/resume/download` | Send the resume-download Telegram notification |
| `POST /api/chat/start` · `/send` · `GET /api/chat/poll` | The visitor chat API |
| `GET /api/health` | What is live, what is missing |

---

## Storage

One dialect-agnostic schema (SQLAlchemy 2.0 Core) created by
`metadata.create_all()` at boot, so SQLite and Postgres cannot drift. Tables:

| Table | Purpose |
|---|---|
| `sources` | Campaign slugs, labels, mute state |
| `chat_sessions` | Identity, stage, exchange count, AI on/off |
| `chat_turns` | Visitor messages: forwarding, AI context, *Let AI answer* |
| `chat_replies` | One reply per turn; `UNIQUE(turn_id)` = first wins |
| `telegram_links` | Telegram message → chat turn, for reply routing |
| `app_settings` | `ai_global`, blocked visitor ids |

`backend/db/schema.sql` is the same schema in plain SQL, with RLS enabled and no
policies, for anyone who prefers the Supabase SQL editor. Upgrading from the
older analytics schema: run `backend/db/reset.sql` first, then `schema.sql`.

---

## Privacy

Design constraints, not afterthoughts:

- **Raw IPs are never stored.** Only a salted SHA-256 hash exists in memory for
  rate limiting.
- Country and city come from CDN edge headers (`cf-ipcountry`, `x-vercel-ip-*`)
  when present — never from a geolocation database keyed on the visitor.
- Visitor identity is a random id in `localStorage`. The chat transcript stays in
  the visitor's own browser (`localStorage`); the server keeps only the minimal
  state needed to forward and answer. No fingerprinting, no third-party analytics,
  no tracking cookies.
- Retention is left to you: `schema.sql` ends with the statement to drop chat
  sessions after 180 days.

---

## What runs without what

| Missing | Effect |
|---|---|
| Everything | Page, chat (SQLite), browser-local transcript and resume alerts all work |
| `DATABASE_URL` | SQLite at `backend/orbit.db` instead of Postgres |
| `OPENROUTER_API_KEY` | Deterministic knowledge-base answers instead of the model |
| `TELEGRAM_*` | Chat still answers; no resume-download alerts, no owner replies, no admin console |
| `PUBLIC_URL` | Campaign links point at `http://localhost:3000` |
| `ADMIN_API_KEY` | The admin API is disabled; the bot still works |

Startup logs a warning for each missing piece, and `/api/health` repeats them.

---

## Security notes

- All secrets stay server-side. `frontend/index.html` and `frontend/site-config.js`
  contain no tokens.
- Per-IP rate limits on resume-download notifications and chat starts; per-visitor
  limits on chat messages. Past the exchange cap messages are *not* rate limited
  away — that path must keep working.
- The Telegram webhook verifies `X-Telegram-Bot-Api-Secret-Token` before parsing
  the body, and handles the update in the background so Telegram always gets its 200.
- The bot ignores every chat that is not the configured owner, including callbacks.
- Chat input is length-capped and whitespace-normalised; visitor text is escaped
  before it is inserted into Telegram HTML.
- `frontend/vercel.json` sets `nosniff`, `SAMEORIGIN`, `strict-origin-when-cross-origin` and
  a restrictive `permissions-policy`, and marks `/api/*` as `no-store`.
- CORS is an explicit allowlist (`ALLOWED_ORIGINS`), not a wildcard, in production.

---

## Tests

```bash
cd backend
.venv/bin/python -m pytest -q      # 80 tests, no network, temp SQLite
```

They cover resume-download notifications (source, identity, muted sources, rate
limits), the chat state machine, onboarding extraction, the exchange cap and
post-cap forwarding, first-wins in both directions, session resume, admin auth,
and every Telegram command, callback and reply route against a recorder that
stands in for the Bot API.

---

## Files

```
frontend/                   ← Vercel (Root Directory = frontend)
  index.html                the page: scene, copy, chat console, resume notice
  site-config.js            API base for the browser (the only file you edit)
  vercel.json               /api/* proxy to Render + /visit/* rewrite + headers
  resume.pdf                the résumé, linked from the hero and tracked
backend/                    ← Render (Root Directory = backend)
  app/main.py               app factory, lifespan, CORS, dev static mount
  app/config.py             env parsing, campaign URLs, boot warnings
  app/models.py             the schema (SQLAlchemy Core)
  app/db.py                 engine, create_all, session helpers
  app/security.py           IP hashing, geo headers, rate limits, auth
  app/repo.py               every query; nothing else writes SQL
  app/knowledge.py          resume chunks, retrieval, prompt, fallback answers
  app/llm.py                OpenRouter client, model chain, shared runner
  app/evaluate.py           onboarding reply -> JSON identity extraction
  app/responder.py          session shape, forwarding, first-wins answers
  app/analytics.py          pure Telegram renderers
  app/bot.py                commands, buttons, owner replies
  app/telegram.py           Bot API transport, polling, webhook
  app/routers/resume.py     resume-download notification
  app/routers/chat.py       start, send, poll
  app/routers/telegram.py   webhook
  app/routers/admin.py      sources API
  db/schema.sql             the same schema in plain SQL
  db/reset.sql              drop old tables when upgrading
  requirements*.txt         runtime and test dependencies
  tests/                    API, bot, LLM and evaluator suites
render.yaml                 Render blueprint (backend service + env vars)
README.md                   this file
.gitignore                  secrets and local state (never committed)
server/                     the previous Node implementation — superseded, not
                            deployed. Kept for reference only.
```
