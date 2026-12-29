# claude-worth

See which projects use up your Claude subscription, and what the same work would have cost at API prices. claude-worth spreads your real invoices over your projects, in your currency, and keeps your limits in view: in the status line of the terminal and above the prompt in the desktop app.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/costs-dark.png">
  <img alt="The cost report: API value, share, subscription and compute time per project, and how much work the subscription bought" src="docs/images/costs-light.png">
</picture>

*Example data.*

Claude Code deletes its logs after 30 days, and `/usage` shows your limits only when you ask. claude-worth keeps an archive of every session, prices the work per project at API list prices, spreads your real subscription invoices over the days you worked, and keeps the weekly limit, the model-specific weekly limit, the five-hour window and the context on screen.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/hero-dark.png">
  <img alt="The status line: plan, model and effort, project value, weekly and model limits, five-hour window, context" src="docs/images/hero-light.png">
</picture>

## Install

As a plugin, inside Claude Code:

```
/plugin marketplace add milhero/claude-worth
/plugin install worth@milhero
/worth:setup
```

In sessions that are already open, `/reload-plugins` loads it. To see the last 30 days at once, without setting anything up: `/worth:costs`. The subscription column appears once your invoices are entered, see below.

Or from a clone, for the status line and the cost report alone (the line in the desktop app, continuing after a limit and keeping the cache warm come with the plugin):

```bash
git clone https://github.com/milhero/claude-worth.git
cd claude-worth
python3 install.py            # on Windows: py install.py; --dry-run and --help work too
```

Both ways write the `statusLine` key and one `Stop` hook into your Claude Code `settings.json` (a backup of the file is kept, its permissions stay) and add a `claude-costs` command to `~/.local/bin` (skip it with `--no-command`). The hook keeps the cost archive growing where no status line runs, as in the Claude desktop app; it only starts the background update and returns at once. An existing status line is only replaced with `--force`, and comes back when you uninstall.

To update, choose **Update marketplace** for `milhero` in the **Marketplaces** tab of `/plugin`; turn auto-update on there to have it done for you.

To remove it, run `python3 install.py --uninstall`, or as a plugin user ask `/worth:setup` to remove it before `/plugin uninstall worth@milhero`. Your data (archive, invoices, rules) stays in `~/.claude/claude-statusline/` until you delete that folder.

Needs Python 3.9 or newer, no packages. Works on Linux, macOS and Windows, with Claude Code 2.1.251 or newer. The line in the desktop app comes with the plugin and needs 2.1.287.

Coming from the plugin `calm-statusline` (the earlier name): `/plugin uninstall calm-statusline@milhero`, `/plugin marketplace update milhero`, `/plugin install worth@milhero`, then `/worth:setup` once. Your settings and data stay where they are.

### What runs on your computer

Once the plugin is installed, it starts a short Python process about once a minute per open session, also before `/worth:setup`. It reads Claude Code's local logs and, at most every five minutes, asks an undocumented Anthropic endpoint for your limits, with the login Claude Code already has. The token goes to `api.anthropic.com` only and is never stored or printed. `"live_lookup": false` turns that request off. Continuing after a limit and keeping the cache warm are off until you switch them on. Nothing is sent to the author or anyone else.

## Cost per project

Optional. Turn it on in the setup, or with `"cost_tracking": true`.

```
2026-03-02  to  2026-05-29   (54 active days)

Project           API value    Share  Subscription     Compute
──────────────────────────────────────────────────────────────
aurora            $3,418.20    61.7%       €142.60      64.3 h
~ field-notes     $1,204.90    21.8%        €51.10           –
website             $917.40    16.5%        €38.30      17.9 h
  website-lab       $212.60     3.8%         €8.90       4.1 h
──────────────────────────────────────────────────────────────
Total             $5,540.50   100.0%       €232.00      82.2 h

Subscription in this period €270.00, of which €38.00 unused (days without work).
```

**API value** is what the same work would have cost at API list prices, in dollars. **Subscription** is the part of the fee you actually paid that falls on the project, in the currency of your invoices. **Compute** is the time the model actually worked. Rows marked `~` are mostly estimated. An indented row is a part of the project above it and contained in its sum.

How it measures:

- Claude Code deletes its logs after 30 days by default. The tracker condenses them into an archive (one line per session) in the background, every quarter of an hour or less often when it takes long, so nothing is lost and no system timer is needed. The status line starts that update in the terminal, the hook in the desktop app, where no status line runs.
- Costs come from Claude Code's own cost lines, counted once per process. A process that was killed never wrote its line; what it did is still in the log, so that part is computed from its tokens, at the prices measured in your other sessions. Cache reads and writes, fast mode and long prompts count with the ratios Anthropic publishes, so each cost line gives exactly the list price.
- A branched session, or a new one after a full context, starts with a copy of the conversation before it. The copied answers count only where they were given.
- Every answer is booked on its own: on the day it was given, at what its tokens cost, to the project it worked on. A session that runs for days or touches three projects is split where the work changed, and the parts add up to exactly what Claude Code counted.
- Which project an answer belongs to is decided over the whole session. Edited files weigh most, files read less, paths in commands least, and changing the project takes evidence. So a glance into another repository changes nothing, while real work there counts from its first answer. Worktrees count towards their main repository. Rules can split a monorepo or merge repositories, also afterwards: the archive keeps places, not verdicts. With `"sessions": true` in a rule, everything a session started in that folder does counts for the project, for work steered from one place; a prefix like `*/lab` matches a folder of that name anywhere.
- Test benches, clones and side folders are shown under their main project, which carries the sum. claude-worth recognises them by a clone's origin, by the folder name, by a common word together with common sessions, or, for a plain folder, by the work around it. `claude-costs --families` lists them with the reason. `"parent": "aurora"` in a rule puts a project under another one, `"parent": ""` keeps it apart.
- The subscription fee is spread day by day from your real invoices. Days without work stay visible as unused. An invoice that pays for a year ahead gets `"months": 12`.
- Days after your newest invoice have no invoice yet. If `invoices.json` has plan prices (`"prices": {"Max 5x": 90, "Max 20x": 180}`, per month before tax, plus `"vat_percent": 19`), those days cost the price of the plan that was in force. A real invoice always wins; the report says how much of the fee comes from prices.
- The time before the archive can be estimated from your own commits in the git history. The estimate is frozen once, so later measurements do not rewrite the past.
- A self-check verifies that the numbers add up and warns if Claude Code's log format changes.

The easiest way to set it up is `/worth:cost-setup`: Claude takes stock (projects, logs, invoices, history), proposes rules where detection is not enough, helps you enter your invoices, and then questions the result with you. It only writes the settings files; all numbers come from the code.

From the terminal, `claude-costs` (or `/worth:costs` inside Claude Code):

| Command | Shows |
| --- | --- |
| `claude-costs` | The table per project |
| `claude-costs --period 2026-09` | One month, also `2026` or `2026-09-05` |
| `claude-costs --project aurora` | One project with its parts |
| `claude-costs --families` | Which projects are shown under another one, and why |
| `claude-costs --by-source` | Measured against estimated |
| `claude-costs --formula` | How it is computed, with the rates used |
| `claude-costs --compare` | How long the same work would take on other plans |
| `claude-costs --check` | The self-check |
| `claude-costs --history` | Totals day by day |
| `claude-costs --discover` | Fact-finding as JSON, used by the setup |

Working on several machines: set `"share_ssh": "you@server"` and `"share_as": "Laptop"` in `config.json` on the other machine. Each background update there then writes its work per project into `other-machines.json` on the server over ssh (key login, no prompt), replacing only its own entries. `claude-costs --collect` does it at once and says whether it worked.

Files, all in `~/.claude/claude-statusline/`: `cost-rules.json` (rules), `invoices.json` (invoices, optional plan prices), `plan-history.json` (plan changes noted by the status line), `other-machines.json` (work done on other machines), `project-families.json` (parts and their main projects), `sessions/` (where the status line stands in each running session), `desktop.json` (the app's last limits), `wakes/` (booked times), `live.json` (see above), `cost-summary.json` (the result, for anything else that wants to read it).

## In the desktop app

The app draws no status line. The plugin puts one quiet line above the prompt instead: plan, limits with their reset, the value of the project being worked on, as in the status line, and what today's work is worth. That is no bill, but what the work would have cost without a subscription. **Details** (or `/worth`) opens a pane with the limits, today's value per project and the switches. What the line shows is up to you, see below; when it gets narrow, side details go first. A fine mark on each limit's bar shows how much of the week or the five hours has passed: a bar that ends before it leaves room, one that has passed it runs ahead. It refreshes once a minute, writes nothing into the conversation and costs no tokens.

Plan and limits are those of the app's own login, which may be another one than the terminal's. They come from the app itself.

### What the line shows

Each part can be hidden and shown in the pane, or with a command. It holds for all sessions on the computer; the status line of the terminal has its own settings.

| Part | Default | Command |
| --- | --- | --- |
| Limits and their reset | on | `/worth show limits off` |
| The project being worked on and its value so far (needs the cost tracker) | on | `/worth show project off` |
| Today's work, all projects together | on | `/worth show today off` |
| Context of the session, measured as the app does | off, the app shows it itself | `/worth show context on` |

### Continuing after a limit

When a full limit stops a session in the middle of its work, a button appears above the prompt: **Auto-continue tomorrow 07:01**. One press, and this session continues by itself one to two minutes after the reset. The computer stays awake until then and until that work is done, helpers included. Come back after the reset without having pressed it, and the button says **Continue now**. In the terminal, ctrl+x tab and Enter press it, or the command beside it.

To have that without pressing anything, set `"keep_going": true` or turn on the switch in the pane. It is off by default. Then every session a limit stops continues after the reset, and the computer does not fall asleep while a session is at work. The screen may still go dark.

Only unfinished work is taken up again:

- A session that came to its end is left alone, and so is one you wrote to yourself in the meantime.
- A session that was closed at the reset does not start working when you open it later. It shows the button instead.
- Another model's full week does not count, nor does a helper that was stopped.
- The prompt a session gets is marked as coming from this plugin.

If the limit still stands at that moment, or the network is not back yet, the session tries again up to three times. After that it says that the work was interrupted and shows the button.

Keep the session open and the computer plugged in: a closed session cannot continue, and on battery the computer is not kept awake for waiting. Until a weekly reset that can be days. On Linux the computer is not kept awake at all; it has to be on at the reset.

Claude Code has something of its own for this. In the terminal it [continues by itself](https://code.claude.com/docs/en/interactive-mode.md#wait-for-a-usage-limit-to-reset) when the reset is less than a day away; there the button only appears where Claude Code does not. In the app, the card of the five-hour limit offers a checkbox, that of the weekly limit does not. claude-worth adds the weekly limits, any time you name, and a computer that is awake when the time comes. Using both does no harm: a session that is at work already gets no second prompt.

| Command | Effect |
| --- | --- |
| `/worth wake reset` | The button: this session continues after the reset, unless it is done before |
| `/worth wake now` | The button after the reset: a stopped session continues at once |
| `/worth wake 3 min`, `/worth wake 07:05` | This session continues then, unless it is at work at that moment |
| `/worth wake off` | Nothing is booked any more |
| `/worth continue on`, `/worth continue off` | The switch, for all sessions |
| `/worth warm on`, `/worth warm off` | Keeping the cache warm, see below |

### Keeping the cache warm

Claude Code keeps a conversation in the prompt cache for an hour on a subscription, five minutes with an API key. After a longer pause, the next message pays for reading all of it again. With `"keep_warm": true`, the switch in the pane or `/worth warm on`, a tiny side request reads the cache once more shortly before it runs out.

- Nothing of it appears in the conversation, and Claude does not see it either.
- It costs between a fortieth and a tenth of the input price of the conversation, depending on the model, once an hour; writing it again costs twice the input price. It uses your limits like any other request.
- It cannot tell a finished conversation from a paused one, so it also keeps finished ones that are still open.
- It ends after `keep_warm_hours` (4) without work in the session, near a limit (90 percent), and before upkeep has cost more than half of what writing again would. Conversations under 50,000 tokens are left alone.
- The computer has to be on. It is not kept awake for this.

### How it stays awake

One small background process asks the system for it and ends by itself when nothing is left to wait for. No admin rights, no system timer, nothing to clean up. On Windows it also sets a timer that wakes a computer you sent to sleep by hand, if your power plan allows wake timers. A sleeping Mac cannot be woken without root, so it is kept awake until the booked time; closing the lid still sends it to sleep, and the session then continues when you open it. On battery only work in progress keeps the computer awake, waiting does not. The session has to stay open in the app.

### live.json

For dashboards and other programs, `~/.claude/claude-statusline/live.json` is rewritten about once a minute while a session with the plugin is open, in one step, so a reader never sees half a file:

```json
{"updated_at": "2026-12-29T15:10:00Z", "plan": "Ultra",
 "windows": [{"id": "week_all", "label": "Week", "used_percent": 8, "resets_at": "2026-12-30T06:00:00Z"}],
 "today": {"api_usd": 41.2, "projects": [{"name": "aurora", "api_usd": 30.1}]},
 "agents_running": 3}
```

`id` is `week_all`, `week_fable` or `five_hour`. Every field may be missing: what is not known is left out, never shown as zero. `agents_running` counts sessions at work and their subagents on this machine.

## How it looks

The reading order is fixed: who you are, what you use, what it costs. The plan comes first as a signature and never drops out. The line follows the window width: when it gets narrow, side details go first, then labels get shorter, then the gauges. When it gets wide, the reset time appears instead of empty space.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/layouts-dark.png">
  <img alt="The four layouts: calm-one-line, calm-two-line, expressive, traffic" src="docs/images/layouts-light.png">
</picture>

Colour is used sparingly. Readings that need no attention keep your terminal's text colour; muted ochre appears from 50 percent, muted terracotta from 80. Labels stay in the background so the numbers carry the line.

The plan gets a gradient within a single hue. Only lightness and saturation change, never the hue, so it reads as a sheen rather than as colourful. A higher plan uses more of the family: the effect comes from the span, not from brightness.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/tiers-dark.png">
  <img alt="Pro, Max 5x, Max 20x and Ultra in the violet family" src="docs/images/tiers-light.png">
</picture>

Model and effort share one colour: Haiku green, Sonnet blue, Opus teal, Fable magenta, and the effort level decides how much of that family the text runs through. From `xhigh` on, bold joins in, because colour alone no longer separates the top levels. On a light terminal theme every tone moves to a darker one of the same hue.

`python3 ~/.claude/claude-statusline/run.py statusline --demo` (from a clone: `python3 statusline.py --demo`) shows every layout with sample values, `--colors` every colour family.

## Settings

`~/.claude/claude-statusline/config.json` (inside `CLAUDE_CONFIG_DIR` if you set it). Missing keys use these defaults:

| Key | Default | Meaning |
| --- | --- | --- |
| `theme` | `calm-one-line` | `calm-one-line`, `calm-two-line`, `expressive` or `traffic` |
| `language` | `auto` | `en` or `de`; `auto` follows your system |
| `gauge_style` | `line` | `line`, `circle`, `block` or `spark` |
| `gauge_track` | `false` | Hint at the unused part of a gauge |
| `plan_style` | `violet` | `violet`, `terracotta`, `blue`, `green`, `grey` or `plain` |
| `background` | `auto` | `dark` or `light`; `auto` follows Claude Code's theme |
| `thresholds.warn` / `.critical` | `50` / `80` | Where ochre and terracotta begin |
| `show.week`, `show.model_week`, `show.five_hour`, `show.context` | `true` | The four readings |
| `show.plan`, `show.model`, `show.effort`, `show.directory`, `show.git_branch` | `true` | Identity and place |
| `show.cost` | `false` | List price of the running session |
| `show.project` | `false` | Value of the project being worked on (needs the cost tracker). It follows the work within a session and grows with it |
| `desktop.limits`, `desktop.project`, `desktop.today` | `true` | What the line in the desktop app shows (see above) |
| `desktop.context` | `false` | The context there too |
| `cache_seconds` | `300` | How often the account lookup refreshes |
| `live_lookup` | `true` | Look up limits and plan with your login; off, only `keep_warm` and `share_ssh` use the network, if you turned them on |
| `keep_going` | `false` | Keep the computer awake while sessions work, and continue after a limit resets (see above) |
| `keep_warm`, `keep_warm_hours` | `false`, `4` | Keep the prompt cache through a pause of so many hours (see above) |
| `xhigh_as_ultracode` | `false` | Label `xhigh` as `ultracode` (cannot be measured, see below) |
| `project_roots` | `[]` | Folders whose subfolders are projects even without git |
| `git_author_emails` | `[]` | Your commit addresses, if git's `user.email` does not cover them all |
| `color` | `auto` | `always` or `never` |

Every single-value key can be overridden per terminal with an environment variable, for example `CCSL_THEME=traffic` or `CCSL_SHOW_COST=1`.

## Where the numbers come from

Weekly limit, five-hour window, context, model, effort and session cost come from Claude Code itself, through the status line input.

The model-specific weekly limit is not in there. It comes from an undocumented endpoint on `api.anthropic.com`, called with your existing Claude Code login. So does the plan name, because the one stored at login goes stale after a plan change. Both requests run in a detached background process at most every `cache_seconds` (the plan at most hourly); the line never waits for the network. If the server says it gets too many requests, the lookups pause for as long as it asks, and longer each time it repeats. If they fail, exactly these values are missing and everything else stays. Limits and plan are kept per login: after `/login` with another account, the plan is right at once and the limits of the account before are no longer shown. With `"live_lookup": false` none of these requests is made. Keeping the cache warm and `share_ssh` are separate settings, both off by default.

Ultracode cannot be detected from outside: it reports itself as `xhigh`. Labelling it anyway would be a claim, not a measurement, which is why it is a setting.

## Troubleshooting

`python3 ~/.claude/claude-statusline/run.py statusline --diagnose` (from a clone: `python3 statusline.py --diagnose`) goes through every source and says which one answers. The token is never printed.

On macOS Claude Code keeps its login in the keychain; the first lookup may ask whether Python may read it. Without access only the model week and the server plan are missing.

With a custom status line, Claude Code hides part of its own keyboard hints, such as `esc to interrupt`. The shortcuts keep working.

## Development

```bash
python3 -m unittest discover -s tests -t .
claude plugin test .          # the line and the pane of the desktop app
```

No packages, no network. CI runs on Linux, macOS and Windows with Python 3.9 and 3.12. The images in this README are rendered from the code with `tools/render_images.py`.

## License

GPL-3.0. See [LICENSE](LICENSE).
