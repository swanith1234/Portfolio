/* ============================================================
   Store — one interface, two backends.

   Supabase (REST + service_role) when configured, otherwise a
   local JSON file so the whole thing runs on day one without
   credentials. Both implement exactly the same functions, so the
   routes never branch.

   Privacy: raw IPs are never stored. Only a salted truncated hash.
   ============================================================ */

import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { cfg, DATA_DIR } from './config.mjs';

const supabaseOn = () => Boolean(cfg.supabase.url && cfg.supabase.key);
export const backend = () => (supabaseOn() ? 'supabase' : 'local');

/* ------------------------------------------------------------
   Supabase REST
   ------------------------------------------------------------ */
function sbUrl(pathQuery) {
  return `${cfg.supabase.url}/rest/v1/${pathQuery}`;
}

async function sb(pathQuery, { method = 'GET', body, prefer } = {}) {
  const headers = {
    apikey: cfg.supabase.key,
    authorization: `Bearer ${cfg.supabase.key}`,
    'content-type': 'application/json',
  };
  if (prefer) headers.prefer = prefer;

  const res = await fetch(sbUrl(pathQuery), {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });

  const text = await res.text();
  let data = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = text;
    }
  }

  if (!res.ok) {
    const err = new Error(`supabase ${method} ${pathQuery} -> ${res.status}`);
    err.status = res.status;
    err.body = data;
    throw err;
  }
  return data;
}

async function sbCount(pathQuery) {
  const res = await fetch(sbUrl(pathQuery), {
    headers: {
      apikey: cfg.supabase.key,
      authorization: `Bearer ${cfg.supabase.key}`,
      prefer: 'count=exact',
      range: '0-0',
    },
  });
  const range = res.headers.get('content-range') || '';
  const total = Number(range.split('/')[1]);
  return Number.isFinite(total) ? total : 0;
}

/* ------------------------------------------------------------
   Local JSON store
   ------------------------------------------------------------ */
const LOCAL_FILE = path.join(DATA_DIR, 'store.json');

function blank() {
  return {
    campaigns: [],
    visitors: {},
    visitorSources: {},
    visits: [],
    sessions: {},
    messages: [],
    nextMessageId: 1,
    nextVisitId: 1,
  };
}

let local = blank();
let saveTimer = null;

function loadLocal() {
  try {
    fs.mkdirSync(DATA_DIR, { recursive: true });
    if (fs.existsSync(LOCAL_FILE)) {
      local = { ...blank(), ...JSON.parse(fs.readFileSync(LOCAL_FILE, 'utf8')) };
    }
  } catch (err) {
    console.warn('[store] could not read local store, starting empty:', err.message);
    local = blank();
  }
}

function writeLocalNow() {
  if (supabaseOn()) return;
  try {
    fs.mkdirSync(DATA_DIR, { recursive: true });
    const tmp = `${LOCAL_FILE}.tmp`;
    fs.writeFileSync(tmp, JSON.stringify(local, null, 0));
    fs.renameSync(tmp, LOCAL_FILE);
  } catch (err) {
    console.warn('[store] save failed:', err.message);
  }
}

function saveLocal() {
  if (supabaseOn()) return;
  if (saveTimer) return;
  // Coalesce bursts of writes; the timer is unref'd so it never holds the
  // process open. flush() below is what guarantees nothing is lost on exit.
  saveTimer = setTimeout(() => {
    saveTimer = null;
    writeLocalNow();
  }, 200);
  saveTimer.unref?.();
}

/**
 * Write any pending state immediately. Call this on shutdown: the debounce
 * above is unref'd, so a fast exit would otherwise drop the last event.
 */
export function flush() {
  if (saveTimer) {
    clearTimeout(saveTimer);
    saveTimer = null;
  }
  writeLocalNow();
}

loadLocal();

// Last-resort safety net: covers crashes and any path that forgets to flush.
// Registered after loadLocal() so a very early exit can never blank the file.
// writeFileSync is synchronous, so it is legal inside an exit handler.
process.on('exit', () => {
  if (!supabaseOn()) writeLocalNow();
});

/* ------------------------------------------------------------
   Settings (owner toggles). Always local — this is bot config,
   not customer data.
   ------------------------------------------------------------ */
const SETTINGS_FILE = path.join(DATA_DIR, 'settings.json');
let settingsCache = null;

export function getSettings() {
  if (settingsCache) return settingsCache;
  let saved = {};
  try {
    if (fs.existsSync(SETTINGS_FILE)) saved = JSON.parse(fs.readFileSync(SETTINGS_FILE, 'utf8'));
  } catch {
    saved = {};
  }
  settingsCache = {
    aiEnabled: saved.aiEnabled !== false,
    paused: saved.paused === true,
  };
  return settingsCache;
}

export function setSettings(patch) {
  settingsCache = { ...getSettings(), ...patch };
  try {
    fs.mkdirSync(DATA_DIR, { recursive: true });
    fs.writeFileSync(SETTINGS_FILE, JSON.stringify(settingsCache, null, 2));
  } catch (err) {
    console.warn('[store] settings save failed:', err.message);
  }
  return settingsCache;
}

/* ------------------------------------------------------------
   Campaigns
   ------------------------------------------------------------ */
export async function ensureCampaign(slug, label = null) {
  const existing = await getCampaign(slug);
  if (existing) return existing;

  const row = {
    slug,
    label: label || null,
    muted: false,
    created_at: new Date().toISOString(),
  };

  if (supabaseOn()) {
    const rows = await sb('campaigns?on_conflict=slug', {
      method: 'POST',
      body: [row],
      prefer: 'resolution=ignore-duplicates,return=representation',
    });
    return rows[0] || (await getCampaign(slug));
  }

  local.campaigns.push(row);
  saveLocal();
  return row;
}

export async function getCampaign(slug) {
  if (supabaseOn()) {
    const rows = await sb(`campaigns?select=*&slug=eq.${encodeURIComponent(slug)}&limit=1`);
    return rows[0] || null;
  }
  return local.campaigns.find((c) => c.slug === slug) || null;
}

export async function listCampaigns() {
  if (supabaseOn()) return sb('campaigns?select=*&order=created_at.desc');
  return [...local.campaigns].sort((a, b) => b.created_at.localeCompare(a.created_at));
}

export async function updateCampaign(slug, patch) {
  if (supabaseOn()) {
    const rows = await sb(`campaigns?slug=eq.${encodeURIComponent(slug)}`, {
      method: 'PATCH',
      body: patch,
      prefer: 'return=representation',
    });
    return rows[0] || null;
  }
  const row = local.campaigns.find((c) => c.slug === slug);
  if (!row) return null;
  Object.assign(row, patch);
  saveLocal();
  return row;
}

/* ------------------------------------------------------------
   Visitors + visits
   ------------------------------------------------------------ */
export async function getVisitor(id) {
  if (supabaseOn()) {
    const rows = await sb(`visitors?select=*&id=eq.${encodeURIComponent(id)}&limit=1`);
    return rows[0] || null;
  }
  return local.visitors[id] || null;
}

export async function updateVisitor(id, patch) {
  if (supabaseOn()) {
    const rows = await sb(`visitors?id=eq.${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: patch,
      prefer: 'return=representation',
    });
    return rows[0] || null;
  }
  const row = local.visitors[id];
  if (!row) return null;
  Object.assign(row, patch);
  saveLocal();
  return row;
}

/**
 * Record one verified pageview.
 * Returns { newVisitor, newVisitorSource, visit, totalVisits }.
 */
export async function recordVisit(input) {
  const now = new Date().toISOString();
  const id = input.visitorId;
  const source = input.source || 'direct';

  const visitorRow = {
    id,
    first_seen: now,
    last_seen: now,
    country: input.country || null,
    city: input.city || null,
    device: input.device || null,
    browser: input.browser || null,
    os: input.os || null,
    ip_hash: input.ipHash || null,
    blocked: false,
  };

  const visitRow = {
    visitor_id: id,
    source,
    path: input.path || null,
    referrer_host: input.referrerHost || null,
    country: input.country || null,
    city: input.city || null,
    region: input.region || null,
    device: input.device || null,
    browser: input.browser || null,
    os: input.os || null,
    user_agent: input.userAgent ? String(input.userAgent).slice(0, 400) : null,
    created_at: now,
  };

  if (supabaseOn()) {
    const vRows = await sb('visitors?on_conflict=id', {
      method: 'POST',
      body: [visitorRow],
      prefer: 'resolution=ignore-duplicates,return=representation',
    });
    const newVisitor = vRows.length > 0;
    if (!newVisitor) {
      await sb(`visitors?id=eq.${encodeURIComponent(id)}`, {
        method: 'PATCH',
        body: { last_seen: now, country: visitorRow.country, city: visitorRow.city, device: visitorRow.device, browser: visitorRow.browser, os: visitorRow.os },
      });
    }

    const sRows = await sb('visitor_sources?on_conflict=visitor_id,source', {
      method: 'POST',
      body: [{ visitor_id: id, source, first_visit_at: now, last_visit_at: now, visit_count: 1 }],
      prefer: 'resolution=ignore-duplicates,return=representation',
    });
    const newVisitorSource = sRows.length > 0;
    if (!newVisitorSource) {
      const cur = await sb(
        `visitor_sources?select=visit_count&visitor_id=eq.${encodeURIComponent(id)}&source=eq.${encodeURIComponent(source)}&limit=1`,
      );
      await sb(
        `visitor_sources?visitor_id=eq.${encodeURIComponent(id)}&source=eq.${encodeURIComponent(source)}`,
        { method: 'PATCH', body: { last_visit_at: now, visit_count: (cur[0]?.visit_count || 0) + 1 } },
      );
    }

    const rows = await sb('visits', {
      method: 'POST',
      body: [visitRow],
      prefer: 'return=representation',
    });
    return { newVisitor, newVisitorSource, visit: rows[0] };
  }

  /* local */
  const existing = local.visitors[id];
  if (!existing) {
    local.visitors[id] = { ...visitorRow, name: null, organization: null };
  } else {
    Object.assign(existing, {
      last_seen: now,
      country: visitorRow.country ?? existing.country,
      city: visitorRow.city ?? existing.city,
      device: visitorRow.device ?? existing.device,
      browser: visitorRow.browser ?? existing.browser,
      os: visitorRow.os ?? existing.os,
    });
  }

  const key = `${id}|${source}`;
  const vs = local.visitorSources[key];
  const newVisitorSource = !vs;
  if (vs) {
    vs.last_visit_at = now;
    vs.visit_count = (vs.visit_count || 1) + 1;
  } else {
    local.visitorSources[key] = {
      visitor_id: id,
      source,
      first_visit_at: now,
      last_visit_at: now,
      visit_count: 1,
    };
  }

  const visit = { id: local.nextVisitId++, ...visitRow };
  local.visits.push(visit);
  saveLocal();

  return { newVisitor: !existing, newVisitorSource, visit };
}

export async function queryVisits({ since = null, source = null, limit = 5000 } = {}) {
  if (supabaseOn()) {
    const parts = ['select=*', 'order=created_at.desc', `limit=${limit}`];
    if (since) parts.push(`created_at=gte.${encodeURIComponent(since)}`);
    if (source) parts.push(`source=eq.${encodeURIComponent(source)}`);
    return sb(`visits?${parts.join('&')}`);
  }

  return local.visits
    .filter((v) => (!since || v.created_at >= since) && (!source || v.source === source))
    .sort((a, b) => b.created_at.localeCompare(a.created_at))
    .slice(0, limit);
}

export async function recentVisits(limit = 10) {
  return queryVisits({ limit });
}

/** All-time counters, cheaply. */
export async function totals() {
  if (supabaseOn()) {
    const [visits, uniques, visitors] = await Promise.all([
      sbCount('visits?select=id'),
      sbCount('visitor_sources?select=source'),
      sbCount('visitors?select=id'),
    ]);
    return { visits, uniques, visitors };
  }
  return {
    visits: local.visits.length,
    uniques: Object.keys(local.visitorSources).length,
    visitors: Object.keys(local.visitors).length,
  };
}

/* ------------------------------------------------------------
   Chat sessions
   ------------------------------------------------------------ */
export async function createSession({ visitorId, source, ipHash }) {
  const now = new Date().toISOString();
  const row = {
    id: crypto.randomUUID(),
    visitor_id: visitorId,
    source: source || 'direct',
    name: null,
    organization: null,
    stage: 'name',
    exchange_count: 0,
    ip_hash: ipHash || null,
    created_at: now,
    updated_at: now,
    closed_at: null,
  };

  if (supabaseOn()) {
    const rows = await sb('chat_sessions', {
      method: 'POST',
      body: [row],
      prefer: 'return=representation',
    });
    return rows[0];
  }

  local.sessions[row.id] = row;
  saveLocal();
  return row;
}

export async function getSession(id) {
  if (supabaseOn()) {
    const rows = await sb(`chat_sessions?select=*&id=eq.${encodeURIComponent(id)}&limit=1`);
    return rows[0] || null;
  }
  return local.sessions[id] || null;
}

export async function findOpenSession(visitorId, source) {
  if (supabaseOn()) {
    const rows = await sb(
      `chat_sessions?select=*&visitor_id=eq.${encodeURIComponent(visitorId)}&source=eq.${encodeURIComponent(
        source || 'direct',
      )}&stage=neq.closed&order=created_at.desc&limit=1`,
    );
    return rows[0] || null;
  }
  return (
    Object.values(local.sessions)
      .filter(
        (s) => s.visitor_id === visitorId && s.source === (source || 'direct') && s.stage !== 'closed',
      )
      .sort((a, b) => b.created_at.localeCompare(a.created_at))[0] || null
  );
}

/** The newest session for this visitor and source, whatever its stage. */
export async function latestSession(visitorId, source) {
  if (supabaseOn()) {
    const rows = await sb(
      `chat_sessions?select=*&visitor_id=eq.${encodeURIComponent(visitorId)}&source=eq.${encodeURIComponent(
        source || 'direct',
      )}&order=created_at.desc&limit=1`,
    );
    return rows[0] || null;
  }
  return (
    Object.values(local.sessions)
      .filter((s) => s.visitor_id === visitorId && s.source === (source || 'direct'))
      .sort((a, b) => b.created_at.localeCompare(a.created_at))[0] || null
  );
}

export async function updateSession(id, patch) {
  const body = { ...patch, updated_at: new Date().toISOString() };

  if (supabaseOn()) {
    const rows = await sb(`chat_sessions?id=eq.${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body,
      prefer: 'return=representation',
    });
    return rows[0] || null;
  }

  const row = local.sessions[id];
  if (!row) return null;
  Object.assign(row, body);
  saveLocal();
  return row;
}

/* ------------------------------------------------------------
   Chat messages
   ------------------------------------------------------------ */
export async function addMessage({ sessionId, role, text, replyTo = null, held = false }) {
  const now = new Date().toISOString();

  if (supabaseOn()) {
    const rows = await sb('chat_messages', {
      method: 'POST',
      body: [{ session_id: sessionId, role, text, reply_to: replyTo, held, created_at: now }],
      prefer: 'return=representation',
    });
    return rows[0];
  }

  const row = {
    id: local.nextMessageId++,
    session_id: sessionId,
    role,
    text,
    reply_to: replyTo,
    telegram_message_id: null,
    held,
    created_at: now,
  };
  local.messages.push(row);
  saveLocal();
  return row;
}

export async function getMessage(id) {
  if (supabaseOn()) {
    const rows = await sb(`chat_messages?select=*&id=eq.${encodeURIComponent(id)}&limit=1`);
    return rows[0] || null;
  }
  return local.messages.find((m) => m.id === Number(id)) || null;
}

export async function setMessageTelegramId(id, telegramMessageId) {
  if (supabaseOn()) {
    await sb(`chat_messages?id=eq.${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: { telegram_message_id: telegramMessageId },
    });
    return;
  }
  const row = local.messages.find((m) => m.id === Number(id));
  if (row) {
    row.telegram_message_id = telegramMessageId;
    saveLocal();
  }
}

export async function findMessageByTelegramId(telegramMessageId) {
  if (supabaseOn()) {
    const rows = await sb(
      `chat_messages?select=*&telegram_message_id=eq.${encodeURIComponent(telegramMessageId)}&limit=1`,
    );
    return rows[0] || null;
  }
  return local.messages.find((m) => m.telegram_message_id === Number(telegramMessageId)) || null;
}

export async function setMessageHeld(id, held) {
  if (supabaseOn()) {
    await sb(`chat_messages?id=eq.${encodeURIComponent(id)}`, { method: 'PATCH', body: { held } });
    return;
  }
  const row = local.messages.find((m) => m.id === Number(id));
  if (row) {
    row.held = held;
    saveLocal();
  }
}

/**
 * First response wins. The database enforces it with a unique index on
 * reply_to, so two writers racing still produce exactly one visible answer.
 * Returns the stored reply, or null if somebody already answered.
 */
export async function replyToTurn({ sessionId, replyTo, role, text }) {
  const now = new Date().toISOString();

  if (supabaseOn()) {
    try {
      const rows = await sb('chat_messages', {
        method: 'POST',
        body: [{ session_id: sessionId, role, text, reply_to: replyTo, held: false, created_at: now }],
        prefer: 'return=representation',
      });
      return rows[0] || null;
    } catch (err) {
      if (err.status === 409) return null; // already answered
      throw err;
    }
  }

  if (local.messages.some((m) => m.reply_to === Number(replyTo))) return null;

  const row = {
    id: local.nextMessageId++,
    session_id: sessionId,
    role,
    text,
    reply_to: Number(replyTo),
    telegram_message_id: null,
    held: false,
    created_at: now,
  };
  local.messages.push(row);
  saveLocal();
  return row;
}

export async function listMessages(sessionId, limit = 200) {
  if (supabaseOn()) {
    return sb(
      `chat_messages?select=*&session_id=eq.${encodeURIComponent(sessionId)}&order=id.asc&limit=${limit}`,
    );
  }
  return local.messages
    .filter((m) => m.session_id === sessionId)
    .sort((a, b) => a.id - b.id)
    .slice(-limit);
}

export async function messagesAfter(sessionId, afterId = 0, limit = 50) {
  if (supabaseOn()) {
    return sb(
      `chat_messages?select=*&session_id=eq.${encodeURIComponent(
        sessionId,
      )}&id=gt.${Number(afterId) || 0}&order=id.asc&limit=${limit}`,
    );
  }
  return local.messages
    .filter((m) => m.session_id === sessionId && m.id > Number(afterId || 0))
    .sort((a, b) => a.id - b.id)
    .slice(0, limit);
}

/** Recent turns for the model's context, oldest first. */
export async function historyForLLM(sessionId, limit = 12) {
  const rows = await listMessages(sessionId, 200);
  return rows.slice(-limit);
}
