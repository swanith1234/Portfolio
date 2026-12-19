/* ============================================================
   Chat state machine.

   name → organisation → free chat → Telegram handoff.

   Every visitor message is mirrored to Telegram. The answer to a
   message is produced exactly once: whichever of the AI or the owner
   writes first wins, and the store enforces it.
   ============================================================ */

import { cfg, slugify, telegramDeepLink } from '../config.mjs';
import * as store from '../store.mjs';
import { readJson, sendJson, clientIp, hashIp, nowIso } from '../lib/http.mjs';
import { allow } from '../lib/ratelimit.mjs';
import { notify, esc } from '../telegram.mjs';
import { answerTurn } from '../responder.mjs';

const VISITOR_ID = /^[A-Za-z0-9_-]{8,64}$/;
const SESSION_ID = /^[A-Za-z0-9-]{8,64}$/;

/* A conversation that just ended stays ended for this long. Long enough that
   the handoff cannot be undone by reopening the panel; short enough that a
   genuine next-day return starts fresh. */
const REOPEN_WINDOW_MS = 6 * 60 * 60 * 1000;

const GREETING =
  "Hey — I'm PIP, the guide on this page. I answer questions about Swanith straight from his resume, and he can jump in himself. First: who am I speaking with?";

function publicSession(session) {
  const used = Number(session.exchange_count || 0);
  return {
    id: session.id,
    stage: session.stage,
    name: session.name,
    organization: session.organization,
    exchangeCount: used,
    remaining: Math.max(0, cfg.chat.maxExchanges - used),
    maxExchanges: cfg.chat.maxExchanges,
    closed: session.stage === 'closed',
    telegram: telegramDeepLink(`ref_${session.source || 'direct'}`),
    aiEnabled: store.getSettings().aiEnabled && cfg.chat.aiAutoReply,
  };
}

function publicMessage(m) {
  return {
    id: m.id,
    role: m.role,
    text: m.text,
    at: m.created_at,
    replyTo: m.reply_to ?? null,
  };
}

const firstName = (s) => String(s || '').trim().split(/\s+/)[0] || 'there';
const shortId = (id) => String(id || '').slice(0, 8);

/* ------------------------------------------------------------
   POST /api/chat/start
   ------------------------------------------------------------ */
export async function start(req, res) {
  const body = await readJson(req).catch(() => null);
  if (!body) return sendJson(res, 400, { ok: false, error: 'bad_body' });

  const { visitorId } = body;
  const source = slugify(body.source || 'direct') || 'direct';

  if (!VISITOR_ID.test(visitorId || '')) {
    return sendJson(res, 400, { ok: false, error: 'bad_visitor' });
  }

  const limit = allow(`chatstart:${visitorId}`, 20, 60_000);
  if (!limit.ok) return sendJson(res, 429, { ok: false, error: 'rate_limited' });

  const visitor = await store.getVisitor(visitorId);
  if (visitor?.blocked) {
    return sendJson(res, 200, { ok: true, blocked: true, closed: true });
  }

  let session = await store.findOpenSession(visitorId, source);
  const fresh = !session;

  /* Finished a conversation a moment ago? Show the handoff again instead of
     handing out a brand-new budget — otherwise the cap resets on any reload. */
  if (!session) {
    const last = await store.latestSession(visitorId, source);
    const closedAt = last && Date.parse(last.closed_at || last.updated_at || last.created_at);
    if (last?.stage === 'closed' && Number.isFinite(closedAt) && Date.now() - closedAt < REOPEN_WINDOW_MS) {
      const messages = await store.listMessages(last.id);
      return sendJson(res, 200, {
        ok: true,
        fresh: false,
        resumed: true,
        session: publicSession(last),
        messages: messages.map(publicMessage),
      });
    }
  }

  if (!session) {
    session = await store.createSession({
      visitorId,
      source,
      ipHash: hashIp(clientIp(req), cfg.visit.secret),
    });

    if (visitor?.name) {
      // Returning visitor: skip what we already know.
      await store.updateSession(session.id, {
        name: visitor.name,
        organization: visitor.organization || null,
        stage: visitor.organization ? 'chat' : 'org',
      });
      session = await store.getSession(session.id);
      await store.addMessage({
        sessionId: session.id,
        role: 'bot',
        text: visitor.organization
          ? `Welcome back, ${firstName(visitor.name)}. Ask me anything about Swanith's work.`
          : `Welcome back, ${firstName(visitor.name)}. Which organisation are you with?`,
      });
    } else {
      await store.addMessage({ sessionId: session.id, role: 'bot', text: GREETING });
    }
  }

  const messages = await store.listMessages(session.id);

  return sendJson(res, 200, {
    ok: true,
    fresh,
    session: publicSession(session),
    messages: messages.map(publicMessage),
  });
}

/* ------------------------------------------------------------
   POST /api/chat/send
   ------------------------------------------------------------ */
export async function send(req, res) {
  const body = await readJson(req).catch(() => null);
  if (!body) return sendJson(res, 400, { ok: false, error: 'bad_body' });

  const { sessionId } = body;
  if (!SESSION_ID.test(sessionId || '')) {
    return sendJson(res, 400, { ok: false, error: 'bad_session' });
  }

  const session = await store.getSession(sessionId);
  if (!session) return sendJson(res, 404, { ok: false, error: 'no_session' });

  if (session.stage === 'closed') {
    return sendJson(res, 200, { ok: true, closed: true, session: publicSession(session) });
  }

  const visitor = await store.getVisitor(session.visitor_id);
  if (visitor?.blocked) return sendJson(res, 200, { ok: true, blocked: true });

  const limit = allow(`chat:${session.visitor_id}`, cfg.chat.ratePerMin, 60_000);
  if (!limit.ok) {
    return sendJson(res, 429, {
      ok: false,
      error: 'rate_limited',
      retryIn: Math.ceil(limit.resetIn / 1000),
    });
  }

  const clean = String(body.text ?? '')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, cfg.chat.maxChars);

  if (!clean) return sendJson(res, 400, { ok: false, error: 'empty' });

  /* ---------- stage: name ---------- */
  if (session.stage === 'name') {
    if (clean.length < 2) {
      await store.addMessage({
        sessionId: session.id,
        role: 'bot',
        text: "I didn't catch that — what name should I use?",
      });
      return sendJson(res, 200, { ok: true, session: publicSession(session) });
    }

    await store.addMessage({ sessionId: session.id, role: 'visitor', text: clean });
    await store.updateVisitor(session.visitor_id, { name: clean.slice(0, 60) });
    const updated = await store.updateSession(session.id, {
      name: clean.slice(0, 60),
      stage: 'org',
    });

    await store.addMessage({
      sessionId: session.id,
      role: 'bot',
      text: `Nice to meet you, ${firstName(clean)}. Which organisation are you with?`,
    });

    notify(
      [
        '👤 <b>New chat</b>',
        '',
        `<b>Name:</b> ${esc(clean)}`,
        `<b>Source:</b> <code>${esc(session.source)}</code>`,
        `<b>Visitor:</b> <code>${esc(shortId(session.visitor_id))}</code>`,
        '',
        `<i>Waiting for their organisation…</i>`,
      ].join('\n'),
      null,
    ).catch(() => {});

    return sendJson(res, 200, { ok: true, session: publicSession(updated) });
  }

  /* ---------- stage: organisation ---------- */
  if (session.stage === 'org') {
    await store.addMessage({ sessionId: session.id, role: 'visitor', text: clean });
    await store.updateVisitor(session.visitor_id, { organization: clean.slice(0, 80) });
    const updated = await store.updateSession(session.id, {
      organization: clean.slice(0, 80),
      stage: 'chat',
    });

    await store.addMessage({
      sessionId: session.id,
      role: 'bot',
      text: `Thanks, ${firstName(session.name)}. Ask me anything about Swanith's work — you have ${cfg.chat.maxExchanges} messages before I put you straight through to him.`,
    });

    notify(
      [
        '🏢 <b>Organisation</b>',
        '',
        `<b>${esc(session.name || 'Visitor')}</b> — ${esc(clean)}`,
        `<b>Source:</b> <code>${esc(session.source)}</code>`,
        '',
        `<i>Free chat is now open. Reply to any message to answer it yourself.</i>`,
      ].join('\n'),
      null,
    ).catch(() => {});

    return sendJson(res, 200, { ok: true, session: publicSession(updated) });
  }

  /* ---------- stage: chat ---------- */
  const count = Number(session.exchange_count || 0) + 1;
  const willClose = count >= cfg.chat.maxExchanges;

  const turn = await store.addMessage({ sessionId: session.id, role: 'visitor', text: clean });
  await store.updateSession(session.id, {
    exchange_count: count,
    stage: willClose ? 'closed' : 'chat',
    closed_at: willClose ? nowIso() : null,
  });

  const header = [
    `💬 <b>${esc(session.name || 'Visitor')}</b>${session.organization ? ` · ${esc(session.organization)}` : ''}`,
    `<i>${esc(session.source)} · message ${count}/${cfg.chat.maxExchanges}${willClose ? ' · final' : ''}</i>`,
    '',
    esc(clean),
  ].join('\n');

  const telegramId = await notify(header, [
    [
      { text: "I'll answer", callback_data: `hold:${turn.id}` },
      { text: 'Let AI answer', callback_data: `ai:${turn.id}` },
    ],
  ]);

  if (telegramId) await store.setMessageTelegramId(turn.id, telegramId);

  // Fire the answer without blocking the response — the client polls for it.
  const settings = store.getSettings();
  if (settings.aiEnabled && cfg.chat.aiAutoReply) {
    answerTurn(turn.id, {
      ...session,
      exchange_count: count,
    }).catch((err) => console.warn('[chat] answer failed:', err.message));
  }

  const updated = await store.getSession(session.id);

  return sendJson(res, 200, {
    ok: true,
    turnId: turn.id,
    session: publicSession(updated),
  });
}

/* ------------------------------------------------------------
   GET /api/chat/poll?sessionId=&after=
   ------------------------------------------------------------ */
export async function poll(req, res, params, url) {
  const sessionId = url.searchParams.get('sessionId') || '';
  const after = Number(url.searchParams.get('after') || 0);

  if (!SESSION_ID.test(sessionId)) {
    return sendJson(res, 400, { ok: false, error: 'bad_session' });
  }

  const session = await store.getSession(sessionId);
  if (!session) return sendJson(res, 404, { ok: false, error: 'no_session' });

  const messages = await store.messagesAfter(sessionId, Number.isFinite(after) ? after : 0, 50);

  return sendJson(res, 200, {
    ok: true,
    session: publicSession(session),
    messages: messages.map(publicMessage),
  });
}
