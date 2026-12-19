/* Turns raw visit rows into the numbers and the Telegram copy.
   Kept separate from the store so both backends share one definition
   of "unique", "today" and "top source". */

import { cfg } from './config.mjs';
import { formatTime, formatDay, titleCase } from './lib/http.mjs';
import { flag, countryName } from './lib/geo.mjs';

export const PERIODS = {
  today: { label: 'Today', ms: null },
  '7d': { label: 'Last 7 days', ms: 7 * 864e5 },
  '30d': { label: 'Last 30 days', ms: 30 * 864e5 },
  all: { label: 'All time', ms: null },
};

export function periodSince(period) {
  if (period === 'today') {
    const d = new Date();
    d.setHours(0, 0, 0, 0);
    return d.toISOString();
  }
  const def = PERIODS[period];
  if (def && def.ms) return new Date(Date.now() - def.ms).toISOString();
  return null; // all time
}

function bump(map, key, visitorId) {
  if (!key) return;
  const cur = map.get(key) || { count: 0, visitors: new Set() };
  cur.count += 1;
  if (visitorId) cur.visitors.add(visitorId);
  map.set(key, cur);
}

function ranked(map, limit = 6) {
  return [...map.entries()]
    .map(([key, v]) => ({ key, count: v.count, unique: v.visitors.size }))
    .sort((a, b) => b.count - a.count)
    .slice(0, limit);
}

export function summarise(rows) {
  const uniqueAll = new Set();
  const sources = new Map();
  const devices = new Map();
  const browsers = new Map();
  const oses = new Map();
  const referrers = new Map();
  const countries = new Map();
  const cities = new Map();

  for (const r of rows) {
    if (r.visitor_id) uniqueAll.add(r.visitor_id);
    bump(sources, r.source || 'direct', r.visitor_id);
    bump(devices, r.device || 'unknown', r.visitor_id);
    bump(browsers, r.browser || 'unknown', r.visitor_id);
    bump(oses, r.os || 'unknown', r.visitor_id);
    bump(referrers, r.referrer_host || r.referrer || 'direct', r.visitor_id);
    bump(countries, r.country || 'unknown', r.visitor_id);
    if (r.city) bump(cities, `${r.city}|${r.country || ''}`, r.visitor_id);
  }

  return {
    total: rows.length,
    unique: uniqueAll.size,
    sources: ranked(sources, 20),
    devices: ranked(devices),
    browsers: ranked(browsers),
    oses: ranked(oses),
    referrers: ranked(referrers),
    countries: ranked(countries, 8),
    cities: ranked(cities, 8),
    recent: rows.slice(0, 8),
  };
}

const num = (n) => String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ',');

function listLine(items, render) {
  if (!items.length) return '  <i>none yet</i>';
  return items.map((i) => `  • ${render(i)}`).join('\n');
}

export function renderStats(summary, { period = 'all', sourceLabel = null } = {}) {
  const label = sourceLabel || PERIODS[period]?.label || 'All time';
  const now = formatDay(new Date().toISOString(), cfg.tz) + ', ' + formatTime(new Date().toISOString(), cfg.tz);

  const lines = [
    `<b>${sourceLabel ? '🔗 ' + label : '📊 ' + label}</b>`,
    `<i>${now} · ${cfg.tz}</i>`,
    '',
    `<b>${num(summary.total)}</b> visits · <b>${num(summary.unique)}</b> unique visitors`,
    '',
  ];

  if (!sourceLabel) {
    lines.push('<b>By source</b>');
    lines.push(
      listLine(summary.sources.slice(0, 8), (s) => {
        const camp = s.key;
        return `<code>${camp}</code> — ${num(s.count)} visits · ${num(s.unique)} unique`;
      }),
    );
    lines.push('');
  }

  lines.push('<b>Devices</b>');
  lines.push(
    listLine(summary.devices.slice(0, 4), (d) => `${titleCase(d.key)} ${num(d.count)}`),
  );
  lines.push('');

  if (summary.referrers.length) {
    lines.push('<b>Referrers</b>');
    lines.push(
      listLine(summary.referrers.slice(0, 5), (r) =>
        r.key === 'direct' ? `Direct ${num(r.count)}` : `${r.key} ${num(r.count)}`,
      ),
    );
    lines.push('');
  }

  if (summary.countries.length && summary.countries[0].key !== 'unknown') {
    lines.push('<b>Locations</b>');
    lines.push(
      listLine(summary.countries.slice(0, 5), (c) =>
        `${flag(c.key)} ${countryName(c.key)} ${num(c.count)}`,
      ),
    );
  }

  return lines.join('\n');
}

export function renderRecent(rows) {
  if (!rows.length) return '<b>Recent visits</b>\n\n<i>Nothing yet.</i>';

  const lines = ['<b>Recent visits</b>', ''];
  for (const r of rows) {
    const where = [r.city, countryName(r.country)].filter(Boolean).join(', ') || 'Unknown';
    lines.push(
      `<b>${formatTime(r.created_at, cfg.tz)}</b> · <code>${r.source || 'direct'}</code>\n` +
        `  ${flag(r.country)} ${where} · ${r.device || '?'} · ${r.browser || '?'}` +
        (r.referrer_host && r.referrer_host !== 'direct' ? `\n  from ${r.referrer_host}` : ''),
    );
  }
  return lines.join('\n');
}

export function renderVisitAlert({ visit, newVisitor, campaign }) {
  const where = [visit.city, countryName(visit.country)].filter(Boolean).join(', ') || 'Unknown location';
  const source = campaign?.label || visit.source || 'direct';

  return [
    `${newVisitor ? '🟢 <b>New visitor</b>' : '🔵 <b>Returning visitor</b>'}`,
    `<b>${source}</b> · <code>${visit.source}</code>`,
    '',
    `📍 ${flag(visit.country)} ${where}`,
    `🖥 ${visit.device || '?'} · ${visit.os || '?'} · ${visit.browser || '?'}`,
    `↩ ${visit.referrer_host || 'direct'}`,
    `🕒 ${formatTime(visit.created_at, cfg.tz)}`,
  ].join('\n');
}

export function renderSources(campaigns, summary) {
  if (!campaigns.length) {
    return '<b>No campaigns yet</b>\n\nCreate one with <code>/new microsoft</code> — you get a link back instantly.';
  }
  const counts = new Map(summary.sources.map((s) => [s.key, s]));
  const lines = ['<b>Campaigns</b>', ''];

  for (const c of campaigns) {
    const s = counts.get(c.slug) || { count: 0, unique: 0 };
    lines.push(
      `${c.muted ? '🔇' : '🔗'} <code>${c.slug}</code>${c.label ? ` — ${c.label}` : ''}\n` +
        `  ${num(s.count)} visits · ${num(s.unique)} unique`,
    );
  }
  lines.push('');
  lines.push('<i>/link &lt;slug&gt; to copy a URL · /source &lt;slug&gt; for detail</i>');
  return lines.join('\n');
}
