/* ============================================================
   Telegram control panel.

   Everything the owner can do lives here: campaign creation,
   analytics, muting, blocking, and answering a visitor personally.

   Only TELEGRAM_OWNER_ID is obeyed. Everyone else is ignored
   silently — no "you are not allowed" reply that confirms the bot.
   ============================================================ */

import { cfg, campaignUrl, slugify, baseUrl } from './config.mjs';
import * as store from './store.mjs';
import { api, notify, edit, esc, answerCallback, getUpdates, configured } from './telegram.mjs';
import { periodSince, summarise, renderStats, renderRecent, renderSources, PERIODS } from './analytics.mjs';
import { answerTurn } from './responder.mjs';

const MAX_TG = 3800;

function clip(text) {
  return text.length > MAX_TG ? `${text.slice(0, MAX_TG)}\n…` : text;
}

/* ---------- keyboards ---------- */
const statsKeyboard = [
  [
    { text: 'Today', callback_data: 'st:today' },
    { text: '7 days', callback_data: 'st:7d' },
  ],
  [
    { text: '30 days', callback_data: 'st:30d' },
    { text: 'All time', callback_data: 'st:all' },
  ],
  [
    { text: 'Campaigns', callback_data: 'src:list' },
    { text: 'Recent', callback_data: 'recent' },
  ],
];

function sourceKeyboard(slug, muted) {
  return [
    [
      { text: 'Stats', callback_data: `st:all` },
      { text: muted ? 'Unmute' : 'Mute', callback_data: `${muted ? 'unmute' : 'mute'}:${slug}` },
    ],
    [{ text: 'Copy link', callback_data: `link:${slug}` }],
  ];
}

function turnKeyboard(turnId) {
  return [
    [
      { text: "I'll answer", callback_data: `hold:${turnId}` },
      { text: 'Let AI answer', callback_data: `ai:${turnId}` },
    ],
  ];
}

/* ---------- formatting ---------- */
function helpText() {
  return [
    '<b>PIP control panel</b>',
    `<i>${esc(baseUrl())} · store: ${store.backend()}</i>`,
    '',
    '<b>Analytics</b>',
    '/stats — visits, uniques, sources, devices',
    '/today — today only',
    '/sources — every campaign with counts',
    '/source &lt;slug&gt; — one campaign in detail',
    '/recent — the last visits',
    '',
    '<b>Campaigns</b>',
    '/new &lt;slug&gt; [label] — create and get a link',
    '/link &lt;slug&gt; — print the URL',
    '/mute &lt;slug&gt; · /unmute &lt;slug&gt;',
    '',
    '<b>Chat bot</b>',
    '/ai on · /ai off — auto-answer toggle',
    'Reply to any visitor message to answer personally.',
    'First answer wins — if the AI already replied, yours is not sent.',
    '',
    '<b>Visitors</b>',
    '/block &lt;visitorId&gt; · /unblock &lt;visitorId&gt;',
    '/id — your Telegram id',
  ].join('\n');
}

/* ---------- analytics handlers ---------- */
async function sendStats(chatId, period, messageId = null) {
  const since = periodSince(period);
  const rows = await store.queryVisits({ since, limit: 5000 });
  const summary = summarise(rows);
  const text = clip(renderStats(summary, { period }));

  if (messageId) {
    await edit(chatId, messageId, text, statsKeyboard);
    return null;
  }
  return notify(text, statsKeyboard, { chatId });
}

async function sendSource(chatId, slug, messageId = null) {
  const campaign = await store.getCampaign(slug);
  if (!campaign) {
    const text = `No campaign called <code>${esc(slug)}</code>.\nCreate it with <code>/new ${esc(slug)}</code>.`;
    return messageId ? edit(chatId, messageId, text) : notify(text, null, { chatId });
  }

  const rows = await store.queryVisits({ since: null, source: slug, limit: 5000 });
  const summary = summarise(rows);
  const text = clip(
    `<b>🔗 ${esc(campaign.label || campaign.slug)}</b>\n` +
      `<code>${esc(campaignUrl(campaign.slug))}</code>\n\n` +
      renderStats(summary, { sourceLabel: campaign.label || campaign.slug }),
  );

  const kb = sourceKeyboard(campaign.slug, campaign.muted);
  return messageId ? edit(chatId, messageId, text, kb) : notify(text, kb, { chatId });
}

async function sendSources(chatId, messageId = null) {
  const [campaigns, rows] = await Promise.all([
    store.listCampaigns(),
    store.queryVisits({ since: null, limit: 5000 }),
  ]);
  const summary = summarise(rows);
  const text = clip(renderSources(campaigns, summary));
  return messageId ? edit(chatId, messageId, text) : notify(text, null, { chatId });
}

/* ---------- owner reply → visitor ---------- */
async function handleOwnerReply(msg) {
  const replyTo = msg.reply_to_message;
  const turn = await store.findMessageByTelegramId(replyTo.message_id);
  if (!turn) return; // replying to a stats message, not a visitor

  const text = (msg.text || msg.caption || '').trim();
  if (!text) {
    await notify('I can only forward text replies to the visitor.', null);
    return;
  }

  const session = await store.getSession(turn.session_id);
  if (!session) return;

  const stored = await store.replyToTurn({
    sessionId: session.id,
    replyTo: turn.id,
    role: 'owner',
    text: text.slice(0, 1200),
  });

  if (!stored) {
    await notify(
      '⚠️ <b>Already answered.</b>\nThat turn got its reply first, so yours was not sent — only one answer is ever shown to the visitor.',
      null,
    );
    return;
  }

  await api('setMessageReaction', {
    chat_id: msg.chat.id,
    message_id: msg.message_id,
    reaction: [{ type: 'emoji', emoji: '👌' }],
  }).catch(() => {});

  await notify(`✅ Sent to ${session.name || 'visitor'}.`, null);
}

/* ---------- commands ---------- */
async function handleCommand(chatId, cmd, args, msg) {
  const arg = args[0] || '';

  switch (cmd) {
    case 'start':
    case 'help':
      return notify(helpText(), null, { chatId });

    case 'id':
      return notify(`Your Telegram id is <code>${esc(chatId)}</code>`, null, { chatId });

    case 'stats':
      return sendStats(chatId, arg && PERIODS[arg] ? arg : 'all');

    case 'today':
      return sendStats(chatId, 'today');

    case 'week':
      return sendStats(chatId, '7d');

    case 'sources':
    case 'campaigns':
      return sendSources(chatId);

    case 'recent': {
      const rows = await store.recentVisits(Math.min(Number(arg) || 10, 20));
      return notify(clip(renderRecent(rows)), null, { chatId });
    }

    case 'source': {
      if (!arg) return notify('Usage: <code>/source microsoft</code>', null, { chatId });
      return sendSource(chatId, slugify(arg));
    }

    case 'new': {
      const slug = slugify(arg);
      if (!slug) {
        return notify(
          'Usage: <code>/new microsoft</code> or <code>/new microsoft Microsoft Careers</code>',
          null,
          { chatId },
        );
      }
      const label = args.slice(1).join(' ').trim() || null;
      const existed = await store.getCampaign(slug);
      const campaign = await store.ensureCampaign(slug, existed ? null : label);

      const url = campaignUrl(slug);
      const text = existed
        ? `<b>Already exists</b>\n\n<code>${esc(url)}</code>`
        : [
            '<b>🔗 Campaign created</b>',
            '',
            `<b>${esc(campaign.label || slug)}</b>`,
            `<code>${esc(url)}</code>`,
            '',
            '<i>Share that URL. Visits show up here the moment they are verified.</i>',
          ].join('\n');

      return notify(text, [[{ text: 'Copy link', callback_data: `link:${slug}` }]], { chatId });
    }

    case 'link': {
      const slug = slugify(arg);
      if (!slug) return notify('Usage: <code>/link microsoft</code>', null, { chatId });
      await store.ensureCampaign(slug);
      return notify(`<code>${esc(campaignUrl(slug))}</code>`, null, { chatId });
    }

    case 'mute':
    case 'unmute': {
      const slug = slugify(arg);
      if (!slug) return notify(`Usage: <code>/${cmd} microsoft</code>`, null, { chatId });
      await store.updateCampaign(slug, { muted: cmd === 'mute' });
      return notify(
        cmd === 'mute'
          ? `🔇 <code>${esc(slug)}</code> muted — visits still recorded, notifications stopped.`
          : `🔔 <code>${esc(slug)}</code> unmuted.`,
        null,
        { chatId },
      );
    }

    case 'ai': {
      const want = (arg || '').toLowerCase();
      if (!['on', 'off'].includes(want)) {
        return notify('Usage: <code>/ai on</code> or <code>/ai off</code>', null, { chatId });
      }
      store.setSettings({ aiEnabled: want === 'on' });
      return notify(
        want === 'on'
          ? '🤖 Auto-answer is <b>on</b>. Hold individual messages with "I\'ll answer".'
          : '✋ Auto-answer is <b>off</b>. You will receive every message and must reply yourself.',
        null,
        { chatId },
      );
    }

    case 'block':
    case 'unblock': {
      if (!arg) return notify(`Usage: <code>/${cmd} &lt;visitorId&gt;</code>`, null, { chatId });
      await store.updateVisitor(arg, { blocked: cmd === 'block' });
      return notify(
        cmd === 'block'
          ? `🚫 <code>${esc(arg)}</code> blocked.`
          : `✅ <code>${esc(arg)}</code> unblocked.`,
        null,
        { chatId },
      );
    }

    default:
      return notify(`Unknown command <code>/${esc(cmd)}</code>. Try /help.`, null, { chatId });
  }
}

/* ---------- callbacks ---------- */
async function handleCallback(q) {
  const chatId = String(q.message?.chat?.id || '');
  if (chatId !== String(cfg.telegram.ownerId)) {
    return answerCallback(q.id, 'Not allowed.');
  }

  const data = String(q.data || '');
  const [verb, ...rest] = data.split(':');
  const value = rest.join(':');
  const messageId = q.message.message_id;

  switch (verb) {
    case 'st': {
      await answerCallback(q.id, 'Updating…');
      return sendStats(chatId, value || 'all', messageId);
    }

    case 'src':
      await answerCallback(q.id, '');
      return sendSources(chatId);

    case 'recent': {
      await answerCallback(q.id, '');
      const rows = await store.recentVisits(10);
      return notify(clip(renderRecent(rows)), null, { chatId });
    }

    case 'block': {
      await store.updateVisitor(value, { blocked: true });
      await answerCallback(q.id, 'Visitor blocked');
      await edit(
        chatId,
        messageId,
        `${q.message.text}\n\n<i>🚫 Blocked — their events are ignored from now on.</i>`,
      );
      return;
    }

    case 'link': {
      await answerCallback(q.id, 'Campaign link');
      return notify(`<code>${esc(campaignUrl(value))}</code>`, null, { chatId });
    }

    case 'mute':
    case 'unmute': {
      await store.updateCampaign(value, { muted: verb === 'mute' });
      await answerCallback(q.id, verb === 'mute' ? 'Muted' : 'Unmuted');
      return sendSource(chatId, value, messageId);
    }

    case 'hold': {
      const turnId = Number(value);
      await store.setMessageHeld(turnId, true);
      await answerCallback(q.id, 'AI suppressed — reply to the message');
      const turn = await store.getMessage(turnId);
      if (turn) {
        await edit(
          chatId,
          messageId,
          `${q.message.text}\n\n<i>✋ Held for you — the AI will not answer this one.</i>`,
          [[{ text: 'Actually, let AI answer', callback_data: `ai:${turnId}` }]],
        );
      }
      return;
    }

    case 'ai': {
      const turnId = Number(value);
      await store.setMessageHeld(turnId, false);
      await answerCallback(q.id, 'PIP is answering…');
      const turn = await store.getMessage(turnId);
      if (!turn) return;
      const session = await store.getSession(turn.session_id);
      if (!session) return;
      const result = await answerTurn(turnId, session);
      if (!result) {
        await notify('That turn already has an answer — nothing sent.', null, { chatId });
      } else {
        await notify(`🤖 Answered ${session.name || 'the visitor'}.`, null, { chatId });
      }
      return;
    }

    default:
      return answerCallback(q.id, '');
  }
}

/* ---------- entry point ---------- */
export async function handleUpdate(update) {
  try {
    if (update.callback_query) return await handleCallback(update.callback_query);

    const msg = update.message;
    if (!msg) return;

    const chatId = String(msg.chat.id);
    if (chatId !== String(cfg.telegram.ownerId)) return; // ignore strangers silently

    if (msg.reply_to_message) return await handleOwnerReply(msg);

    const text = (msg.text || '').trim();
    if (!text.startsWith('/')) return;

    const [raw, ...args] = text.split(/\s+/);
    const cmd = raw.replace(/@[\w_]+$/, '').slice(1).toLowerCase();
    return await handleCommand(chatId, cmd, args, msg);
  } catch (err) {
    console.error('[bot] update failed:', err);
  }
}

/* ---------- long polling (default; works on localhost) ---------- */
let pollAbort = false;

export async function startPolling() {
  if (!configured()) {
    console.warn('[bot] polling disabled — no TELEGRAM_BOT_TOKEN');
    return;
  }

  await api('deleteWebhook', { drop_pending_updates: true });

  let offset = 0;
  console.log('[bot] long polling started');

  const loop = async () => {
    while (!pollAbort) {
      const updates = await getUpdates(offset, 25);
      for (const u of updates) {
        offset = Math.max(offset, u.update_id + 1);
        await handleUpdate(u);
      }
      if (!updates.length) await new Promise((r) => setTimeout(r, 400));
    }
    console.log('[bot] polling stopped');
  };

  loop().catch((err) => console.error('[bot] polling crashed:', err));
}

export function stopPolling() {
  pollAbort = true;
}
