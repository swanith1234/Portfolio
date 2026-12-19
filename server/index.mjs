/* ============================================================
   HTTP server. No framework: node:http + a 40-line router.

   The point is that `node server/index.mjs` works with zero install,
   and the browser never sees a secret.
   ============================================================ */

import http from 'node:http';
import { cfg, flags, warnings, baseUrl } from './config.mjs';
import { sendJson, sendText } from './lib/http.mjs';
import { serveHome, serveVisit, confirmVisit } from './routes/visit.mjs';
import { start as chatStart, send as chatSend, poll as chatPoll } from './routes/chat.mjs';
import { webhook as telegramWebhook } from './routes/telegram.mjs';
import { getMe, setWebhook, configured as telegramConfigured } from './telegram.mjs';
import { startPolling, stopPolling } from './bot.mjs';
import { backend, flush } from './store.mjs';

/* ---------- router ---------- */
const routes = [];

function on(method, pattern, handler) {
  routes.push({ method, parts: pattern.split('/').filter(Boolean), handler });
}

function match(method, pathname) {
  const segs = pathname.split('/').filter(Boolean);

  for (const route of routes) {
    if (route.method !== method) continue;
    if (route.parts.length !== segs.length) continue;

    const params = {};
    let ok = true;

    for (let i = 0; i < segs.length; i += 1) {
      const part = route.parts[i];
      if (part.startsWith(':')) params[part.slice(1)] = decodeURIComponent(segs[i]);
      else if (part !== segs[i]) {
        ok = false;
        break;
      }
    }

    if (ok) return { route, params };
  }
  return null;
}

/* ---------- page ---------- */
on('GET', '/', serveHome);
on('GET', '/visit/:slug', serveVisit);

/* ---------- visit tracking ---------- */
on('POST', '/api/visit/confirm', confirmVisit);

/* ---------- chat ---------- */
on('POST', '/api/chat/start', chatStart);
on('POST', '/api/chat/send', chatSend);
on('GET', '/api/chat/poll', chatPoll);

/* ---------- telegram ---------- */
on('POST', '/api/telegram/webhook', telegramWebhook);

/* ---------- misc ---------- */
on('GET', '/api/health', (req, res) => {
  sendJson(res, 200, {
    ok: true,
    uptime: Math.round(process.uptime()),
    store: backend(),
    telegram: flags.telegram,
    openrouter: flags.openrouter,
    warnings: warnings.length,
  });
});

on('GET', '/robots.txt', (req, res) => {
  sendText(res, 200, 'User-agent: *\nDisallow: /api/\nDisallow: /visit/\n', 'text/plain; charset=utf-8');
});

on('GET', '/favicon.ico', (req, res) => {
  res.writeHead(204);
  res.end();
});

/* ---------- server ---------- */
function securityHeaders(res) {
  res.setHeader('x-content-type-options', 'nosniff');
  res.setHeader('referrer-policy', 'strict-origin-when-cross-origin');
  res.setHeader('x-frame-options', 'SAMEORIGIN');
  res.setHeader('permissions-policy', 'geolocation=(), microphone=(), camera=()');
}

const server = http.createServer(async (req, res) => {
  securityHeaders(res);

  let url;
  try {
    url = new URL(req.url, `http://${req.headers.host || 'localhost'}`);
  } catch {
    return sendJson(res, 400, { ok: false });
  }

  const found = match(req.method, url.pathname);

  if (!found) {
    // Method mismatch still deserves a 405 if the path exists.
    const other = ['GET', 'POST'].some((m) => match(m, url.pathname));
    return sendJson(res, other ? 405 : 404, { ok: false, error: other ? 'method_not_allowed' : 'not_found' });
  }

  try {
    await found.route.handler(req, res, found.params, url);
  } catch (err) {
    const status = err.status || 500;
    if (status >= 500) console.error(`[http] ${req.method} ${url.pathname}:`, err);
    if (!res.headersSent) sendJson(res, status, { ok: false, error: 'server_error' });
  }
});

/* ---------- boot ---------- */
async function boot() {
  console.log('');
  console.log('  SWANITH // ORBIT');
  console.log(`  ${baseUrl()}`);
  console.log(`  store: ${backend()}`);
  console.log(`  telegram: ${flags.telegram ? 'on' : 'off'} · openrouter: ${flags.openrouter ? 'on' : 'off'}`);
  console.log('');

  for (const w of warnings) console.warn(`  ! ${w}`);
  if (warnings.length) console.log('');

  if (telegramConfigured()) {
    const me = await getMe();
    if (me) {
      console.log(`  bot: @${me.username}`);
      if (cfg.telegram.mode === 'webhook' && cfg.telegram.webhookUrl) {
        const result = await setWebhook(cfg.telegram.webhookUrl, cfg.telegram.webhookSecret);
        console.log(
          result.ok
            ? `  webhook registered: ${cfg.telegram.webhookUrl}`
            : `  webhook failed: ${result.description}`,
        );
      }
    }
  }

  server.listen(cfg.port, () => {
    console.log(`  listening on http://localhost:${cfg.port}`);
    console.log('');
  });

  if (cfg.telegram.mode === 'poll') await startPolling();
}

boot().catch((err) => {
  console.error('boot failed:', err);
  process.exit(1);
});

for (const signal of ['SIGINT', 'SIGTERM']) {
  process.on(signal, () => {
    console.log('\n  shutting down…');
    stopPolling();
    flush(); // never lose the last event to the write debounce
    server.close(() => process.exit(0));
    setTimeout(() => process.exit(0), 3000).unref();
  });
}
