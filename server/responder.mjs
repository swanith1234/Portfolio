/* One place that turns a visitor turn into a reply, so the web route and
   the Telegram "let AI answer" button behave identically.

   First writer wins: replyToTurn() returns null if a reply already exists,
   which is how "only one response is ever shown" is enforced. */

import * as store from './store.mjs';
import { answer } from './llm.mjs';

export async function answerTurn(turnId, session, { onReply } = {}) {
  const turn = await store.getMessage(turnId);
  if (!turn) return null;
  if (turn.held) return null; // owner took it

  const history = await store.historyForLLM(session.id);
  const result = await answer({ question: turn.text, history });

  const stored = await store.replyToTurn({
    sessionId: session.id,
    replyTo: turn.id,
    role: 'ai',
    text: result.text,
  });

  // Lost the race to a human — the human answer is the one that shows.
  if (!stored) return null;

  if (onReply) {
    try {
      await onReply(stored, result);
    } catch (err) {
      console.warn('[responder] onReply failed:', err.message);
    }
  }

  return { message: stored, ...result };
}

export function holdTurn(turnId) {
  return store.setMessageHeld(turnId, true);
}

export function releaseTurn(turnId) {
  return store.setMessageHeld(turnId, false);
}
