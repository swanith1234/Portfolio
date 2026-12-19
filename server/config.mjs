/* ============================================================
   Config — loads .env without a dependency, validates, and
   reports what is missing instead of crashing.
   ============================================================ */

import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
export const ROOT = path.resolve(HERE, '..');
export const DATA_DIR = path.join(ROOT, '.data');

/* ---------- tiny .env loader ---------- */
function loadEnvFile(file) {
  if (!fs.existsSync(file)) return;
  const src = fs.readFileSync(file, 'utf8');
  for (const raw of src.split(/\r?\n/)) {
    const line = raw.trim();
    if (!line || line.startsWith('#')) continue;
    const eq = line.indexOf('=');
    if (eq < 1) continue;
    const key = line.slice(0, eq).trim();
    let val = line.slice(eq + 1).trim();
    if (
      (val.startsWith('"') && val.endsWith('"')) ||
      (val.startsWith("'") && val.endsWith("'"))
    ) val = val.slice(1, -1);
    if (process.env[key] === undefined) process.env[key] = val;
  }
}

loadEnvFile(path.join(ROOT, '.env'));

/* ---------- typed readers ---------- */
const str = (k, d = '') => String(process.env[k] ?? d).trim();
const num = (k, d) => {
  const n = Number(process.env[k]);
  return Number.isFinite(n) ? n : d;
};
const on = (k, d) => {
  const v = str(k).toLowerCase();
  if (!v) return d;
  return /^(1|true|yes|on|enabled)$/.test(v);
};

/* ---------- persisted visit secret ---------- */
function visitSecret() {
  const provided = str('VISIT_SECRET');
  if (provided.length >= 16) return provided;

  fs.mkdirSync(DATA_DIR, { recursive: true });
  const file = path.join(DATA_DIR, 'visit.secret');
  if (fs.existsSync(file)) {
    const saved = fs.readFileSync(file, 'utf8').trim();
    if (saved.length >= 16) return saved;
  }
  const made = crypto.randomBytes(32).toString('hex');
  fs.writeFileSync(file, made, { mode: 0o600 });
  return made;
}

export const cfg = {
  port: num('PORT', 4173),
  publicUrl: str('PUBLIC_URL').replace(/\/+$/, ''),
  tz: str('OWNER_TZ', 'Asia/Kolkata'),

  telegram: {
    token: str('TELEGRAM_BOT_TOKEN'),
    ownerId: str('TELEGRAM_OWNER_ID'),
    mode: str('TELEGRAM_MODE', 'poll').toLowerCase() === 'webhook' ? 'webhook' : 'poll',
    webhookUrl: str('TELEGRAM_WEBHOOK_URL'),
    webhookSecret: str('TELEGRAM_WEBHOOK_SECRET'),
    botUsername: str('TELEGRAM_BOT_USERNAME'),
  },

  openrouter: {
    key: str('OPENROUTER_API_KEY'),
    model: str('OPENROUTER_MODEL', 'openai/gpt-4o-mini'),
    timeoutMs: num('OPENROUTER_TIMEOUT_MS', 15000),
  },

  supabase: {
    url: str('SUPABASE_URL').replace(/\/+$/, ''),
    key: str('SUPABASE_SERVICE_KEY'),
  },

  visit: {
    secret: visitSecret(),
    tokenTtlMs: num('VISIT_TOKEN_TTL_MS', 5 * 60 * 1000),
    minDwellMs: num('VISIT_MIN_DWELL_MS', 1200),
  },

  chat: {
    maxExchanges: num('CHAT_MAX_EXCHANGES', 10),
    aiAutoReply: on('CHAT_AI_AUTOREPLY', true),
    maxChars: num('CHAT_MAX_CHARS', 800),
    ratePerMin: num('CHAT_RATE_PER_MIN', 12),
  },
};

/* ---------- capability flags + boot warnings ---------- */
export const flags = {
  telegram: Boolean(cfg.telegram.token && cfg.telegram.ownerId),
  openrouter: Boolean(cfg.openrouter.key),
  supabase: Boolean(cfg.supabase.url && cfg.supabase.key),
  publicUrl: Boolean(cfg.publicUrl),
};

export const warnings = [];

if (!cfg.telegram.token) warnings.push('TELEGRAM_BOT_TOKEN is empty — no notifications, chat handoff disabled.');
if (!cfg.telegram.ownerId) warnings.push('TELEGRAM_OWNER_ID is empty — every incoming Telegram update will be ignored.');
if (!cfg.openrouter.key) warnings.push('OPENROUTER_API_KEY is empty — the bot answers from the local resume knowledge base only.');
if (!cfg.supabase.url) warnings.push('Supabase is not configured — using the local JSON store in .data/. Fine for dev, not for deployment.');
if (!cfg.publicUrl) warnings.push('PUBLIC_URL is empty — campaign links will point at localhost.');
if (cfg.telegram.mode === 'webhook' && !cfg.telegram.webhookUrl)
  warnings.push('TELEGRAM_MODE=webhook but TELEGRAM_WEBHOOK_URL is empty — webhook will not register.');

/* ---------- link helpers ---------- */
export function baseUrl() {
  return cfg.publicUrl || `http://localhost:${cfg.port}`;
}

export function campaignUrl(slug) {
  return `${baseUrl()}/visit/${encodeURIComponent(slug)}`;
}

export function telegramDeepLink(payload = '') {
  const user = cfg.telegram.botUsername || 'swanithpidugu_bot';
  const q = payload ? `?start=${encodeURIComponent(payload)}` : '';
  return `https://t.me/${user}${q}`;
}

export function slugify(input) {
  return String(input || '')
    .toLowerCase()
    .trim()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 40);
}
