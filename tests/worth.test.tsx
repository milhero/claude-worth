// The mod: what it draws, what it asks, and going on when the time has come.
// Run with: claude plugin test .
import { expect, mock, test } from 'claude-code/testing'
import type { On } from 'claude-code'

const BAND = {
  plugin: 'worth',
  component: 'AbovePrompt',
  props: {
    hasSurvey: false,
    isCollapsed: false,
    isWorking: false,
    maxRows: 20,
    bodyColumns: 120,
    scroll: { offset: 0, bodyRows: 19 },
    view: {},
  },
} as const

const PANE = {
  plugin: 'worth',
  component: 'Pane',
  requestId: 'worth',
  props: {
    title: 'Claude Worth',
    isFocused: false,
    bodyColumns: 50,
    placement: 'dock',
    scroll: { offset: 0, bodyRows: 40 },
    view: {},
  },
} as const

const DRAWN = {
  plan: 'Ultra',
  gauges: [
    { id: 'weekly_all', label: 'Woche', percent: 8, level: 'ok', reset: 'neu morgen 07:00' },
    { id: 'weekly_scoped:Fable', label: 'Fable', percent: 84, level: 'crit', reset: 'neu morgen 07:00' },
  ],
  today: { label: 'heute', total: '41 $', projects: [{ name: 'aurora', usd: '41,00 $', share: 100 }] },
  agents: '3 Agenten arbeiten',
  wake: null as null | { at: number; text: string; isLimit: boolean },
  keep_going: false,
  card_age: 0,
  words: { details: 'Einzelheiten', turn_on: 'Einschalten', turn_off: 'Ausschalten', cancel: 'Abbrechen' },
}

/** The engine beneath the mod; Python answers by `reply`. */
function world(on: On, reply: (question: Record<string, unknown>) => object | null) {
  const asked: Record<string, unknown>[] = []
  const folders: unknown[] = []
  const submitted: string[] = []
  const clock = mock.clock(on, { now: 1_000_000 })
  mock.env(on, { HOME: '/home/ada' })
  on('fs.read', () => ({ value: '{"python": "/opt/python"}' }) as never)
  on('process.run', ($, e) => {
    const { init, ...flat } = e as { init?: { stdin?: string; cwd?: string } }
    const run = init ?? (flat as { stdin?: string; cwd?: string })
    folders.push(run.cwd)
    const question = JSON.parse(String(run.stdin))
    asked.push(question)
    const answer = reply(question)

    return {
      value: {
        exitCode: answer ? 0 : 1,
        stdout: JSON.stringify(answer),
        stderr: '',
        isStdoutTruncated: false,
        isStderrTruncated: false,
      },
    } as never
  })
  on('session.id', () => ({ value: 's1' }) as never)
  on('session.cwd', () => ({ value: '/work' }) as never)
  on('session.root', () => ({ value: '/work' }) as never)
  on('session.info', () => ({ value: { transcriptPath: '/t.jsonl' } }) as never)
  on('session.usage', () => ({ value: { rateLimits: [], cost: { usd: 2.5 } } }) as never)
  on('agent.list', () => ({ value: [{ status: 'running' }, { status: 'completed' }] }) as never)
  on('tool.call', () => ({ result: {}, text: '{"plan": {"status": "ok"}}' }) as never)
  on('command.register', () => ({ value: undefined }) as never)
  on('session.start', ($, e) => ({ cwd: e.cwd }))
  on('ui.open', () => ({ value: { isPlaced: true } }) as never)
  on('prompt.submit', ($, e) => {
    submitted.push(e.text)

    return { text: e.text } as never
  })

  return { asked, folders, submitted, clock }
}

const START = { cwd: '/work', surface: 'desktop', isInteractive: true } as const

test('one quiet line in the app, none in the terminal', async ($, on) => {
  const { clock, asked } = world(on, () => DRAWN)
  await $.session.start(START)
  await clock.advance(1_500)

  expect(asked[0]?.cost).toBe(2.5)
  expect(asked[0]?.agents).toBe(1)
  expect(asked[0]?.usage).toEqual({ plan: { status: 'ok' } })

  for (const surface of ['desktop', 'vscode', 'mobile'] as const) {
    const ui = await $.ui.mount({ ...BAND, surface })
    expect(await ui.find({ type: 'Text', text: /Ultra/ })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: /84 %/ })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: /41 \$ heute/ })).toBeDefined()
    await ui.unmount()
  }
  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  expect(await ui.find({ type: 'Text', text: /Ultra/ })).toBeUndefined()
  await ui.unmount()
})

test('Python never starts in the folder of the project', async ($, on) => {
  const { clock, folders } = world(on, () => DRAWN)
  await $.session.start(START)
  await clock.advance(1_500)
  expect(folders.length > 0).toBe(true)
  expect(folders.every(one => typeof one === 'string' && one !== '' && one !== '/work')).toBe(true)
})

test('without Python nothing is drawn and nothing breaks', async ($, on) => {
  const { clock } = world(on, () => null)
  await $.session.start(START)
  await clock.advance(61_000)
  const ui = await $.ui.mount({ ...BAND, surface: 'desktop' })
  expect(await ui.find({ key: 'details' })).toBeUndefined()
  await ui.unmount()
})

test('the pane shows the projects and switches going on', async ($, on) => {
  const { clock, asked } = world(on, q => ({ ...DRAWN, keep_going: q.ask === 'keep_going' }))
  await $.session.start(START)
  await clock.advance(1_500)
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect(await ui.find({ type: 'Text', text: /aurora/ })).toBeDefined()
  await ui.press({ key: 'continue' })
  expect(asked.at(-1)?.ask).toBe('keep_going')
  expect(asked.at(-1)?.args).toBe('on')
  expect((await ui.find({ key: 'continue' }))?.text).toBe('Ausschalten')
  await ui.unmount()
})

test('a booked time is handed in once, when it has come', async ($, on) => {
  const at = 1_000_000 + 180_000
  let isTaken = false
  const { clock, submitted, asked } = world(on, q => {
    if (q.ask === 'take') {
      isTaken = true

      return { ...DRAWN, go_on: 'Mach weiter' }
    }

    return { ...DRAWN, wake: isTaken ? null : { at, text: 'weiter heute 17:03', isLimit: false } }
  })
  await $.session.start(START)
  const said = await $.command.run({ command: 'worth', args: 'wake 3 min' } as never)
  expect(asked.at(-1)?.args).toBe('3 min')
  expect(said).toBeDefined()
  await clock.advance(170_000)
  expect(submitted).toEqual([])
  await clock.advance(20_000)
  expect(submitted).toEqual(['Mach weiter'])
  await clock.advance(300_000)
  expect(submitted).toEqual(['Mach weiter'])
})

test('a limit is reported with a fresh card, other errors are not', async ($, on) => {
  const { clock, asked } = world(on, () => DRAWN)
  on('classic.StopFailure', () => ({}) as never)
  await $.session.start(START)
  await clock.advance(1_500)
  await $.classic.StopFailure({ error: 'server_error' } as never)
  expect(asked.some(q => q.ask === 'limit')).toBe(false)
  await $.classic.StopFailure({ error: 'rate_limit' } as never)
  expect(asked.at(-1)?.ask).toBe('limit')
  expect(asked.at(-1)?.usage).toEqual({ plan: { status: 'ok' } })
})
