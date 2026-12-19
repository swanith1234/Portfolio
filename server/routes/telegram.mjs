/* Telegram webhook receiver.
   Answer 200 immediately — Telegram retries anything that takes too long,
   and the handler does slow things like LLM calls. */

import { cfg } from '../config.mjs';
import { readJson, sendJson } from '../lib/http.mjs';
import { handleUpdate } from '../bot.mjs';

export async function webhook(req, res) {
  if (cfg.telegram.webhookSecret) {
    const given = req.headers['x-telegram-bot-api-secret-token'];
    if (given !== cfg.telegram.webhookSecret) {
      console.warn('[webhook] rejected: bad secret token');
      return sendJson(res, 401, { ok: false });
    }
  }

  const update = await readJson(req).catch(() => null);
  sendJson(res, 200, { ok: true });

  if (update) handleUpdate(update).catch((err) => console.error('[webhook] handler:', err));
}
