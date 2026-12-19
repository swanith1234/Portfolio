/* Telegram Bot API transport. Raw fetch, no framework — the surface we
   need is five methods and one webhook. */

import { cfg } from './config.mjs';

const base = (method) => `https://api.telegram.org/bot${cfg.telegram.token}/${method}`;

export function configured() {
  return Boolean(cfg.telegram.token);
}

export async function api(method, payload = {}) {
  if (!cfg.telegram.token) {
    return { ok: false, description: 'TELEGRAM_BOT_TOKEN is not set' };
  }

  try {
    const res = await fetch(base(method), {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const data = await res.json().catch(() => ({}));

    if (!data.ok) {
      if (data.error_code === 429) {
        const wait = data.parameters?.retry_after || 1;
        console.warn(`[telegram] rate limited, retry in ${wait}s`);
        await new Promise((r) => setTimeout(r, Math.min(wait, 5) * 1000));
      } else if (!/message is not modified/i.test(data.description || '')) {
        console.warn(`[telegram] ${method} failed: ${data.error_code} ${data.description}`);
      }
    }
    return data;
  } catch (err) {
    console.warn(`[telegram] ${method} threw:`, err.message);
    return { ok: false, description: err.message };
  }
}

export function esc(text) {
  return String(text ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
}

export function ownerChatId() {
  return cfg.telegram.ownerId;
}

/**
 * Send to the owner. Returns the Telegram message_id so replies can be
 * mapped back to the visitor's turn.
 */
export async function notify(text, keyboard = null, { chatId = null } = {}) {
  const data = await api('sendMessage', {
    chat_id: chatId || ownerChatId(),
    text,
    parse_mode: 'HTML',
    disable_web_page_preview: true,
    ...(keyboard ? { reply_markup: { inline_keyboard: keyboard } } : {}),
  });
  return data?.ok ? data.result.message_id : null;
}

export async function edit(chatId, messageId, text, keyboard = null) {
  return api('editMessageText', {
    chat_id: chatId,
    message_id: messageId,
    text,
    parse_mode: 'HTML',
    disable_web_page_preview: true,
    ...(keyboard ? { reply_markup: { inline_keyboard: keyboard } } : {}),
  });
}

export async function answerCallback(id, text = '') {
  return api('answerCallbackQuery', { callback_query_id: id, text, show_alert: false });
}

export async function getMe() {
  const data = await api('getMe');
  if (data?.ok) {
    cfg.telegram.botUsername = data.result.username;
    return data.result;
  }
  return null;
}

export async function setWebhook(url, secret) {
  return api('setWebhook', {
    url,
    secret_token: secret || undefined,
    allowed_updates: ['message', 'callback_query'],
    drop_pending_updates: true,
  });
}

export async function deleteWebhook() {
  return api('deleteWebhook', { drop_pending_updates: false });
}

/** Long polling — lets the whole system run on localhost with no public URL. */
export async function getUpdates(offset, timeoutSeconds = 25) {
  const url = base('getUpdates');
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), (timeoutSeconds + 10) * 1000);
  try {
    const res = await fetch(url, {
      method: 'POST',
      signal: controller.signal,
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({
        offset,
        timeout: timeoutSeconds,
        allowed_updates: ['message', 'callback_query'],
      }),
    });
    const data = await res.json().catch(() => ({}));
    return data?.ok ? data.result : [];
  } catch {
    return [];
  } finally {
    clearTimeout(timer);
  }
}
