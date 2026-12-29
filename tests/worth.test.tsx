// The mod: what it draws, what it asks, and going on when the time has come.
// Run with: claude plugin test .
import { expect, mock, test } from 'claude-code/testing'
import type { On } from 'claude-code'
import type { TestBody } from 'claude-code/testing'

import { begun, isDue } from '../hooks/warm'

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
    { id: 'weekly_all', label: 'Woche', title: 'Woche', percent: 8, level: 'ok', applies: true, reset: 'neu ab morgen 07:00', pace: 92, pace_text: '92 % der Zeit vorbei' },
    { id: 'weekly_scoped:Fable', label: 'Fable', title: 'Woche, nur Fable', percent: 84, level: 'crit', applies: true, reset: '', pace: null, pace_text: '' },
  ],
  today: { label: 'heute', total: '41 $', projects: [{ name: 'aurora', usd: '41,00 $', share: 100 }] },
  project: { name: 'aurora', label: 'aurora, bisher insgesamt', usd: '512 $', total: '512,40 $' },
  context: { label: 'Kontext', percent: 56, level: 'warn' },
  show: { limits: true, project: true, today: true, context: false },
  agents: '3 Agenten arbeiten',
  wake: null as null | { at: number; text: string; isLimit: boolean },
  offer: null as null | { text: string; button: string; isFree: boolean; isWaiting: boolean },
  keep_going: false,
  keep_warm: 0,
  card_age: 0,
  words: {
    details: 'Einzelheiten',
    turn_on: 'Einschalten',
    turn_off: 'Ausschalten',
    cancel: 'Abbrechen',
    worth: 'Wert',
    unit: ' %',
    warm_on: 'An.',
    warmed: 'Zuletzt um',
    show: 'Einblenden',
    hide: 'Ausblenden',
  },
}

const HOUR = 3_600_000
const START_AT = 1_000_000

/** The engine beneath the mod; Python answers by `reply`. */
function world(on: On, reply: (question: Record<string, unknown>) => object | null) {
  const asked: Record<string, unknown>[] = []
  const folders: unknown[] = []
  const submitted: string[] = []
  const clock = mock.clock(on, { now: START_AT })
  const usages: unknown[] = []
  // The conversation was cached when the session began, for an hour.
  const cache = {
    now: { isWarm: true, ttl: '1h', expiresAt: START_AT + HOUR, recacheTokens: 200_000 } as object | undefined,
    model: 'opus',
    asked: [] as number[],
    reply: { isAnswered: true, text: 'ok', usage: { cache_read_input_tokens: 200_000, cache_creation_input_tokens: 90 } } as object,
  }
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
  // What happens while the next question is put together.
  const during = { question: null as null | (() => Promise<unknown>) }
  on('session.id', async () => {
    const happens = during.question
    during.question = null
    await happens?.()

    return { value: 's1' } as never
  })
  on('session.cwd', () => ({ value: '/work' }) as never)
  on('session.root', () => ({ value: '/work' }) as never)
  on('session.info', () => ({ value: { transcriptPath: '/t.jsonl' } }) as never)
  on('session.usage', ($, e) => {
    const isBroken = JSON.stringify(e).includes('summary')
    usages.push(isBroken)
    // Of the model's window it is less than of the one the app compacts at.
    const context = { window: 1_000_000, tokens: 224_000, percent: 22, ...(isBroken ? { breakdown: { percentage: 56 } } : {}) }

    return { value: { context, rateLimits: [], cost: { usd: 2.5 }, promptCache: cache.now } } as never
  })
  on('session.model', () => ({ value: cache.model }) as never)
  on('model.fork', () => {
    cache.asked.push(clock.now())

    return { value: cache.reply } as never
  })
  on('agent.list', () => ({ value: [{ status: 'running' }, { status: 'completed' }] }) as never)
  on('tool.call', () => ({ result: {}, text: '{"plan": {"status": "ok"}}' }) as never)
  on('command.register', () => ({ value: undefined }) as never)
  on('session.start', ($, e) => ({ cwd: e.cwd }))
  on('ui.open', () => ({ value: { isPlaced: true } }) as never)
  const inbox = { isShut: false }
  on('prompt.submit', ($, e) => {
    if (inbox.isShut) {
      return { drop: 'nicht jetzt' }
    }
    submitted.push(e.text)

    return { text: e.text } as never
  })

  return { asked, cache, during, folders, inbox, submitted, usages, clock }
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
    expect(await ui.find({ type: 'Text', text: /heute 41 \$/ })).toBeDefined()
    await ui.unmount()
  }
  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  expect(await ui.find({ type: 'Text', text: /Ultra/ })).toBeUndefined()
  await ui.unmount()
})

const line = async ($: Parameters<TestBody>[0], columns: number) => {
  const ui = await $.ui.mount({
    ...BAND, props: { ...BAND.props, bodyColumns: columns }, surface: 'desktop',
  })
  const has = async (text: RegExp) => (await ui.find({ type: 'Text', text })) !== undefined
  const seen = {
    plan: await has(/^Ultra$/),
    limits: await has(/^Woche$/),
    project: await has(/^aurora 512 \$$/),
    today: await has(/^heute 41 \$$/),
    context: await has(/^Kontext$/),
    reset: await has(/^neu ab morgen/),
    details: (await ui.find({ key: 'details' })) !== undefined,
  }
  await ui.unmount()

  return Object.entries(seen).filter(([, isSeen]) => isSeen).map(([name]) => name)
}

test('the line shows what is switched on', async ($, on) => {
  let show = DRAWN.show
  const { clock } = world(on, () => ({ ...DRAWN, show }))
  await $.session.start(START)
  await clock.advance(1_500)
  expect(await line($, 140)).toEqual(['plan', 'limits', 'project', 'today', 'reset', 'details'])

  show = { limits: false, project: false, today: false, context: true }
  await clock.advance(60_000)
  expect(await line($, 140)).toEqual(['plan', 'context', 'details'])
})

test('with less room the line leaves out what matters least', async ($, on) => {
  const calm = DRAWN.gauges.map(one => ({ ...one, percent: 8, level: 'ok' }))
  let gauges = calm
  const { clock } = world(on, () => ({ ...DRAWN, gauges, show: { ...DRAWN.show, context: true } }))
  await $.session.start(START)
  await clock.advance(1_500)
  const all = ['plan', 'limits', 'project', 'today', 'context', 'reset', 'details']
  const without = (...names: string[]) => all.filter(one => !names.includes(one))
  expect(await line($, 140)).toEqual(all)
  expect(await line($, 90)).toEqual(without('reset'))
  expect(await line($, 75)).toEqual(without('reset', 'context'))
  expect(await line($, 60)).toEqual(['plan', 'limits', 'context', 'details'])
  expect(await line($, 40)).toEqual(['plan', 'limits', 'details'])
  // Near a limit, its end comes before what the work is worth.
  gauges = DRAWN.gauges
  await clock.advance(60_000)
  expect(await line($, 75)).toEqual(['plan', 'limits', 'reset', 'details'])
})

test('the pane has a switch for each part, and quick clicks are asked in turn', async ($, on) => {
  const show: Record<string, boolean> = { ...DRAWN.show }
  const { clock, asked } = world(on, q => {
    if (q.ask === 'show') {
      const [part = '', word] = String(q.args).split(' ')
      show[part] = word === 'on'
    }

    return { ...DRAWN, show: { ...show } }
  })
  await $.session.start(START)
  await clock.advance(1_500)
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect(await ui.find({ type: 'Text', text: /aurora, bisher insgesamt/ })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /512,40 \$/ })).toBeDefined()
  expect((await ui.find({ key: 'show-context' }))?.text).toBe('Einblenden')
  await Promise.all([ui.press({ key: 'show-context' }), ui.press({ key: 'show-today' })])
  await clock.advance(1_000)
  expect(asked.filter(q => q.ask === 'show').map(q => q.args).sort()).toEqual(['context on', 'today off'])
  expect((await ui.find({ key: 'show-context' }))?.text).toBe('Ausblenden')
  expect((await ui.find({ key: 'show-today' }))?.text).toBe('Einblenden')
  await ui.unmount()
})

test('the context is measured as the app does, and only while it is shown', async ($, on) => {
  const { clock, asked, usages } = world(on, () => DRAWN)
  await $.session.start(START)
  await clock.advance(1_500)
  expect(asked[0]?.context).toBe(56)
  usages.length = 0
  await clock.advance(60_000)
  expect(usages.length > 0).toBe(true)
  expect(usages.includes(true)).toBe(false)
  await $.command.run({ command: 'worth', args: 'show context on' } as never)
  expect(asked.at(-1)?.ask).toBe('show')
  expect(asked.at(-1)?.args).toBe('context on')
  expect(asked.at(-1)?.context).toBe(56)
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

test('the pane marks where even use would be, only where that is known', async ($, on) => {
  const { clock } = world(on, () => DRAWN)
  await $.session.start(START)
  await clock.advance(1_500)
  for (const surface of ['desktop', 'terminal'] as const) {
    const ui = await $.ui.mount({ ...PANE, surface })
    expect(await ui.find({ type: 'Text', text: /92 % der Zeit vorbei/ })).toBeDefined()
    expect((await ui.findAll({ key: 'pace' })).length).toBe(1)
    await ui.unmount()
  }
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

/** Python's part of it: stopped, asked to go on, settled. */
function limited(
  on: On,
  start: 'free' | 'offer' | 'wake' = 'offer',
  more: { isFree?: boolean; isWaiting?: boolean } = {},
) {
  let now = start
  const made = world(on, q => {
    if (q.ask === 'limit') {
      now = 'offer'
    } else if (q.ask === 'settle' || (q.ask === 'wake' && q.args === 'off')) {
      now = 'free'
    } else if (q.ask === 'wake') {
      now = 'wake'
    }

    return {
      ...DRAWN,
      ...(q.args === 'now' ? { go_on: 'Mach weiter' } : {}),
      offer:
        now === 'offer'
          ? {
              text: more.isFree ? 'Das Limit ist wieder frei' : 'Vom Limit gestoppt',
              button: more.isFree ? 'Jetzt weitermachen' : 'Automatisch weiter ab morgen 07:01',
              isFree: false,
              isWaiting: false,
              ...more,
            }
          : null,
      wake:
        now === 'wake'
          ? { at: START_AT + HOUR, text: 'Geht morgen 07:01 automatisch weiter', isLimit: true }
          : null,
    }
  })
  on('classic.StopFailure', () => ({}) as never)
  on('turn.start', ($, e) => ({ turnId: e.turnId }))
  on('turn.complete', ($, e) => ({ text: e.answer }) as never)

  return made
}

test('a session the limit stopped goes on after one press, in the app and in the terminal', async ($, on) => {
  const { clock, asked } = limited(on)
  await $.session.start(START)
  await clock.advance(1_500)
  for (const surface of ['desktop', 'terminal'] as const) {
    const ui = await $.ui.mount({ ...BAND, surface })
    expect((await ui.find({ key: 'go-on' }))?.text).toBe('Automatisch weiter ab morgen 07:01')
    expect(await ui.find({ type: 'Text', text: /Vom Limit gestoppt/ })).toBeDefined()
    await ui.press({ key: 'go-on' })
    expect(asked.at(-1)).toMatchObject({ ask: 'wake', args: 'reset' })
    expect(await ui.find({ type: 'Text', text: /Geht morgen 07:01/ })).toBeDefined()
    expect(await ui.find({ key: 'go-on' })).toBeUndefined()
    await ui.press({ key: 'cancel-wake' })
    expect(asked.at(-1)).toMatchObject({ ask: 'wake', args: 'off' })
    expect(await ui.find({ type: 'Text', text: /Geht morgen/ })).toBeUndefined()
    await ui.unmount()
    await $.classic.StopFailure({ error: 'rate_limit' } as never)
  }
})

test('after the reset one press goes on at once', async ($, on) => {
  const { clock, asked, submitted } = limited(on, 'offer', { isFree: true })
  await $.session.start(START)
  await clock.advance(1_500)
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect(submitted).toEqual([])
  await ui.press({ key: 'go-on' })
  await clock.advance(1_000)
  expect(asked.some(q => q.ask === 'wake' && q.args === 'now')).toBe(true)
  expect(submitted).toEqual(['Mach weiter'])
  await ui.unmount()
})

test('the terminal keeps quiet where Claude Code itself says that it goes on', async ($, on) => {
  const { clock } = limited(on, 'offer', { isWaiting: true })
  await $.session.start(START)
  await clock.advance(1_500)
  for (const [surface, isDrawn] of [['desktop', true], ['terminal', false]] as const) {
    const ui = await $.ui.mount({ ...BAND, surface })
    expect((await ui.find({ key: 'go-on' })) !== undefined).toBe(isDrawn)
    await ui.unmount()
  }
})

test('a session that finished is no longer waited for; one the limit stopped is', async ($, on) => {
  const { clock, asked } = limited(on, 'wake')
  await $.session.start(START)
  await clock.advance(1_500)
  const settled = () => asked.filter(q => q.ask === 'settle').length
  const end = { answer: '', durationMs: 1, isAborted: false, turnId: 't' }
  await $.turn.complete({ ...end, reason: 'error' } as never)
  await $.turn.complete({ ...end, reason: 'answer', agentId: 'helper' } as never)
  await $.prompt.submit({ text: 'eine Aufgabe ist fertig', origin: { kind: 'task-notification' } } as never)
  await clock.advance(1_000)
  expect(settled()).toBe(0)
  await $.turn.complete({ ...end, reason: 'answer' } as never)
  await clock.advance(1_000)
  expect(settled()).toBe(1)
})

test('a session that ends while its stop is still being noted is settled after it', async ($, on) => {
  const { clock, asked } = limited(on, 'free')
  await $.session.start(START)
  await clock.advance(1_500)
  const stop = $.classic.StopFailure({ error: 'rate_limit' } as never)
  await $.turn.complete({ answer: '', durationMs: 1, isAborted: false, turnId: 't', reason: 'answer' } as never)
  await stop
  await clock.advance(1_000)
  const last = asked.map(q => q.ask).filter(Boolean)
  expect(last).toEqual(['limit', 'settle'])
})

test('a prompt that did not get in is tried again', async ($, on) => {
  let isBooked = true
  const { clock, asked, inbox } = world(on, q => {
    const isDue = q.ask === 'take' && isBooked
    isBooked &&= !isDue

    return {
      ...DRAWN,
      ...(isDue ? { go_on: 'Mach weiter' } : {}),
      wake: isBooked ? { at: START_AT + 60_000, text: '', isLimit: true } : null,
    }
  })
  inbox.isShut = true
  await $.session.start(START)
  await clock.advance(120_000)
  expect(asked.filter(q => q.ask === 'refused').length).toBe(1)
})

test('a session at work is not told to go on', async ($, on) => {
  let isBooked = true
  const { clock, submitted } = world(on, q => {
    isBooked &&= q.ask !== 'take'

    return {
      ...DRAWN,
      ...(q.ask === 'take' ? { go_on: 'Mach weiter' } : {}),
      wake: isBooked ? { at: START_AT + 60_000, text: 'weiter 17:03', isLimit: false } : null,
    }
  })
  on('turn.start', ($, e) => ({ turnId: e.turnId }))
  await $.session.start(START)
  await clock.advance(1_500)
  await $.turn.start({ text: 'los', turnId: 't' } as never)
  await clock.advance(120_000)
  expect(isBooked).toBe(false)
  expect(submitted).toEqual([])
})

/** A time that is due and that Python does not hand out. */
function due(on: On, at = START_AT + 60_000) {
  const made = world(on, () => ({
    ...DRAWN,
    wake: { at, text: '…', isLimit: true },
  }))
  on('turn.start', ($, e) => ({ turnId: e.turnId }))
  on('turn.complete', ($, e) => ({ text: e.answer }) as never)

  return made
}

test('a due time asked for in vain is asked for once a minute, not every few seconds', async ($, on) => {
  const { clock, asked } = due(on)
  await $.session.start(START)
  await clock.advance(70_000)
  const before = asked.length
  await clock.advance(600_000)
  expect(asked.length - before).toBe(10)
  await $.turn.start({ text: 'los', turnId: 't' } as never)
  await clock.advance(1_000)
  const atWork = asked.length
  await clock.advance(600_000)
  expect(asked.length - atWork).toBe(10)
})

test('a session that ends while its time is asked for is not woken', async ($, on) => {
  const { clock, asked, during } = due(on)
  await $.session.start(START)
  await clock.advance(1_500)
  await $.turn.start({ text: 'los', turnId: 't' } as never)
  await clock.advance(57_500)
  // The time comes, and while the question is put together the work ends.
  const end = { answer: '', durationMs: 1, isAborted: false, turnId: 't', reason: 'answer' }
  during.question = () => $.turn.complete(end as never)
  await clock.advance(2_000)
  const [take, settle] = asked.filter(q => q.ask)
  expect(take).toMatchObject({ ask: 'take', working: true })
  expect(settle).toMatchObject({ ask: 'settle', working: false })
})

test('while a session works its time is only looked at with the minute', async ($, on) => {
  const { clock, asked } = due(on, START_AT + 20_000)
  await $.session.start(START)
  await clock.advance(1_500)
  await $.turn.start({ text: 'los', turnId: 't' } as never)
  await clock.advance(50_000)
  expect(asked.some(q => q.ask === 'take')).toBe(false)
  await clock.advance(10_000)
  expect(asked.filter(q => q.ask === 'take').length).toBe(1)
})

test('a reload of the plugin is no new session, another conversation is', async ($, on) => {
  const { clock, asked } = world(on, () => DRAWN)
  on('classic.SessionStart', () => ({}) as never)
  await $.session.start(START)
  await clock.advance(1_500)
  expect(asked.at(-1)?.since).toBe(START_AT / 1000)
  await $.session.start(START)
  await clock.advance(60_000)
  expect(asked.at(-1)?.since).toBe(START_AT / 1000)
  await $.classic.SessionStart({ source: 'compact' } as never)
  await clock.advance(60_000)
  expect(asked.at(-1)?.since).toBe(START_AT / 1000)
  await $.classic.SessionStart({ source: 'resume' } as never)
  await clock.advance(60_000)
  expect(asked.at(-1)?.since).toBeGreaterThan(START_AT / 1000 + 100)
})

test('a button that changes nothing says why', async ($, on) => {
  const toasts: string[] = []
  const { clock } = world(on, q => ({
    ...DRAWN,
    ...(q.ask === 'wake' ? { say: 'Das hat nicht geklappt: Datenträger voll' } : {}),
    offer: { text: 'Vom Limit gestoppt', button: 'Automatisch weiter', isFree: false, isWaiting: false },
  }))
  on('ui.toast', ($, e) => {
    toasts.push(String((e as { text?: string }).text))

    return { value: undefined } as never
  })
  await $.session.start(START)
  await clock.advance(1_500)
  const ui = await $.ui.mount({ ...BAND, surface: 'desktop' })
  await ui.press({ key: 'go-on' })
  expect(toasts).toEqual(['Das hat nicht geklappt: Datenträger voll'])
  await ui.unmount()
})

test('a limit is reported with a fresh card, another error only as such, a helper not at all', async ($, on) => {
  const { clock, asked } = world(on, () => DRAWN)
  on('classic.StopFailure', () => ({}) as never)
  await $.session.start(START)
  await clock.advance(1_500)
  await $.classic.StopFailure({ error: 'rate_limit', agent_id: 'helper' } as never)
  await $.classic.StopFailure({ error: 'server_error', agent_id: 'helper' } as never)
  expect(asked.some(q => q.ask)).toBe(false)
  await $.classic.StopFailure({ error: 'server_error' } as never)
  expect(asked.map(q => q.ask).filter(Boolean)).toEqual(['refused'])
  await $.classic.StopFailure({ error: 'rate_limit' } as never)
  expect(asked.at(-1)?.ask).toBe('limit')
  expect(asked.at(-1)?.usage).toEqual({ plan: { status: 'ok' } })
})

test('in a pause the cache is read once before it runs out, unseen, and not for ever', async ($, on) => {
  const { clock, cache, submitted } = world(on, () => ({ ...DRAWN, gauges: [], keep_warm: 1 }))
  await $.session.start(START)
  await clock.advance(50 * 60_000)
  expect(cache.asked.length).toBe(0)
  await clock.advance(9 * 60_000)
  expect(cache.asked.length).toBe(1)
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect(await ui.find({ type: 'Text', text: /Zuletzt um \d\d:\d\d/ })).toBeDefined()
  await ui.unmount()
  await clock.advance(58 * 60_000) // over the next time it would run out
  expect(cache.asked.length).toBe(1)
  expect(submitted).toEqual([])
})

test('a request keeps the cache for its whole life, and upkeep has an end', () => {
  const cache = { isWarm: true, ttl: '1h', expiresAt: HOUR, recacheTokens: 200_000 } as const
  const minutes = (n: number) => n * 60_000
  const pause = begun(0, 'opus')
  expect(isDue(pause, cache, minutes(51), 4, 0)).toBe(false)
  expect(isDue(pause, cache, minutes(53), 4, 0)).toBe(true)
  expect(isDue(pause, cache, minutes(61), 4, 0)).toBe(false)
  // Kept at 53: good until 113, whatever the main conversation says.
  const kept = { ...pause, sent: 1, warmUntil: minutes(113) }
  expect(isDue(kept, cache, minutes(55), 4, 0)).toBe(false)
  expect(isDue(kept, cache, minutes(106), 4, 0)).toBe(true)
  expect(isDue(kept, cache, minutes(106), 1.5, 0)).toBe(false)
  expect(isDue({ ...kept, sent: 10 }, cache, minutes(106), 24, 0)).toBe(false)
  // Five minutes: later, and less often.
  const short = { ...cache, ttl: '5m', expiresAt: minutes(5) } as const
  expect(isDue(pause, short, minutes(3), 4, 0)).toBe(false)
  expect(isDue(pause, short, minutes(4), 4, 0)).toBe(true)
  expect(isDue({ ...pause, sent: 6 }, short, minutes(4), 4, 0)).toBe(false)
})

test('the cache is left alone when that is off, cold, small, near a limit or on another model', async ($, on) => {
  let drawn: object = { ...DRAWN, gauges: [], keep_warm: 0 }
  const { clock, cache } = world(on, () => drawn)
  const warm = cache.now
  await $.session.start(START)
  await clock.advance(53 * 60_000)
  expect(cache.asked.length).toBe(0) // off
  drawn = { ...DRAWN, gauges: [{ ...DRAWN.gauges[0], percent: 95 }], keep_warm: 4 }
  await clock.advance(60_000)
  expect(cache.asked.length).toBe(0) // near a limit
  drawn = { ...DRAWN, gauges: [], keep_warm: 4 }
  cache.now = { ...warm, recacheTokens: 9_000 }
  await clock.advance(60_000)
  expect(cache.asked.length).toBe(0) // small
  cache.now = { ...warm, recacheTokens: undefined }
  await clock.advance(60_000)
  expect(cache.asked.length).toBe(0) // just compacted
  cache.now = warm
  cache.model = 'haiku'
  await clock.advance(60_000)
  expect(cache.asked.length).toBe(0) // another model
  cache.model = 'opus'
  cache.now = undefined
  await clock.advance(4 * 60_000)
  expect(cache.asked.length).toBe(0) // nothing cached
  cache.now = warm
  await clock.advance(60_000)
  expect(cache.asked.length).toBe(0) // run out meanwhile
})

test('a request that finds the cache cold is the last one until the next turn', async ($, on) => {
  const { clock, cache } = world(on, () => ({ ...DRAWN, gauges: [], keep_warm: 4 }))
  cache.reply = {
    isAnswered: true,
    text: 'ok',
    usage: { cache_read_input_tokens: 0, cache_creation_input_tokens: 200_000 },
  }
  await $.session.start(START)
  await clock.advance(59 * 60_000)
  expect(cache.asked.length).toBe(1)
})
