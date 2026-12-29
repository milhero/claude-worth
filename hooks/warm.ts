// Keeping the prompt cache warm through a pause: shortly before it runs out, a
// tiny side request reads it once more. Nothing of it reaches the conversation.
import type { EngineInterface, SessionPromptCache } from 'claude-code'

const MINUTE = 60_000
const LIFE = { '1h': 60 * MINUTE, '5m': 5 * MINUTE }
// How long before the end the request goes out. It is looked at once a minute.
const AHEAD = { '1h': 8 * MINUTE, '5m': 1.5 * MINUTE }
// Reading costs at most a tenth of the input price (newer models less), writing
// again twice as much for an hour and 1.25 times for five minutes. Past these
// counts, upkeep has cost up to half of what writing again would, and a pause
// that long rarely ends soon.
const MOST = { '1h': 10, '5m': 6 }
// A short conversation is written again for next to nothing.
const WORTH_IT = 50_000
// So close to a limit, what is left belongs to the work.
const FULL = 90

const PROMPT =
  'Automatic request that keeps the prompt cache alive during a pause. ' +
  'Answer at once, without thinking it over, with just: ok'

export type Pause = {
  /** When the session last worked, and the model it ran on. */
  since: number
  model: string
  /** Requests sent since then, and until when the last of them keeps the cache. */
  sent: number
  warmUntil: number
  /** A request found the cache cold or failed: wait for the next turn. */
  isOver: boolean
}

export const begun = (since: number, model: string): Pause => ({
  since,
  model,
  sent: 0,
  warmUntil: 0,
  isOver: false,
})

/** Whether the cache runs out soon and is worth keeping. */
export function isDue(
  pause: Pause,
  cache: SessionPromptCache | undefined,
  now: number,
  hours: number,
  fullest: number,
): boolean {
  if (!cache || pause.isOver || pause.sent >= MOST[cache.ttl] || fullest >= FULL) {
    return false
  }
  const left = Math.max(cache.expiresAt ?? 0, pause.warmUntil) - now

  return (
    now - pause.since < hours * 60 * MINUTE &&
    // No size is known right after a compaction: there is nothing to keep then.
    (cache.recacheTokens ?? 0) >= WORTH_IT &&
    left > 0 &&
    left <= AHEAD[cache.ttl]
  )
}

/** Reads the cache once if it is time. True when that kept it. */
export async function keepWarm(
  $: EngineInterface,
  pause: Pause,
  hours: number,
  fullest: number,
): Promise<boolean> {
  const [{ promptCache }, now, model] = await Promise.all([
    $.session.usage(),
    $.clock.now(),
    $.session.model(),
  ])
  // Another model has a cache of its own; this request would only fill it.
  if (!promptCache || model !== pause.model || !isDue(pause, promptCache, now, hours, fullest)) {
    return false
  }
  pause.sent += 1
  const reply = await $.model.fork({ prompt: PROMPT })
  if (
    !reply.isAnswered ||
    reply.usage.cache_read_input_tokens <= reply.usage.cache_creation_input_tokens
  ) {
    pause.isOver = true

    return false
  }
  pause.warmUntil = now + LIFE[promptCache.ttl]

  return true
}
