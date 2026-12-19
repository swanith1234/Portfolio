/* ============================================================
   Visit tracking.

   A visit only counts if the browser that loaded /visit/<slug> came
   back with the signed token we handed it, after dwelling long
   enough to be a human. Link previews and scrapers do neither.
   ============================================================ */

import { cfg, slugify, campaignUrl } from '../config.mjs';
import * as store from '../store.mjs';
import { readJson, sendJson, looksLikeBot, clientIp, hashIp } from '../lib/http.mjs';
import { verifyToken, createNonceStore } from '../lib/sign.mjs';
import { parseUA } from '../lib/ua.mjs';
import { geoFromHeaders } from '../lib/geo.mjs';
import { allow } from '../lib/ratelimit.mjs';
import { renderPage } from '../page.mjs';
import { renderVisitAlert } from '../analytics.mjs';
import { notify } from '../telegram.mjs';

const nonces = createNonceStore(cfg.visit.tokenTtlMs);

const VISITOR_ID = /^[A-Za-z0-9_-]{8,64}$/;

export function serveVisit(req, res, params) {
  const slug = slugify(params.slug);
  if (!slug) {
    sendJson(res, 404, { error: 'not_found' });
    return;
  }

  // A shared link may be opened before the owner ever created it.
  store.ensureCampaign(slug).catch((err) => console.warn('[visit] campaign:', err.message));

  res.writeHead(200, {
    'content-type': 'text/html; charset=utf-8',
    'cache-control': 'no-cache',
  });
  res.end(renderPage({ source: slug }));
}

export function serveHome(req, res) {
  res.writeHead(200, { 'content-type': 'text/html; charset=utf-8', 'cache-control': 'no-cache' });
  res.end(renderPage());
}

export async function confirmVisit(req, res) {
  let body;
  try {
    body = await readJson(req);
  } catch {
    return sendJson(res, 400, { ok: false, error: 'bad_body' });
  }

  const { token, visitorId } = body || {};
  if (!token || !visitorId || !VISITOR_ID.test(visitorId)) {
    return sendJson(res, 400, { ok: false, error: 'bad_request' });
  }

  const payload = verifyToken(token, cfg.visit.secret);
  if (!payload || !payload.s) {
    return sendJson(res, 403, { ok: false, error: 'bad_token' });
  }
  if (!nonces.claim(payload.n)) {
    return sendJson(res, 409, { ok: false, error: 'replayed' });
  }

  const ua = String(req.headers['user-agent'] || '');
  if (looksLikeBot(req, ua)) {
    // 200 with ok:false — do not teach scrapers what tripped them.
    return sendJson(res, 200, { ok: false, ignored: 'bot' });
  }

  const ip = clientIp(req);
  const limit = allow(`visit:${hashIp(ip, cfg.visit.secret) || 'anon'}`, 30, 60_000);
  if (!limit.ok) return sendJson(res, 429, { ok: false, error: 'rate_limited' });

  const source = slugify(payload.s) || 'direct';
  const campaign = await store.getCampaign(source);

  const visitor = await store.getVisitor(visitorId);
  if (visitor?.blocked) return sendJson(res, 200, { ok: true, ignored: 'blocked' });

  const geo = geoFromHeaders(req.headers);
  const parsed = parseUA(ua);

  const result = await store.recordVisit({
    visitorId,
    source,
    path: '/',
    referrerHost: referrerHost(req.headers.referer || req.headers.referrer),
    country: geo.country,
    city: geo.city,
    region: geo.region,
    device: parsed.device,
    browser: parsed.browser,
    os: parsed.os,
    userAgent: ua,
    ipHash: hashIp(ip, cfg.visit.secret),
  });

  // One alert per visitor per source, ever — not one per refresh.
  if (!campaign?.muted && result.newVisitorSource) {
    notify(
      renderVisitAlert({
        visit: result.visit,
        newVisitor: result.newVisitor,
        campaign,
      }),
      [
        [
          { text: 'Campaign stats', callback_data: 'st:all' },
          { text: 'All sources', callback_data: 'src:list' },
        ],
        [
          {
            text: result.newVisitor ? 'Block visitor' : 'Mute source',
            callback_data: result.newVisitor ? `block:${visitorId}` : `mute:${source}`,
          },
        ],
      ],
    ).catch((err) => console.warn('[visit] notify failed:', err.message));
  }

  return sendJson(res, 200, {
    ok: true,
    unique: result.newVisitorSource,
    source,
    url: campaignUrl(source),
  });
}

function referrerHost(ref) {
  if (!ref) return 'direct';
  try {
    const u = new URL(ref);
    // Same-site navigations are direct traffic, not a referrer.
    if (u.hostname === 'localhost' || u.hostname === '127.0.0.1') return 'direct';
    return u.hostname.replace(/^www\./, '');
  } catch {
    return 'direct';
  }
}
