/* Serves index.html, optionally with a signed one-shot visit token
   injected into the head. The token is what lets /api/visit/confirm
   distinguish "a browser rendered this page" from "a bot hit the URL". */

import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { ROOT, cfg } from './config.mjs';
import { signToken } from './lib/sign.mjs';

const FILE = path.join(ROOT, 'index.html');
let cache = { mtime: 0, html: '' };

function template() {
  const stat = fs.statSync(FILE);
  if (stat.mtimeMs !== cache.mtime) {
    cache = { mtime: stat.mtimeMs, html: fs.readFileSync(FILE, 'utf8') };
  }
  return cache.html;
}

export function renderPage({ source = null } = {}) {
  let html = template();

  if (source) {
    const token = signToken(
      { s: source, n: crypto.randomUUID() },
      cfg.visit.secret,
      cfg.visit.tokenTtlMs,
    );
    const payload = JSON.stringify({
      source,
      token,
      minDwellMs: cfg.visit.minDwellMs,
    });
    html = html.replace('<!--ORBIT_VISIT-->', `<script>window.__ORBIT_VISIT__=${payload};</script>`);
  } else {
    html = html.replace('<!--ORBIT_VISIT-->', '');
  }

  return html;
}
