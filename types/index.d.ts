/** What `statusline.py --live` answers: finished words and numbers to draw. */
export type Gauge = {
  id: string
  /** Short for the line, in full for the pane. */
  label: string
  title: string
  percent: number
  level: 'ok' | 'warn' | 'crit'
  /** Whether it limits the model of this session. */
  applies: boolean
  reset: string
  /** What even use of the window would have reached by now, in percent. */
  pace: number | null
  pace_text: string
}

/** What the line can show besides the plan. */
export type Part = 'limits' | 'project' | 'today' | 'context'

export type View = {
  plan: string | null
  gauges: Gauge[]
  today: {
    label: string
    total: string
    projects: { name: string; usd: string; share: number }[]
  } | null
  /** The project worked on: rounded for the line, and to the cent for the pane. */
  project: { name: string; label: string; usd: string; total: string } | null
  context: { label: string; percent: number; level: Gauge['level'] } | null
  show: Record<Part, boolean>
  agents: string
  wake: { at: number; text: string; isLimit: boolean } | null
  /**
   * The limit stopped this session, and nobody has said yet that it is to go on.
   * isFree: the limit has reset meanwhile. isWaiting: Claude Code in a terminal
   * goes on by itself after this reset.
   */
  offer: { text: string; button: string; isFree: boolean; isWaiting: boolean } | null
  /** It works because its booked time came. */
  resumed: boolean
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
