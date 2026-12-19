/* ============================================================
   OpenRouter client.

   Returns { text, mode } where mode is 'ai' (model answered) or
   'fallback' (grounded deterministic answer). The caller never has
   to branch on failure — there is always something to say.
   ============================================================ */

import { cfg } from './config.mjs';
import { buildPrompt, retrieve, fallbackAnswer } from './knowledge.mjs';

const ENDPOINT = 'https://openrouter.ai/api/v1/chat/completions';

/** Strip the markdown habits models reach for in a plain-text widget. */
function clean(text) {
  return String(text || '')
    .replace(/```[\s\S]*?```/g, '')
    .replace(/\*\*(.+?)\*\*/g, '$1')
    .replace(/__(.+?)__/g, '$1')
    .replace(/^#{1,6}\s+/gm, '')
    .replace(/^\s*[-*•]\s+/gm, '')
    .replace(/\[([^\]]+)\]\(([^)]+)\)/g, '$1')
    .replace(/`{1,3}/g, '')
    .replace(/\n{3,}/g, '\n\n')
    .replace(/[ \t]{2,}/g, ' ')
    .trim()
    .slice(0, 900);
}

function toChatHistory(history) {
  const out = [];
  for (const m of history || []) {
    const role = m.role === 'visitor' ? 'user' : m.role === 'bot' ? 'assistant' : 'assistant';
    if (!m.text) continue;
    // Skip the current question: it is appended explicitly below.
    if (m.role === 'visitor' && m === history[history.length - 1]) continue;
    out.push({ role, content: String(m.text).slice(0, 1000) });
  }
  // Keep it small and alternating-ish; models do better with recent context.
  return out.slice(-10);
}

async function callOpenRouter({ question, history, retrieved }) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), cfg.openrouter.timeoutMs);

  try {
    const res = await fetch(ENDPOINT, {
      method: 'POST',
      signal: controller.signal,
      headers: {
        authorization: `Bearer ${cfg.openrouter.key}`,
        'content-type': 'application/json',
        'HTTP-Referer': cfg.publicUrl || 'http://localhost',
        'X-Title': 'Swanith Portfolio — PIP',
      },
      body: JSON.stringify({
        model: cfg.openrouter.model,
        temperature: 0.35,
        max_tokens: 320,
        messages: [
          { role: 'system', content: buildPrompt({ chunks: retrieved.map((r) => r.chunk) }) },
          ...toChatHistory(history),
          { role: 'user', content: String(question).slice(0, 1500) },
        ],
      }),
    });

    if (!res.ok) {
      const detail = await res.text().catch(() => '');
      throw new Error(`openrouter ${res.status}: ${detail.slice(0, 200)}`);
    }

    const data = await res.json();
    const text = clean(data?.choices?.[0]?.message?.content);
    if (!text) throw new Error('openrouter returned an empty message');
    return text;
  } finally {
    clearTimeout(timer);
  }
}

/**
 * @returns {Promise<{text: string, mode: 'ai'|'fallback', reason?: string}>}
 */
export async function answer({ question, history = [] }) {
  const retrieved = retrieve(question, 3);

  if (!cfg.openrouter.key) {
    return {
      text: fallbackAnswer(question, { retrieved }),
      mode: 'fallback',
      reason: 'no-api-key',
    };
  }

  try {
    const text = await callOpenRouter({ question, history, retrieved });
    return { text, mode: 'ai' };
  } catch (err) {
    console.warn('[llm] falling back:', err.message);
    return {
      text: fallbackAnswer(question, { retrieved }),
      mode: 'fallback',
      reason: err.message,
    };
  }
}
