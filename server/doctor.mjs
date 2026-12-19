/* Pre-flight check. Run `npm run doctor` after filling .env to see exactly
   which integrations are live and which tables are missing. */

import { cfg, flags, warnings, baseUrl } from './config.mjs';

const line = (ok, label, detail = '') =>
  `  ${ok === true ? '✅' : ok === false ? '❌' : '⚪'} ${label}${detail ? ` — ${detail}` : ''}`;

async function checkTelegram() {
  if (!cfg.telegram.token) return [line(false, 'Telegram', 'TELEGRAM_BOT_TOKEN empty')];

  const out = [];
  try {
    const res = await fetch(`https://api.telegram.org/bot${cfg.telegram.token}/getMe`);
    const data = await res.json();
    if (!data.ok) return [line(false, 'Telegram token', data.description || 'rejected')];
    out.push(line(true, 'Telegram bot', `@${data.result.username}`));

    if (!cfg.telegram.ownerId) out.push(line(false, 'Owner id', 'TELEGRAM_OWNER_ID empty — commands ignored'));
    else out.push(line(true, 'Owner id', cfg.telegram.ownerId));

    const info = await (await fetch(`https://api.telegram.org/bot${cfg.telegram.token}/getWebhookInfo`)).json();
    const url = info?.result?.url;
    out.push(
      line(true, 'Mode', cfg.telegram.mode === 'poll' ? `long polling${url ? ' (webhook also set)' : ''}` : `webhook → ${url || 'not set'}`),
    );
    return out;
  } catch (err) {
    return [line(false, 'Telegram', err.message)];
  }
}

const TABLES = [
  'campaigns',
  'visitors',
  'visitor_sources',
  'visits',
  'chat_sessions',
  'chat_messages',
];

async function checkSupabase() {
  if (!flags.supabase) return [line(false, 'Supabase', 'not configured — using local store')];

  const out = [];
  try {
    const res = await fetch(`${cfg.supabase.url}/rest/v1/campaigns?select=slug&limit=1`, {
      headers: { apikey: cfg.supabase.key, authorization: `Bearer ${cfg.supabase.key}` },
    });

    if (res.status === 401 || res.status === 403) {
      return [line(false, 'Supabase key', 'service_role key rejected')];
    }
    out.push(line(true, 'Supabase', cfg.supabase.url.replace(/^https?:\/\//, '')));

    const missing = [];
    for (const table of TABLES) {
      const r = await fetch(`${cfg.supabase.url}/rest/v1/${table}?select=*&limit=1`, {
        headers: { apikey: cfg.supabase.key, authorization: `Bearer ${cfg.supabase.key}` },
      });
      if (r.status === 404) missing.push(table);
    }
    out.push(
      missing.length
        ? line(false, 'Tables', `missing: ${missing.join(', ')} — run db/schema.sql`)
        : line(true, 'Tables', `all ${TABLES.length} present`),
    );

    const policies = await fetch(`${cfg.supabase.url}/rest/v1/visits?select=id&limit=1`, {
      headers: { apikey: cfg.supabase.key, authorization: `Bearer ${cfg.supabase.key}` },
    });
    out.push(line(true, 'RLS probe', policies.ok ? 'service_role can read' : 'check policies'));
    return out;
  } catch (err) {
    return [line(false, 'Supabase', err.message)];
  }
}

async function checkOpenRouter() {
  if (!cfg.openrouter.key) return [line(false, 'OpenRouter', 'no key — local knowledge-base answers only')];

  try {
    const res = await fetch('https://openrouter.ai/api/v1/key', {
      headers: { authorization: `Bearer ${cfg.openrouter.key}` },
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) return [line(false, 'OpenRouter key', data?.error?.message || `HTTP ${res.status}`)];

    const usage = data?.data?.usage;
    return [
      line(true, 'OpenRouter key', usage != null ? `$${Number(usage).toFixed(3)} used` : 'valid'),
      line(true, 'Model', cfg.openrouter.model),
    ];
  } catch (err) {
    return [line(false, 'OpenRouter', err.message)];
  }
}

console.log('\n  SWANITH // ORBIT — doctor\n');
console.log(line(true, 'Node', process.version));
console.log(line(true, 'Public URL', baseUrl()));
console.log(line(true, 'Store', flags.supabase ? 'supabase' : 'local JSON (.data/store.json)'));
console.log(line(true, 'Chat cap', `${cfg.chat.maxExchanges} messages, AI ${cfg.chat.aiAutoReply ? 'on' : 'off'}`));
console.log('');

for (const group of [await checkTelegram(), await checkSupabase(), await checkOpenRouter()]) {
  for (const l of group) console.log(l);
}

if (warnings.length) {
  console.log('\n  Warnings');
  for (const w of warnings) console.log(`  ! ${w}`);
}
console.log('');
