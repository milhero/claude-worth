"""What the mod in the desktop app asks for, once a minute per open session.

The mod (hooks/register.tsx) draws and nothing else. It hands over what only
the session knows, as JSON on stdin, and gets back finished words:

    in:  {"session", "cwd", "project_dir", "transcript", "cost", "agents",
          "usage": <the app's usage card>, "rate_limits": [...],
          "ask": "" | "take" | "wake" | "limit" | "keep_going" | "keep_warm",
          "args": "3 min"}
    out: {"plan", "gauges", "today", "agents", "wake", "keep_going", "keep_warm", "words",
          "say": <answer to a command>, "go_on": <prompt whose time has come>}

Everything here runs in a short-lived process and never touches the network;
lookups go to the background like those of the status line.
"""

import json
import zlib
from datetime import datetime, timezone

from . import (account, awake, cache, config, draw, i18n, live, paths, processes, project_costs,
               refresh, session_project, sources)

i18n.add({
    "dt_agents": ("{n} agents at work", "{n} Agenten arbeiten"),
    "dt_agent": ("1 agent at work", "1 Agent arbeitet"),
    "dt_details": ("Details", "Einzelheiten"),
    "dt_title": ("Claude Worth", "Claude Worth"),
    "dt_limits": ("Limits", "Limits"),
    "dt_spent": ("Work today, at API prices", "Arbeit heute, zu API-Preisen"),
    "dt_resets": ("resets {when}", "neu {when}"),
    "dt_pace": ("even pace: {n} %", "gleichmäßig wären {n} %"),
    "dt_no_today": ("Not added up yet today.", "Heute noch nicht zusammengezählt."),
    "dt_no_limits": ("The app reports no limits yet.", "Die App meldet noch keine Limits."),
    "dt_going": ("Go on by itself", "Von selbst weiterarbeiten"),
    "dt_going_on": ("On: the computer stays awake while sessions work, and after a limit they "
                    "go on once it resets.",
                    "An: Der Rechner bleibt wach, solange Sitzungen arbeiten. Nach einem Limit "
                    "geht es weiter, sobald es zurückgesetzt ist."),
    "dt_going_off": ("Off: after a limit, a session waits for you.",
                     "Aus: Nach einem Limit wartet eine Sitzung auf dich."),
    "dt_warm": ("Keep the cache warm", "Zwischenspeicher warm halten"),
    "dt_warm_on": ("On: in a pause of up to {n} hours, Claude keeps the conversation at hand. "
                   "Your next message then costs less of your limits.",
                   "An: In einer Pause von bis zu {n} Stunden bleibt das Gespräch bei Claude "
                   "abrufbereit. Deine nächste Nachricht verbraucht dann weniger vom Limit."),
    "dt_warm_off": ("Off: after an hour without a message, Claude has to read the whole "
                    "conversation again.",
                    "Aus: Nach einer Stunde Pause muss Claude das ganze Gespräch neu einlesen."),
    "dt_warmed": ("Last done at", "Zuletzt um"),
    "dt_turn_on": ("Turn on", "Einschalten"),
    "dt_turn_off": ("Turn off", "Ausschalten"),
    "dt_wake": ("goes on {when}", "weiter {when}"),
    "dt_cancel": ("Cancel", "Abbrechen"),
    "dt_booked": ("This session goes on {when}. The computer stays awake until then.",
                  "Diese Sitzung arbeitet {when} weiter. Der Rechner bleibt bis dahin wach."),
    "dt_cancelled": ("Nothing is booked any more.", "Es ist nichts mehr vorgemerkt."),
    "dt_none": ("Nothing is booked.", "Es ist nichts vorgemerkt."),
    "dt_help": ("Say when: /worth wake 3 min, /worth wake 07:05, /worth wake reset "
                "or /worth wake off.",
                "Sag, wann: /worth wake 3 min, /worth wake 07:05, /worth wake reset "
                "oder /worth wake off."),
    "dt_no_reset": ("No reset time is known yet.", "Es ist noch keine Reset-Zeit bekannt."),
    "dt_go_on": ("The time booked with Claude Worth has come. Go on where you left off.",
                 "Die bei Claude Worth vorgemerkte Zeit ist da. Mach dort weiter, wo du "
                 "aufgehört hast."),
    "dt_after_limit": ("The usage limit has reset. Go on where you left off.",
                       "Das Nutzungslimit ist zurückgesetzt. Mach dort weiter, wo du "
                       "aufgehört hast."),
})

OFF = ("off", "aus", "cancel", "stop", "abbrechen")
ON = ("on", "an", "ein")
# How long the windows run, in seconds. Claude names only their end.
LENGTH = {"session": 5 * 3600, "weekly_all": 7 * 86400, "weekly_scoped": 7 * 86400}
SWITCHES = {"keep_going": "dt_going", "keep_warm": "dt_warm"}


def _when(at, lang):
    now = datetime.now().astimezone()
    return draw.format_reset(datetime.fromtimestamp(at, timezone.utc), now, lang)


def switch(name, on, env=None):
    """Change this one setting and leave the rest of the file as it is."""
    path = config.default_path(env)
    try:
        held = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        held = {}
    if not isinstance(held, dict):
        raise ValueError("config.json is no object")
    held[name] = bool(on)
    paths.write_atomic(path, json.dumps(held, indent=2, ensure_ascii=False) + "\n")


def warm_hours(cfg):
    """For how many hours of a pause the prompt cache is kept, 0 when off."""
    hours = cfg.get("keep_warm_hours")
    if not cfg.get("keep_warm") or isinstance(hours, bool) or not isinstance(hours, (int, float)):
        return 0
    return max(0, min(24, hours))


def _windows(data, env):
    """The known windows; what the session itself was told fills the gaps."""
    known = live.limits(env)
    have = {w["kind"] for w in known["windows"]}
    names = {"five_hour": "session", "seven_day": "weekly_all"}
    for raw in data.get("rate_limits") or []:
        kind = names.get(raw.get("kind")) if isinstance(raw, dict) else None
        found = live._window(kind, raw.get("percentUsed"), raw.get("resetsAt")) if kind else None
        when = sources._from_iso(found["resets_at"]) if found else None
        if found and kind not in have and when and when > datetime.now(timezone.utc):
            known["windows"].append(found)
    return known


def pace(window, now):
    """How much would be used by now if the window were used evenly, in percent.

    That is the share of its time that has passed. None where the end is not
    known, or lies further off than the window is long.
    """
    length, end = LENGTH.get(window["kind"]), sources._from_iso(window.get("resets_at"))
    if not length or not end:
        return None
    left = (end - now).total_seconds() / length
    return round(100 * (1 - left)) if 0 <= left <= 1 else None


def _spread(session):
    return zlib.crc32(str(session).encode("utf-8"))


def ask(what, args, session, windows, lang, env=None):
    """Carry out a command. {"say": ...} for the person, {"go_on": ...} for Claude."""
    args = str(args or "").strip().lower()
    if what == "take":
        found = awake.take(session, env=env)
        return {"go_on": found["text"]} if found else {}
    if what in SWITCHES:
        on = args in ON if args in ON + OFF else not config.load(env=env).get(what)
        switch(what, on, env)
        hours = "{:g}".format(warm_hours(config.load(env=env)))
        return {"say": i18n.t(SWITCHES[what] + ("_on" if on else "_off"), lang, n=hours)}
    if what == "limit":
        # Only a full window is a reason to wait. Other refusals are not ours.
        at = awake.after_reset(windows, spread=_spread(session))
        if at and config.load(env=env).get("keep_going"):
            awake.book(session, at, i18n.t("dt_after_limit", lang), env, limit=True)
        return {}
    if what != "wake":
        return {}
    if args in OFF:
        gone = awake.cancel(session, env)
        return {"say": i18n.t("dt_cancelled" if gone else "dt_none", lang)}
    if args == "reset":
        # The fullest window is the one that will stop the work.
        ahead = [w for w in windows if w.get("resets_at")]
        fullest = max(ahead, key=lambda w: w["percent"]) if ahead else None
        at = awake.after_reset([dict(fullest, percent=100)], spread=_spread(session)) \
            if fullest else None
        if not at:
            return {"say": i18n.t("dt_no_reset", lang)}
    else:
        at = awake.parse_time(args)
    if not at:
        return {"say": i18n.t("dt_help", lang)}
    awake.book(session, at, i18n.t("dt_go_on", lang), env)
    return {"say": i18n.t("dt_booked", lang, when=_when(at, lang))}


def _note_cost(data, cfg, env):
    """Which project the session is on, and what it spent since the summary."""
    ctx = session_project.context_for_statusline(cfg, env)
    name = session_project.determine(data.get("session"), data.get("cwd"),
                                     data.get("project_dir"), ctx,
                                     transcript=data.get("transcript"))
    live.count(data.get("session"), name, data.get("cost"), env)


def drawing(state, windows, session, cfg, env=None):
    """The words and numbers to draw. Nothing in here is computed twice."""
    lang, limits = cfg["_lang"], cfg["thresholds"]
    now = datetime.now().astimezone()
    names = {"weekly_all": "live_week_all", "session": "live_five_hour"}
    gauges = []
    for w in windows:
        when = draw.format_reset(sources._from_iso(w.get("resets_at")), now, lang)
        even = pace(w, now)
        gauges.append({
            "id": w["kind"] + (":" + w["model"] if w.get("model") else ""),
            "label": w.get("model") or i18n.t(names.get(w["kind"], ""), lang),
            "percent": max(0, min(100, round(w["percent"]))),
            "level": draw.level(w["percent"], limits["warn"], limits["critical"]),
            "pace": even,
            "pace_text": i18n.t("dt_pace", lang, n=even) if even is not None else "",
            "reset": i18n.t("dt_resets", lang, when=when) if when else ""})
    result = {"plan": state.get("plan"), "gauges": gauges,
              "keep_going": bool(cfg.get("keep_going")), "keep_warm": warm_hours(cfg),
              "today": None, "agents": "", "wake": None, "card_age": None}
    age = cache.age(live.reading_path(env))
    if age is not None and cache.belongs(live.reading_path(env), account.hosted(env)):
        # In steps of a minute: the mod redraws whenever something changes.
        result["card_age"] = int(age // 60) * 60
    today = state.get("today")
    if today:
        top = max([p["api_usd"] for p in today["projects"]] or [0])
        result["today"] = {
            "total": i18n.money(today["api_usd"], "USD", lang, decimals=0),
            "label": i18n.t("today", lang),
            "projects": [{"name": p["name"], "usd": i18n.money(p["api_usd"], "USD", lang),
                          "share": round(100 * p["api_usd"] / top) if top else 0}
                         for p in today["projects"][:8]]}
    running = state.get("agents_running")
    if running:
        result["agents"] = i18n.t("dt_agent" if running == 1 else "dt_agents", lang, n=running)
    booked = awake.booked(session, env) if session else None
    if booked:
        when = _when(booked["at"], lang)
        result["wake"] = {"at": int(booked["at"] * 1000), "isLimit": bool(booked.get("limit")),
                          "text": i18n.t("dt_wake", lang, when=when) if when else "…"}
    hours = "{:g}".format(warm_hours(cfg))
    result["words"] = {name: i18n.t("dt_" + name, lang, n=hours) for name in (
        "details", "title", "limits", "spent", "no_today", "no_limits", "going", "going_on",
        "going_off", "warm", "warm_on", "warm_off", "warmed", "turn_on", "turn_off", "cancel")}
    return result


def answer(data, cfg, env=None, spawn_awake=None, spawn_refresh=None):
    """One call of the mod. A part that fails leaves the others alone."""
    session, lang = data.get("session"), cfg["_lang"]
    try:
        live.remember(data.get("usage"), env)
        live.report_agents(session, data.get("agents"), env)
    except Exception:
        pass
    try:
        _note_cost(data, cfg, env)
    except Exception:
        pass
    known = _windows(data, env)
    said = ask(data.get("ask"), data.get("args"), session, known["windows"], lang, env)
    if data.get("ask") in SWITCHES:
        name = data["ask"]
        cfg = dict(cfg, **{name: bool(config.load(env=env).get(name))})
    state = live.write(env, lang)
    result = dict(drawing(dict(state, plan=known["plan"]), known["windows"], session, cfg, env),
                  **said)
    try:
        if awake.all_booked(env=env) or (cfg.get("keep_going") and processes.busy_sessions(env)):
            (spawn_awake or awake.spawn)()
        who = account.identity(env)
        lookup = cfg.get("live_lookup") and account.token_fits(env) and (
            refresh.due(cache.default_path(env), cfg.get("cache_seconds", 300), who)
            or refresh.plan_due(cache.plan_path(env), who))
        # After midnight the summary knows nothing of the new day yet.
        soon = "today" not in state and project_costs.summary_path(env).exists()
        if lookup or (cfg.get("cost_tracking") and refresh.collect_due(env, soon=soon)):
            (spawn_refresh or refresh.spawn)(soon=soon)
    except Exception:
        pass
    return result
