import type { EngineInterface } from 'claude-code'

import type { View } from '../types'

export type Answer = View & { say?: string; go_on?: string }

let found: string[] | null = null

/** The Python Claude Worth was set up with, then whatever the system has. */
async function candidates($: EngineInterface): Promise<string[][]> {
  const home = (await $.env.get('USERPROFILE')) ?? (await $.env.get('HOME')) ?? ''
  const config = (await $.env.get('CLAUDE_CONFIG_DIR')) || `${home}/.claude`
  const known: string[][] = []
  try {
    const { python } = JSON.parse(
      await $.fs.read(`${config}/claude-statusline/install.json`),
    )
    if (typeof python === 'string' && python) {
      known.push([python])
    }
  } catch {
    // Not set up as a status line: the plugin alone is enough.
  }

  return [...known, ['python3'], ['python'], ['py', '-3']]
}

/** Hands one question to Claude Worth's own code; null when there is no answer. */
export async function askWorth(
  $: EngineInterface,
  question: Record<string, unknown>,
): Promise<Answer | null> {
  for (const python of found ? [found] : await candidates($)) {
    try {
      const { exitCode, stdout } = await $.process.run(
        [...python, `${$.plugin.root}/statusline.py`, '--live'],
        {
          // Never the project's folder: Windows looks for a bare name there
          // first, and a foreign project could hold a python.exe of its own.
          cwd: $.plugin.root,
          stdin: JSON.stringify(question),
          timeoutMs: 20_000,
          env: { PYTHONUTF8: '1', PYTHONDONTWRITEBYTECODE: '1' },
        },
      )
      const answer = exitCode === 0 ? JSON.parse(stdout) : null
      if (answer && Array.isArray(answer.gauges)) {
        found = python

        return answer
      }
    } catch {
      // Not here, or not a Python: the next one.
    }
  }
  found = null

  return null
}
