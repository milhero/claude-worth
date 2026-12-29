// The quiet line above the prompt in the desktop app, the pane behind it, going
// on after a limit, and keeping the prompt cache warm (warm.ts). What is drawn is
// computed by ccsl/desktop.py; this file asks once a minute, draws, and hands a
// prompt in when its time has come.
import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register } from 'claude-code'

import type { Gauge, Part, View } from '../types'
import { askWorth } from './python'
import type { Answer } from './python'
import { begun, keepWarm } from './warm'

const PANE = 'worth'
const CARD = 'mcp__ccd_session_mgmt__get_usage'
const EVERY = 60_000
// The app is asked for its usage card when the last reading is this old. All
// open sessions share one reading.
const CARD_AFTER = 180

const view = atom({ plugin: 'worth', key: 'view' } as const, null, { shape: 'view-7' })
// When the cache was last kept warm, as a time of day.
const warmed = atom({ plugin: 'worth', key: 'warmed' } as const, '', { shape: 'warmed-1' })
// When the person opened this session. It outlives a reload of the plugin, not
// the session's process: a time that passed while it was closed is not met.
const opened = atom({ plugin: 'worth', key: 'opened' } as const, 0, { shape: 'opened-1' })

// The colours of the status line: nothing special stays plain, ochre from 50,
// terracotta from 80 percent. Both read equally well on light and dark ground.
const LEVEL: Record<Gauge['level'], string> = {
  ok: 'inactive',
  warn: '#a5763a',
  crit: '#bf6653',
}

// The person's own prompts, not those of tasks, schedules and other sessions.
const BY_HAND: string[] = ['composer', 'bridge', 'sdk']
const PARTS: Part[] = ['limits', 'project', 'today', 'context']
// A longer project name is cut in the line; the pane has all of it.
const NAME = 24

const NO_ANSWER = 'Claude Worth does not answer. Is Python 3.9 or newer installed?'

let isAsking = false
let isWarming = false
let isWorking = false
let hasFailed = false
// The booked time that was asked for in vain: from then on once a minute is enough.
let vainFor = 0
let pause = begun(0, '')
let queue: Promise<unknown> = Promise.resolve()

async function card($: EngineInterface): Promise<unknown> {
  try {
    const { text } = await $.tool.call({ tool: CARD } as never)

    return text ? JSON.parse(text) : null
  } catch {
    return null // not in the app: the lookup of the status line is used
  }
}

/** One question after the other, so two quick clicks do not undo each other. */
function ask($: EngineInterface, more: Record<string, unknown> = {}): Promise<Answer | null> {
  // A time that comes while the session works is met, also if that work ends
  // before the question gets its turn.
  const isMet = more.ask === 'take' && isWorking
  const mine = queue.then(() => askNow($, more, isMet))
  queue = mine.catch(() => {})

  return mine
}

async function askNow(
  $: EngineInterface,
  more: Record<string, unknown>,
  isMet = false,
): Promise<Answer | null> {
  const before = await read($, view)
  // The app measures the context against the window it compacts at, which only
  // the breakdown knows. It is estimated here, without a request, if shown.
  const hasContext = more.ask === 'show' || (before?.show.context ?? true)
  const [since, session, cwd, root, info, model, usage, agents] = await Promise.all([
    read($, opened),
    $.session.id(),
    $.session.cwd(),
    $.session.root(),
    $.session.info(),
    $.session.model(),
    $.session.usage(hasContext ? { breakdown: 'summary' } : undefined),
    $.agent.list(),
  ])
  const isStale = more.ask === 'limit' || (before?.card_age ?? CARD_AFTER) >= CARD_AFTER
  const answer = await askWorth($, {
    session,
    cwd,
    project_dir: root,
    transcript: info.transcriptPath,
    model,
    since: since / 1000,
    working: isWorking || isMet,
    cost: usage.cost?.usd,
    context: usage.context?.breakdown?.percentage ?? usage.context?.percent,
    rate_limits: usage.rateLimits,
    agents: agents.filter(one => one.status === 'running').length,
    usage: isStale ? await card($) : null,
    ...more,
  })
  hasFailed = !answer
  if (answer) {
    const { say, go_on, ...drawn } = answer
    // Written only when something moved, so nothing flickers.
    if (JSON.stringify(drawn) !== JSON.stringify(before)) {
      await update($, view, () => drawn)
    }
    if (go_on) {
      void goOn($, go_on)
    }
  }

  return answer
}

/** Hands the prompt in; if it does not get in, its time comes once more. */
async function goOn($: EngineInterface, text: string): Promise<void> {
  if (isWorking) {
    return // it goes on already; the prompt would only wait for its end
  }
  try {
    const { drop } = await $.prompt.submit({ text })
    if (drop === undefined) {
      return
    }
  } catch {
    // Asked again below.
  }
  await ask($, { ask: 'refused' }).catch(() => {})
}

/** A button: where it changes nothing, the reason is said. */
async function press($: EngineInterface, args: 'reset' | 'now' | 'off'): Promise<void> {
  const answer = await ask($, { ask: 'wake', args }).catch(() => null)
  const isDone = args === 'off' ? !answer?.wake : answer?.wake || answer?.go_on
  const why = answer ? answer.say : NO_ANSWER
  if (!(answer && isDone) && why) {
    await $.ui.toast(why)
  }
}

async function tick($: EngineInterface): Promise<void> {
  if (isAsking) {
    return
  }
  isAsking = true
  try {
    const wake = (await read($, view))?.wake
    const isTime = wake && (await $.clock.now()) >= wake.at
    const answer = await ask($, isTime ? { ask: 'take' } : {})
    vainFor = isTime && !answer?.go_on ? wake.at : 0
  } catch {
    // The next minute tries again.
  } finally {
    isAsking = false
  }
}

async function warm($: EngineInterface): Promise<void> {
  const now = await read($, view)
  if (isWarming || !now?.keep_warm) {
    return
  }
  isWarming = true
  try {
    const fullest = Math.max(0, ...now.gauges.filter(one => one.applies).map(one => one.percent))
    if (await keepWarm($, pause, now.keep_warm, fullest)) {
      const at = new Date(await $.clock.now())
      const two = (n: number) => String(n).padStart(2, '0')
      await update($, warmed, () => `${two(at.getHours())}:${two(at.getMinutes())}`)
    }
  } catch {
    // The cache runs out, as it does without us.
  } finally {
    isWarming = false
  }
}

async function beginPause($: EngineInterface): Promise<void> {
  const [now, model] = await Promise.all([$.clock.now(), $.session.model()])
  pause = begun(now, model)
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    const started = await next(e)
    await $.command.register({
      name: 'worth',
      description: 'Limits, what today’s work is worth, and continuing after a limit',
      argumentHint: '[wake 3 min | wake 07:05 | wake reset | wake off | continue on|off | warm on|off | show project on|off]',
      immediate: true,
    })
    const now = await $.clock.now()
    await update($, opened, before => before || now)
    await beginPause($)
    $.clock.every(EVERY, async () => {
      await tick($)
      await warm($)
    })
    // A booked time is met within seconds, not within the minute.
    $.clock.every(5_000, async () => {
      const wake = (await read($, view))?.wake
      if (wake && !isWorking && wake.at !== vainFor && (await $.clock.now()) >= wake.at) {
        await tick($)
      }
    })
    $.clock.after(1_000, () => tick($))

    return started
  })

  // Another conversation opened within the same process.
  on('classic.SessionStart', async ($, e, next) => {
    if (e.source === 'resume') {
      const now = await $.clock.now()
      await update($, opened, () => now)
    }

    return next(e)
  })

  on('turn.start', async ($, e, next) => {
    if (e.agentId !== undefined) {
      return next(e)
    }
    isWorking = true
    // The computer stays awake from the first second of work.
    void ask($).catch(() => {})
    void beginPause($).catch(() => {})

    return next(e)
  })

  on('turn.complete', async ($, e, next) => {
    if (e.agentId !== undefined) {
      return next(e)
    }
    isWorking = false
    // Its work is done, so nothing wakes it any more. This also shows at once
    // what the turn cost.
    void ask($, e.reason === 'error' ? {} : { ask: 'settle' }).catch(() => {})
    void beginPause($).catch(() => {})

    return next(e)
  })

  on('classic.StopFailure', async ($, e, next) => {
    // A helper that is stopped does not stop the session. Any other error only
    // matters in one that was just woken: nobody is there to try again.
    const noted =
      e.agent_id === undefined &&
      ask($, { ask: e.error === 'rate_limit' ? 'limit' : 'refused' }).catch(() => null)
    const result = await next(e)
    await noted

    return result
  })

  on('prompt.submit', async ($, e, next) => {
    // Whoever goes on by hand needs no reminder of the limit any more. Should
    // it stop the session again, that is a new stop.
    if (BY_HAND.includes(e.origin.kind)) {
      void ask($, { ask: 'settle' }).catch(() => {})
    }

    return next(e)
  })

  on('command.run', { command: 'worth' }, async ($, e) => {
    const [what = '', ...rest] = e.args.trim().split(/\s+/)
    const does = { wake: 'wake', continue: 'keep_going', warm: 'keep_warm', show: 'show' }[what]
    if (does) {
      const answer = await ask($, { ask: does, args: rest.join(' ') })

      return { text: answer ? (answer.say ?? '') : NO_ANSWER }
    }
    void tick($)
    await $.ui.open({ id: PANE, title: 'Claude Worth' })

    return {}
  })

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    const now = e.props.hasSurvey ? null : await read($, view)
    if (!now) {
      return next(e)
    }
    const { Box, Button, Text } = $.ui.resolve(e)
    const { offer, words } = now
    const goOn = offer && (
      <Button
        key="go-on"
        label={offer.button}
        onPress={() => press($, offer.isFree ? 'now' : 'reset')}
      />
    )
    const cancel = now.wake && (
      <Button
        key="cancel-wake"
        dimColor
        label={words.cancel ?? 'Cancel'}
        onPress={() => press($, 'off')}
      />
    )
    if (e.surface === 'terminal') {
      // The status line has the numbers; only what waits for a reset is said
      // here, and not where Claude Code itself says that it will go on.
      if (!cancel && (!goOn || offer?.isWaiting)) {
        return next(e)
      }

      return (
        <Box gap="md" flexWrap="wrap">
          <Text color={offer && !offer.isFree ? LEVEL.crit : 'merged'}>
            {offer?.text ?? now.wake?.text}
          </Text>
          {goOn || cancel}
          <Text dimColor>
            /worth wake {cancel ? 'off' : offer?.isFree ? 'now' : 'reset'}
          </Text>
        </Box>
      )
    }
    if (!now.plan && !now.gauges.length && !now.today && !goOn && !cancel) {
      return next(e)
    }
    const gauges = now.show.limits ? now.gauges : []
    const resets = new Set(gauges.map(one => one.reset).filter(Boolean))
    const fullest = [...gauges].sort((a, b) => b.percent - a.percent)[0]
    // One reset time is enough: the common one at the end, else that of the
    // fullest window right behind it.
    const isCommon = resets.size === 1
    const reset = (isCommon ? [...resets][0] : fullest?.reset) ?? ''
    const resetAfter = isCommon ? gauges.at(-1) : fullest
    const details = words.details ?? 'Details'
    const name = now.project?.name ?? ''
    const short = name.length > NAME ? `${name.slice(0, NAME - 1)}…` : name
    const project = now.show.project && now.project ? `${short} ${now.project.usd}` : ''
    const today = now.show.today && now.today ? `${now.today.label} ${now.today.total}` : ''
    const worth = project || today ? (words.worth ?? '') : ''
    const unit = words.unit ?? '%'
    const context = now.show.context ? now.context : null

    // Plan, limits and the buttons always stand. The rest comes in this order
    // for as long as there is room; a gap is two columns wide.
    const wide = (text: string) => (text ? text.length + 2 : 0)
    let room = e.props.bodyColumns - wide(now.plan ?? '') - wide(details)
    room -= offer ? wide(offer.text) + wide(offer.button) + 2 : 0
    room -= cancel ? wide(words.cancel ?? '') + 2 + wide(now.wake?.text ?? '') : 0
    room -= gauges.reduce((sum, one) => sum + wide(`${one.label} ${one.percent}${unit}`), 0)
    const fits = (columns: number) => {
      const isIn = columns > 0 && columns <= room
      room -= isIn ? columns : 0

      return isIn
    }
    // Near a limit, when it ends matters more than what the work is worth.
    const isUrgent = fullest?.level === 'crit' && fits(wide(reset))
    const hasProject = fits(project ? wide(worth) + wide(project) : 0)
    const hasToday = fits(today ? (hasProject ? 0 : wide(worth)) + wide(today) : 0)
    const hasContext = fits(context ? wide(`${context.label} ${context.percent}${unit}`) : 0)
    const hasBars = fits(gauges.length * 7)
    const hasReset = isUrgent || fits(wide(reset))
    const percent = (one: { label: string; percent: number; level: Gauge['level'] }) => (
      <Box gap="xs" alignItems="center">
        <Text size="footnote" dimColor>
          {one.label}
        </Text>
        {hasBars && one !== context && (
          <Box width={6} height={0.3} backgroundColor="promptBorder">
            <Box width={`${one.percent}%`} height={0.3} backgroundColor={LEVEL[one.level]} />
          </Box>
        )}
        <Text size="footnote" tabular {...(one.level === 'ok' ? {} : { color: LEVEL[one.level] })}>
          {one.percent}
          {unit}
        </Text>
        {hasReset && one === resetAfter && (
          <Text size="footnote" dimColor>
            {reset}
          </Text>
        )}
      </Box>
    )

    return (
      <Box gap="md" alignItems="center" flexWrap="wrap">
        {now.plan && (
          <Text size="footnote" weight="semibold" color="merged">
            {now.plan}
          </Text>
        )}
        {gauges.map(percent)}
        {hasContext && context && percent(context)}
        {(hasProject || hasToday) && (
          <Box gap="xs" alignItems="center">
            <Text size="footnote" dimColor>
              {worth}
            </Text>
            <Text size="footnote" tabular>
              {hasProject ? project : today}
            </Text>
          </Box>
        )}
        {hasProject && hasToday && (
          <Text size="footnote" tabular>
            {today}
          </Text>
        )}
        <Box flexGrow={1} />
        <Box gap="md" alignItems="center">
          {(offer ?? now.wake) && (
            <Text size="footnote" color={offer && !offer.isFree ? LEVEL.crit : 'merged'}>
              {offer?.text ?? now.wake?.text}
            </Text>
          )}
          {goOn}
          {cancel}
          <Button
            key="details"
            plain
            dimColor
            label={details}
            onPress={() => $.ui.open({ id: PANE, title: 'Claude Worth' })}
          />
        </Box>
      </Box>
    )
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const { Box, Button, Text } = $.ui.resolve(e)
    const now: View | null = await read($, view)
    const last = await read($, warmed)
    if (!now) {
      return <Text dimColor>{hasFailed ? NO_ANSWER : '…'}</Text>
    }
    const { offer, words } = now
    const unit = words.unit ?? '%'
    const isTerminal = e.surface === 'terminal'
    const track = isTerminal ? 'userMessageBackground' : 'promptBorder'
    const thick = isTerminal ? 1 : 0.3
    // The mark stands at the end of an unseen box as wide as the pace, a little
    // taller than the bar where the surface draws parts of a cell.
    const bar = (share: number, color: string, pace: number | null = null) => (
      <Box width="100%" height={thick} backgroundColor={track}>
        <Box width={`${share}%`} height={thick} backgroundColor={color} />
        {pace !== null && (
          <Box
            key="pace"
            position="absolute"
            top={isTerminal ? 0 : -0.15}
            left={0}
            width={`${pace}%`}
            height={isTerminal ? 1 : 0.6}
            justifyContent="flex-end"
          >
            <Box width={isTerminal ? 1 : 0.25} height="100%" backgroundColor="text" />
          </Box>
        )}
      </Box>
    )

    return (
      <Box flexDirection="column" gap="lg" padding="sm">
        {offer && (
          <Box flexDirection="column" gap="sm">
            <Text weight="semibold" color={offer.isFree ? 'merged' : LEVEL.crit}>
              {offer.text}
            </Text>
            <Box>
              <Button
                key="go-on"
                variant="primary"
                label={offer.button}
                onPress={() => press($, offer.isFree ? 'now' : 'reset')}
              />
            </Box>
          </Box>
        )}
        {now.wake && (
          <Box flexDirection="column" gap="xs">
            <Box justifyContent="space-between" alignItems="center" gap="md">
              <Text weight="semibold" color="merged">
                {now.wake.text}
              </Text>
              <Button
                key="cancel"
                label={words.cancel ?? 'Cancel'}
                onPress={() => press($, 'off')}
              />
            </Box>
            <Text dimColor>{words.keep_open}</Text>
          </Box>
        )}
        <Box flexDirection="column" gap="sm">
          <Box justifyContent="space-between">
            <Text weight="semibold">{words.limits}</Text>
            {now.plan && (
              <Text weight="semibold" color="merged">
                {now.plan}
              </Text>
            )}
          </Box>
          {now.gauges.length === 0 && <Text dimColor>{words.no_limits}</Text>}
          {now.gauges.map(one => (
            <Box flexDirection="column" gap="xs">
              <Box justifyContent="space-between">
                <Text>{one.title}</Text>
                <Text tabular {...(one.level === 'ok' ? {} : { color: LEVEL[one.level] })}>
                  {one.percent}
                  {unit}
                </Text>
              </Box>
              {bar(one.percent, LEVEL[one.level], one.pace)}
              {(one.reset || one.pace_text) && (
                <Box justifyContent="space-between" gap="md">
                  <Text size="footnote" dimColor>
                    {one.reset}
                  </Text>
                  <Text size="footnote" tabular dimColor>
                    {one.pace_text}
                  </Text>
                </Box>
              )}
            </Box>
          ))}
        </Box>
        <Box flexDirection="column" gap="sm">
          <Box justifyContent="space-between">
            <Text weight="semibold">{words.spent}</Text>
            {now.today && (
              <Text weight="semibold" tabular>
                {now.today.total}
              </Text>
            )}
          </Box>
          {now.today && words.no_bill && (
            <Text size="footnote" dimColor>
              {words.no_bill}
            </Text>
          )}
          {!now.today && <Text dimColor>{words.no_today}</Text>}
          {now.today?.projects.map(one => (
            <Box flexDirection="column" gap="xs">
              <Box justifyContent="space-between" gap="md">
                <Text wrap="truncate-end">{one.name}</Text>
                <Text tabular dimColor>
                  {one.usd}
                </Text>
              </Box>
              {bar(one.share, 'merged')}
            </Box>
          ))}
          {now.project && (
            <Box justifyContent="space-between" gap="md">
              <Text wrap="truncate-end">{now.project.label}</Text>
              <Text tabular dimColor>
                {now.project.total}
              </Text>
            </Box>
          )}
          {now.agents && <Text dimColor>{now.agents}</Text>}
        </Box>
        <Box flexDirection="column" gap="sm">
          <Box justifyContent="space-between" alignItems="center">
            <Text weight="semibold">{words.going}</Text>
            <Button
              key="continue"
              label={(now.keep_going ? words.turn_off : words.turn_on) ?? 'On / off'}
              onPress={() => ask($, { ask: 'keep_going', args: now.keep_going ? 'off' : 'on' })}
            />
          </Box>
          <Text dimColor>{now.keep_going ? words.going_on : words.going_off}</Text>
        </Box>
        <Box flexDirection="column" gap="sm">
          <Box justifyContent="space-between" alignItems="center">
            <Text weight="semibold">{words.warm}</Text>
            <Button
              key="warm"
              label={(now.keep_warm ? words.turn_off : words.turn_on) ?? 'On / off'}
              onPress={() => ask($, { ask: 'keep_warm', args: now.keep_warm ? 'off' : 'on' })}
            />
          </Box>
          <Text dimColor>
            {now.keep_warm ? words.warm_on : words.warm_off}
            {now.keep_warm && last ? ` ${words.warmed} ${last}.` : ''}
          </Text>
        </Box>
        <Box flexDirection="column" gap="sm">
          <Text weight="semibold">{words.line}</Text>
          {PARTS.map(part => (
            <Box justifyContent="space-between" alignItems="center">
              <Text>{words[`show_${part}`]}</Text>
              <Button
                key={`show-${part}`}
                label={(now.show[part] ? words.hide : words.show) ?? 'On / off'}
                onPress={() => ask($, { ask: 'show', args: `${part} ${now.show[part] ? 'off' : 'on'}` })}
              />
            </Box>
          ))}
        </Box>
      </Box>
    )
  })
}
