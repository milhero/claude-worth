/** What `statusline.py --live` answers: finished words and numbers to draw. */
export type Gauge = {
  id: string
  label: string
  percent: number
  level: 'ok' | 'warn' | 'crit'
  reset: string
}

export type View = {
  plan: string | null
  gauges: Gauge[]
  today: {
    label: string
    total: string
    projects: { name: string; usd: string; share: number }[]
  } | null
  agents: string
  wake: { at: number; text: string; isLimit: boolean } | null
  keep_going: boolean
  /** For how many hours of a pause the prompt cache is kept warm; 0 is off. */
  keep_warm: number
  card_age: number | null
  words: Record<string, string>
}

declare module 'claude-code' {
  interface PluginState {
    worth: { view: Shaped<View | null>; warmed: Shaped<string> }
  }
}
