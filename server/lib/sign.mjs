/* Signed, expiring tokens. Used so a visit only counts if the page it was
   served from asked for it. Format: base64url(payload).base64url(hmac) */

import crypto from 'node:crypto';

const b64 = (buf) => Buffer.from(buf).toString('base64url');

function mac(payload, secret) {
  return crypto.createHmac('sha256', secret).update(payload).digest();
}

export function signToken(payload, secret, ttlMs) {
  const body = { ...payload, e: Date.now() + ttlMs };
  const encoded = b64(JSON.stringify(body));
  return `${encoded}.${b64(mac(encoded, secret))}`;
}

export function verifyToken(token, secret) {
  if (typeof token !== 'string' || token.length > 512) return null;
  const dot = token.lastIndexOf('.');
  if (dot < 1) return null;

  const encoded = token.slice(0, dot);
  const given = Buffer.from(token.slice(dot + 1), 'base64url');
  const expected = mac(encoded, secret);
  if (given.length !== expected.length) return null;
  if (!crypto.timingSafeEqual(given, expected)) return null;

  let body;
  try {
    body = JSON.parse(Buffer.from(encoded, 'base64url').toString('utf8'));
  } catch {
    return null;
  }
  if (!body || typeof body.e !== 'number' || Date.now() > body.e) return null;
  return body;
}

/** Single-use nonces so a captured token cannot be replayed. */
export function createNonceStore(ttlMs) {
  const seen = new Map();

  setInterval(() => {
    const now = Date.now();
    for (const [key, exp] of seen) if (exp < now) seen.delete(key);
  }, Math.min(ttlMs, 60_000)).unref?.();

  return {
    claim(nonce) {
      if (!nonce || seen.has(nonce)) return false;
      seen.set(nonce, Date.now() + ttlMs);
      return true;
    },
  };
}
