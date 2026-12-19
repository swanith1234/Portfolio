/* Request/response helpers on top of node:http. */

import crypto from 'node:crypto';

const MAX_BODY = 64 * 1024;

export function sendJson(res, status, obj) {
  const body = JSON.stringify(obj);
  res.writeHead(status, {
    'content-type': 'application/json; charset=utf-8',
    'cache-control': 'no-store',
    'content-length': Buffer.byteLength(body),
  });
  res.end(body);
}

export function sendText(res, status, text, type = 'text/plain; charset=utf-8') {
  res.writeHead(status, {
    'content-type': type,
    'cache-control': 'no-store',
    'content-length': Buffer.byteLength(text),
  });
  res.end(text);
}

export function sendHtml(res, html) {
  res.writeHead(200, {
    'content-type': 'text/html; charset=utf-8',
    'cache-control': 'no-cache',
    'content-length': Buffer.byteLength(html),
  });
  res.end(html);
}

export function redirect(res, location, status = 302) {
  res.writeHead(status, { location, 'cache-control': 'no-store' });
  res.end();
}

export function readJson(req) {
  return new Promise((resolve, reject) => {
    let size = 0;
    const chunks = [];
    req.on('data', (chunk) => {
      size += chunk.length;
      if (size > MAX_BODY) {
        reject(Object.assign(new Error('body too large'), { status: 413 }));
        req.destroy();
        return;
      }
      chunks.push(chunk);
    });
    req.on('end', () => {
      if (!chunks.length) return resolve({});
      try {
        resolve(JSON.parse(Buffer.concat(chunks).toString('utf8')));
      } catch {
        reject(Object.assign(new Error('invalid json'), { status: 400 }));
      }
    });
    req.on('error', reject);
  });
}

export function clientIp(req) {
  const fwd = String(req.headers['x-forwarded-for'] || '').split(',')[0].trim();
  const raw =
    req.headers['cf-connecting-ip'] ||
    req.headers['x-real-ip'] ||
    fwd ||
    req.socket?.remoteAddress ||
    '';
  return String(raw).replace(/^::ffff:/, '');
}

/** Salted, truncated hash. We never persist a raw IP address. */
export function hashIp(ip, salt) {
  if (!ip) return null;
  return crypto.createHash('sha256').update(`${ip}|${salt}`).digest('hex').slice(0, 32);
}

const BOT_UA =
  /bot|crawler|spider|crawl|slurp|preview|fetch|monitor|headless|phantom|puppeteer|playwright|selenium|lighthouse|pagespeed|curl|wget|python-requests|axios|node-fetch|go-http|java\/|okhttp|facebookexternalhit|whatsapp|telegrambot|slackbot|discordbot|twitterbot|linkedinbot|embedly|pinterest|redditbot|bingbot|googlebot|yandex|baidu|duckduck|semrush|ahrefs|uptime|pingdom|datadog|betteruptime|vercel-screenshot/i;

export function looksLikeBot(req, ua) {
  const agent = ua || String(req.headers['user-agent'] || '');
  if (!agent) return true;
  if (BOT_UA.test(agent)) return true;

  // Link previews and prefetchers announce themselves in headers.
  const purpose = String(
    req.headers['sec-purpose'] || req.headers['purpose'] || req.headers['x-purpose'] || '',
  ).toLowerCase();
  if (/prefetch|preview|prerender/.test(purpose)) return true;

  // Note: we deliberately do NOT test Sec-Fetch-Mode here. A verified visit is
  // posted with sendBeacon, which legitimately sends "no-cors". The signed token
  // plus the user-agent check are what actually distinguish a browser from a bot.

  return false;
}

export function nowIso() {
  return new Date().toISOString();
}

export function formatTime(iso, tz) {
  try {
    return new Intl.DateTimeFormat('en-GB', {
      timeZone: tz,
      day: '2-digit',
      month: 'short',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    }).format(new Date(iso));
  } catch {
    return iso;
  }
}

export function formatDay(iso, tz) {
  try {
    return new Intl.DateTimeFormat('en-GB', {
      timeZone: tz,
      weekday: 'short',
      day: '2-digit',
      month: 'short',
    }).format(new Date(iso));
  } catch {
    return iso;
  }
}

export function titleCase(s) {
  return String(s || '')
    .replace(/[-_]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .replace(/\b\w/g, (c) => c.toUpperCase());
}
