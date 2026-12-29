# Changelog

## 1.6.1

- Tokens are weighed with the ratios Anthropic publishes, per model: reading the cache costs a tenth of the input price for older models and a twentieth or a fortieth for newer ones, writing it for an hour costs twice the input price. Until now every model counted alike, so long reading looked too expensive and new writing too cheap when a session was split between projects, and work of killed processes was priced wrong. Fast mode and long prompts of Haiku 5.5 count at their multiple, web searches no longer blur the token prices.
- Agents of a workflow count. Their logs lie one folder deeper and were missed.
- A branched session, or one that goes on after a full context, starts with a copy of the conversation before it. Those answers now count once, in the session and on the day they were given.
- Invoices for a year ahead: `"months": 12` spreads the amount over the year and stops the reminder for a missing invoice until it is over.
- `--period` spreads the fee of the whole period, not only from the first to the last day of work in it. Without a period the days off since the last work count as unused too.
- The comparison of plans uses the published weekly limits (Max 5x five times Pro, Ultra ten times) and as many working days a week as you really worked, instead of seven.
- Work from another machine is priced under every spelling of a model name, and brings along what no cost line covered.

The archive is brought up to date on the next runs, spread over a few minutes. Totals change a little: up for work done by workflows, down for branched sessions.

## 1.6.0

- When a limit stops a session, a button above the prompt lets just that one continue after the reset, and says when. Until now that took the switch for all sessions or a command. After the reset it reads "Continue now".
- In the terminal the button appears where Claude Code does not continue by itself: resets more than a day away, or its own setting turned off.
- Finished sessions are left alone more strictly. A session that came to its end in another way before the reset is no longer woken, nor is one that is at work already, one that was opened again after the reset, or one whose helper was stopped.
- The computer now stays awake until the work it was woken for is done, that of its helpers included, also with the switch off, and no longer for sessions that were closed.
- Only limits of the session's own model count. A full week of another model delayed a session by days, and kept the cache from being kept warm.
- At a stop the session's own numbers count, so an older shared reading no longer hides that the limit is full.
- If the limit still stands right after the reset, or an error breaks off the work just begun, the session tries again up to three times and then shows the button. What you cancelled stays cancelled until the reset.
- With another login in the terminal than in the app, a stopped session waits for its own limits.
- `/worth continue` and `/worth warm` without on or off only say how they stand.
- Clearer words: "95% of the time gone" beside a limit, "Worth" before the amounts, and a note that they are no bill. The pane shows a stopped or waiting session first, and says so if costs are not tracked.
- `/worth wake 30 sec` is no longer read as hours, and a clock time holds across a clock change.

## 1.5.0

- The line in the desktop app names the project being worked on and what it is worth so far, the same amount as in the status line of the terminal. The pane has it to the cent.
- What the line shows can be chosen in the pane or with `/worth show`: limits, project, today's work and, off by default, the context of the session.
- When the line gets narrow it drops side details one by one: first the reset, then the bars, the context, today's work and the project. Plan and limits stay.
- The line is up to date as soon as a turn ends, not up to a minute later.

## 1.4.0

- The pane of the desktop app shows for each limit where even use would be by now, as a mark on the bar and as a number. Whoever is below it has room left, whoever is above it uses the window up early.

## 1.3.0

- In the Claude desktop app a quiet line above the prompt shows plan, limits and the cost of the day. "Details" opens a pane with the limits, today's work per project and a switch. Nothing is written into the conversation. It comes with the plugin and needs Claude Code 2.1.287 or newer; the terminal keeps its status line.
- Going on after a limit: with `"keep_going": true` (or the switch in the pane) the computer stays awake while sessions work, and a session that ran into a full limit goes on once it resets. `/worth wake 3 min`, `/worth wake 07:05` and `/worth wake reset` book a time by hand. Works on Windows and macOS without admin rights and without a system timer. Off by default.
- Keeping the prompt cache warm: with `"keep_warm": true`, the switch in the pane or `/worth warm on`, a tiny side request reads the cache shortly before it runs out, so the first message after a pause does not pay for the whole conversation again. Nothing of it appears in the conversation. It ends after four hours without work, near a limit, and before it costs more than it can save. Off by default.
- `live.json` holds plan, limits, today's cost per project and the number of agents at work, for dashboards and other programs.
- The desktop app has a login of its own. claude-worth used to show plan and limits of the terminal's login there, for example "Pro" while the app ran on Ultra. It now knows the app's login, and never looks anything up for one login with the token of another.
- Rules for whole sessions: with `"sessions": true` everything a session started in that folder does counts for the project, wherever its files lie. A prefix that starts with `*/` matches a folder of that name anywhere.

## 1.2.0

- Switching accounts takes effect at once. Limits, plan and plan history belong to the login they were looked up with. After `/login` the line used to show the plan of the account before for up to an hour. Subscriptions of several logins that run side by side are added up.
- Cost is booked per answer instead of per session: on the day it was given, at what its tokens cost, to the project worked on. Before, a session counted as a whole on the day it started, and a sentence weighed as much as a large context read again.
- Work of processes that were killed is no longer lost. They write no cost line, so a resumed session showed only what came after; the missing part is now computed from the tokens in the log.
- Which project the work belongs to is decided over the whole session, with evidence from edited files, files read, commands and the working directory. A glance elsewhere changes nothing, real work counts from its first answer.
- The status line follows the work within a session. It used to keep the first project it recognised for good. Each project keeps the part of the session that was spent on it.
- Parts of a project (clones, test benches, side folders) stand under it, and it carries the sum, in the table and in the status line. `claude-costs --families` says which and why; `"parent"` in a rule changes it.
- The archive is updated every quarter of an hour, less often where a run takes long, and within minutes when a new project appears. It was every six hours.
- Existing logs are read once more after the update, in portions in the background. Rules keep working backwards: the archive stores places, not verdicts.
- Work in the Claude desktop app is archived too. The app runs no status line, so the archive only grew when the terminal was used, and app sessions were lost after 30 days. The setup now adds a `Stop` hook that starts the background update; uninstalling removes it. Run the setup once more to get it.
- Work on a second machine reaches the report on the first by itself. With `share_ssh` and `share_as` in `config.json`, each background update sends this machine's tokens per project and model over ssh (in the command line, so it also works from Windows); the other machine merges them into its `other-machines.json` with its own Python, replacing only entries of the same source. A file it cannot read stays as it was.
- Days after the newest invoice can be priced from the plan instead of carrying that invoice on forever. Add `"prices"` (per month, before tax) and `"vat_percent"` to `invoices.json`; the day costs the price of the plan in force, spread over the days of its month. The plan comes from the server and its changes are noted in `plan-history.json`, so switching plans never reprices earlier months. A real invoice always wins. The balance says how much of the fee comes from prices (`subscription.from_prices`), and the self-check no longer calls an old invoice a gap when prices fill in.

## 1.1.0

- New name: claude-worth, because the cost per project is what sets it apart. The plugin is now `worth` (`/plugin install worth@milhero`, `/worth:setup`, `/worth:costs`, `/worth:cost-setup`). Coming from `calm-statusline`: uninstall it, `/plugin marketplace update milhero`, install `worth@milhero` and run `/worth:setup` once. Settings and data stay in `~/.claude/claude-statusline/`, and the launcher finds the code under either name.
- The README starts with the cost report, rendered from the code like the other images.

## 1.0.2

- macOS with an own `CLAUDE_CONFIG_DIR`: the login is found again. Claude Code names its keychain entry after the config folder in that case, the status line asked for the default entry and got neither plan nor limits from the server.
- The model week only shows a window that belongs to a model. A scoped window can also stand for a surface; that one no longer shows up as the model week. With several model windows the current model's comes first, otherwise the fullest.
- Plan names in `invoices.json` are recognised in the usual spellings ("Claude Max (20x)", "Max20x", "claude pro"), so the rates of unmeasured plans can still be derived.

## 1.0.1

- Pro plans showed as "ai" (#1). The plan now comes from the subscription type, as in Claude Code; the rate limit tier only tells Max 5x from Max 20x. A tier several plans share, like `default_claude_ai`, no longer turns into a plan name.

## 1.0.0

First public release.

- Status line with weekly, model-specific weekly and five-hour limits, context, plan, model and effort, in four layouts.
- Plan signature as a gradient within one hue; Ultra gets the full span.
- Readable on light terminal themes.
- English and German.
- Cost per project: archive of Claude Code's logs, attribution by git repository, subscription share from real invoices, frozen estimate for the time before the archive, self-check.
- Guided setup inside Claude Code (`/calm-statusline:setup`, `/calm-statusline:cost-setup`).
- Installer with `--dry-run` and a complete `--uninstall`.
