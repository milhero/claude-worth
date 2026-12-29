// The quiet line above the prompt in the desktop app, the pane behind it, going
// on after a limit, and keeping the prompt cache warm (warm.ts). What is drawn is
// computed by ccsl/desktop.py; this file asks once a minute, draws, and hands a
// prompt in when its time has come.
import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register } from 'claude-code'

import type { Gauge, View } from '../types'
import { askWorth } from './python'
import type { Answer } from './python'
import { begun, keepWarm } from './warm'

const PANE = 'worth'
const CARD = 'mcp__ccd_session_mgmt__get_usage'
const EVERY = 60_000
// The app is asked for its usage card when the last reading is this old. All
// open sessions share one reading.
const CARD_AFTER = 180

const view = atom({ plugin: 'worth', key: 'view' } as const, null, { shape: 'view-3' })
// When the cache was last kept warm, as a time of day.
const warmed = atom({ plugin: 'worth', key: 'warmed' } as const, '', { shape: 'warmed-1' })

// The colours of the status line: nothing special stays plain, ochre from 50,
// terracotta from 80 percent. Both hold on light and dark ground.
const LEVEL: Record<Gauge['level'], string> = {
  ok: 'inactive',
  warn: '#b08040',
  crit: '#b85c4a',
}

let isAsking = false
let isWarming = false
let pause = begun(0, '')

async function card($: EngineInterface): Promise<unknown> {
  try {
    const { text } = await $.tool.call({ tool: CARD } as never)

    return text ? JSON.parse(text) : null
  } catch {
    return null // not in the app: the lookup of the status line is used
  }
}

async function ask(
  $: EngineInterface,
  more: Record<string, unknown> = {},
): Promise<Answer | null> {
  const [session, cwd, root, info, usage, agents] = await Promise.all([
    $.session.id(),
    $.session.cwd(),
    $.session.root(),
    $.session.info(),
    $.session.usage(),
    $.agent.list(),
  ])
  const before = await read($, view)
  const isStale = more.ask === 'limit' || (before?.card_age ?? CARD_AFTER) >= CARD_AFTER
  const answer = await askWorth($, {
    session,
    cwd,
    project_dir: root,
    transcript: info.transcriptPath,
    cost: usage.cost?.usd,
    rate_limits: usage.rateLimits,
    agents: agents.filter(one => one.status === 'running').length,
    usage: isStale ? await card($) : null,
    ...more,
  })
  if (answer) {
    const { say, go_on, ...drawn } = answer
    // Written only when something moved, so nothing flickers.
    if (JSON.stringify(drawn) !== JSON.stringify(before)) {
      await update($, view, () => drawn)
    }
  }

  return answer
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
    if (answer?.go_on) {
      void $.prompt.submit({ text: answer.go_on }).catch(() => {})
    }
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
    const fullest = Math.max(0, ...now.gauges.map(one => one.percent))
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
      description: 'Limits, today’s cost per project, and going on at a set time',
      argumentHint: '[wake 3 min | wake 07:05 | wake reset | wake off | continue on|off | warm on|off]',
      immediate: true,
    })
    await beginPause($)
    $.clock.every(EVERY, async () => {
      await tick($)
      await warm($)
    })
    // A booked time is met within seconds, not within the minute.
    $.clock.every(5_000, async () => {
      const wake = (await read($, view))?.wake
      if (wake && (await $.clock.now()) >= wake.at) {
        await tick($)
      }
    })
    $.clock.after(1_000, () => tick($))

    return started
  })

  on('turn.start', async ($, e, next) => {
    void tick($) // the computer stays awake from the first second of work
    void beginPause($).catch(() => {})

    return next(e)
  })

  on('turn.complete', async ($, e, next) => {
    void beginPause($).catch(() => {})

    return next(e)
  })

  on('classic.StopFailure', async ($, e, next) => {
    const result = await next(e)
    if (e.error === 'rate_limit') {
      await ask($, { ask: 'limit' })
    }

    return result
  })

  on('prompt.submit', async ($, e, next) => {
    // Whoever goes on by hand needs no reminder of the limit any more.
    if (e.origin.kind !== 'plugin' && (await read($, view))?.wake?.isLimit) {
      void ask($, { ask: 'wake', args: 'off' }).catch(() => {})
    }

    return next(e)
  })

  on('command.run', { command: 'worth' }, async ($, e) => {
    const [what = '', ...rest] = e.args.trim().split(/\s+/)
    const does = { wake: 'wake', continue: 'keep_going', warm: 'keep_warm' }[what]
    if (does) {
      const answer = await ask($, { ask: does, args: rest.join(' ') })

      return { text: answer?.say ?? 'Claude Worth: no Python 3.9+ found.' }
    }
    void tick($)
    await $.ui.open({ id: PANE, title: 'Claude Worth' })

    return {}
  })

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    // The terminal has the status line already.
    const now = e.surface === 'terminal' || e.props.hasSurvey ? null : await read($, view)
    if (!now || (!now.plan && !now.gauges.length && !now.today)) {
      return next(e)
    }
    const { Box, Button, Text } = $.ui.resolve(e)
    const columns = e.props.bodyColumns
    const resets = new Set(now.gauges.map(one => one.reset).filter(Boolean))
    const fullest = [...now.gauges].sort((a, b) => b.percent - a.percent)[0]
    // One reset time is enough: the common one, or that of the fullest window.
    const reset = resets.size === 1 ? [...resets][0] : fullest?.reset

    return (
      <Box gap="md" alignItems="center">
        {now.plan && (
          <Text size="footnote" weight="semibold" color="merged">
            {now.plan}
          </Text>
        )}
        {now.gauges.map(one => (
          <Box gap="xs" alignItems="center">
            <Text size="footnote" dimColor>
              {one.label}
            </Text>
            {columns >= 80 && (
              <Box width={6} height={0.3} backgroundColor="promptBorder">
                <Box width={`${one.percent}%`} height={0.3} backgroundColor={LEVEL[one.level]} />
              </Box>
            )}
            <Text size="footnote" tabular {...(one.level === 'ok' ? {} : { color: LEVEL[one.level] })}>
              {one.percent} %
            </Text>
          </Box>
        ))}
        {columns >= 100 && reset && (
          <Text size="footnote" dimColor>
            {reset}
          </Text>
        )}
        {now.today && (
          <Text size="footnote" tabular>
            {now.today.total} {now.today.label}
          </Text>
        )}
        {columns >= 60 && now.wake && (
          <Text size="footnote" color="merged">
            {now.wake.text}
          </Text>
        )}
        <Box flexGrow={1} />
        <Button
          key="details"
          plain
          dimColor
          label={now.words.details ?? 'Details'}
          onPress={() => $.ui.open({ id: PANE, title: 'Claude Worth' })}
        />
      </Box>
    )
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const { Box, Button, Text } = $.ui.resolve(e)
    const now: View | null = await read($, view)
    const last = await read($, warmed)
    if (!now) {
      return <Text dimColor>…</Text>
    }
    const { words } = now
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
                <Text>{one.label}</Text>
                <Text tabular {...(one.level === 'ok' ? {} : { color: LEVEL[one.level] })}>
                  {one.percent} %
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
          <Text size="footnote" dimColor>
            {now.keep_going ? words.going_on : words.going_off}
          </Text>
          {now.wake && (
            <Box justifyContent="space-between" alignItems="center">
              <Text color="merged">{now.wake.text}</Text>
              <Button
                key="cancel"
                label={words.cancel ?? 'Cancel'}
                onPress={() => ask($, { ask: 'wake', args: 'off' })}
              />
            </Box>
          )}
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
          <Text size="footnote" dimColor>
            {now.keep_warm ? words.warm_on : words.warm_off}
            {now.keep_warm && last ? ` ${words.warmed} ${last}.` : ''}
          </Text>
        </Box>
      </Box>
    )
  })
}
