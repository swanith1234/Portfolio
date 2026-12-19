/* Fixed-window rate limiting. In-process, which is correct for a single
   instance and honest about it — swap for Redis if you ever run a fleet. */

const buckets = new Map();

setInterval(() => {
  const now = Date.now();
  for (const [key, b] of buckets) if (b.reset < now) buckets.delete(key);
}, 60_000).unref?.();

export function allow(key, max, windowMs) {
  const now = Date.now();
  let b = buckets.get(key);
  if (!b || b.reset < now) {
    b = { count: 0, reset: now + windowMs };
    buckets.set(key, b);
  }
  b.count += 1;
  return { ok: b.count <= max, remaining: Math.max(0, max - b.count), resetIn: b.reset - now };
}
