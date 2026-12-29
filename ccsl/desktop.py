"""What the mod in the desktop app asks for, once a minute per open session.

The mod (hooks/register.tsx) draws and nothing else. It hands over what only
the session knows, as JSON on stdin, and gets back finished words:

    in:  {"session", "cwd", "project_dir", "transcript", "cost", "agents", "context", "model",
          "usage": <the app's usage card>, "rate_limits": [...],
          "since": <when the session was opened>, "working": <whether it is at work>,
          "ask": "" | "take" | "wake" | "limit" | "settle" | "refused" | "show" |
                 "keep_going" | "keep_warm",
          "args": "3 min"}
    out: {"plan", "gauges", "project", "today", "context", "agents", "wake", "offer",
          "show", "keep_going", "keep_warm", "words",
          "say": <answer to a command>, "go_on": <prompt whose time has come>}

Everything here runs in a short-lived process and never touches the network;
lookups go to the background like those of the status line.
"""

import json
import re
import time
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
    "dt_worth": ("Worth", "Wert"),
    "dt_spent": ("What today's work is worth", "Wert der Arbeit heute"),
    "dt_no_bill": ("Not a bill: what the work would have cost without a subscription.",
                   "Keine Rechnung: So viel hätte die Arbeit ohne Abo gekostet."),
    "dt_unit": ("%", " %"),
    "dt_scoped": ("Week, {model} only", "Woche, nur {model}"),
    "dt_resets": ("resets {when}", "neu ab {when}"),
    "dt_pace": ("{n}% of the time gone", "{n} % der Zeit vorbei"),
    "dt_no_today": ("Not added up yet today.", "Heute noch nicht zusammengezählt."),
    "dt_no_tracker": ("Costs are not tracked. Turn it on with /worth:setup.",
                      "Kosten werden nicht erfasst. Einschalten mit /worth:setup."),
    "dt_no_limits": ("The app reports no limits yet.", "Die App meldet noch keine Limits."),
    "dt_total": ("{name}, total so far", "{name}, bisher insgesamt"),
    "dt_line": ("In the line above the prompt", "In der Zeile über dem Eingabefeld"),
    "dt_show_limits": ("Limits", "Limits"),
    "dt_show_project": ("Value of this project", "Wert dieses Projekts"),
    "dt_show_today": ("Value today, all projects", "Wert heute, alle Projekte"),
    "dt_show_context": ("Context of this session", "Kontext dieser Sitzung"),
    "dt_show": ("Show", "Einblenden"),
    "dt_hide": ("Hide", "Ausblenden"),
    "dt_shown": ("Now in the line: {what}.", "Jetzt in der Zeile: {what}."),
    "dt_hidden": ("No longer in the line: {what}.", "Nicht mehr in der Zeile: {what}."),
    "dt_show_help": ("Say what: /worth show limits, project, today or context, with on or off.",
                     "Sag, was: /worth show limits, project, today oder context, dazu on "
                     "oder off."),
    "dt_going": ("Continue after a limit", "Nach dem Limit automatisch weiter"),
    "dt_going_on": ("On, for all sessions: one the limit stops in the middle of its work "
                    "continues after the reset. The computer stays awake while there is work. "
                    "Finished sessions are left alone.",
                    "An, für alle Sitzungen: Stoppt das Limit eine mitten in der Arbeit, macht "
                    "sie nach dem Zurücksetzen weiter. Der Rechner bleibt wach, solange "
                    "gearbeitet wird. Fertige Sitzungen bleiben in Ruhe."),
    "dt_going_on_only": ("On, for all sessions: one the limit stops in the middle of its work "
                         "continues after the reset, if the computer is on then. Finished "
                         "sessions are left alone.",
                         "An, für alle Sitzungen: Stoppt das Limit eine mitten in der Arbeit, "
                         "macht sie nach dem Zurücksetzen weiter, wenn der Rechner dann an ist. "
                         "Fertige Sitzungen bleiben in Ruhe."),
    "dt_going_off": ("Off: when the limit stops a session, a button above the prompt lets just "
                     "that one continue after the reset.",
                     "Aus: Stoppt das Limit eine Sitzung, steht über dem Eingabefeld ein Knopf. "
                     "Damit macht nur diese eine nach dem Zurücksetzen weiter."),
    "dt_stopped": ("Stopped by the limit", "Vom Limit gestoppt"),
    "dt_offer": ("Auto-continue {when}", "Automatisch weiter ab {when}"),
    "dt_free": ("The limit has reset", "Das Limit ist wieder frei"),
    "dt_missed": ("The booked time has passed", "Die vorgemerkte Zeit ist vorbei"),
    "dt_stuck": ("The work was interrupted", "Die Arbeit wurde unterbrochen"),
    "dt_offer_now": ("Continue now", "Jetzt weitermachen"),
    "dt_keep_open": ("Keep this session open and the computer plugged in.",
                     "Lass diese Sitzung offen und den Rechner am Netzteil."),
    "dt_keep_open_only": ("Keep this session open and the computer on.",
                          "Lass diese Sitzung offen und den Rechner an."),
    "dt_failed": ("That did not work: {why}", "Das hat nicht geklappt: {why}"),
    "dt_broken_config": ("config.json is not valid JSON. It is left untouched.",
                         "config.json ist kein gültiges JSON. Sie bleibt unverändert."),
    "dt_warm": ("Keep the conversation ready in pauses", "Gespräch in Pausen bereithalten"),
    "dt_warm_on": ("On: for a pause of up to {n} hours, Claude does not have to read the "
                   "conversation again (prompt cache). Your next message then uses less of "
                   "your limits; keeping it ready uses a little itself.",
                   "An: Bei einer Pause von bis zu {n} Stunden muss Claude das Gespräch nicht "
                   "neu einlesen (Prompt-Cache). Deine nächste Nachricht verbraucht dann "
                   "weniger vom Limit, das Bereithalten selbst ein wenig."),
    "dt_warm_off": ("Off: after an hour without a message, Claude reads the whole conversation "
                    "again. Nothing is lost, but it uses more of your limits.",
                    "Aus: Nach einer Stunde Pause liest Claude das ganze Gespräch neu ein. "
                    "Verloren geht nichts, es verbraucht aber mehr vom Limit."),
    "dt_warmed": ("Last refreshed at", "Zuletzt aufgefrischt um"),
    "dt_turn_on": ("Turn on", "Einschalten"),
    "dt_turn_off": ("Turn off", "Ausschalten"),
    "dt_wake": ("Continues by itself {when}", "Geht {when} automatisch weiter"),
    "dt_cancel": ("Cancel", "Abbrechen"),
    "dt_booked": ("This session continues {when}.", "Diese Sitzung arbeitet {when} weiter."),
    "dt_held": (" The computer stays awake until then, except on battery.",
                " Der Rechner bleibt bis dahin wach, außer im Akkubetrieb."),
    "dt_cancelled": ("Nothing is booked any more.", "Es ist nichts mehr vorgemerkt."),
    "dt_none": ("Nothing is booked.", "Es ist nichts vorgemerkt."),
    "dt_help": ("Say when: /worth wake 3 min, /worth wake 07:05, /worth wake reset "
                "or /worth wake off.",
                "Sag, wann: /worth wake 3 min, /worth wake 07:05, /worth wake reset "
                "oder /worth wake off."),
    "dt_no_reset": ("No reset time is known yet.", "Es ist noch keine Reset-Zeit bekannt."),
    "dt_go_on": ("The time booked with Claude Worth has come. Continue where you left off.",
                 "Die bei Claude Worth vorgemerkte Zeit ist da. Mach dort weiter, wo du "
                 "aufgehört hast."),
    "dt_after_limit": ("The usage limit has reset. Continue where you left off.",
                       "Das Nutzungslimit ist zurückgesetzt. Mach dort weiter, wo du "
                       "aufgehört hast."),
})

OFF = ("off", "aus", "cancel", "stop", "abbrechen")
ON = ("on", "an", "ein")
# How long the windows run, in seconds. Claude names only their end.
LENGTH = {"session": 5 * 3600, "weekly_all": 7 * 86400, "weekly_scoped": 7 * 86400}
# Two readings of one window name its end within so many seconds of each other.
SAME_END = 900
SWITCHES = {"keep_going": "dt_going", "keep_warm": "dt_warm"}
# What the line can show, besides the plan.
LINE = tuple(config.DEFAULTS["desktop"])


def _when(at, lang):
    now = datetime.now().astimezone()
    return draw.format_reset(datetime.fromtimestamp(at, timezone.utc), now, lang)


class BrokenConfig(Exception):
    """config.json cannot be read, so nothing is written into it."""


def switch(name, on, env=None):
    """Change this one setting and leave the rest of the file as it is.

    "desktop.today" is the key "today" within "desktop".
    """
    path = config.default_path(env)
    try:
        held = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        held = {}
    except ValueError:
        held = None
    if not isinstance(held, dict):
        raise BrokenConfig
    *outer, name = name.split(".")
    place = held
    for key in outer:
        if not isinstance(place.get(key), dict):
            place[key] = {}
        place = place[key]
    place[name] = bool(on)
    paths.write_atomic(path, json.dumps(held, indent=2, ensure_ascii=False) + "\n")


def warm_hours(cfg):
    """For how many hours of a pause the prompt cache is kept, 0 when off."""
    hours = cfg.get("keep_warm_hours")
    if not cfg.get("keep_warm") or isinstance(hours, bool) or not isinstance(hours, (int, float)):
        return 0
    return max(0, min(24, hours))


def applies(window, model):
    """Whether a window limits this model: another model's week does not.

    The name is one for people, such as "Fable", "Fable 5" or "Sonnet only".
    """
    words = set(re.findall("[a-z]+", str(window.get("model") or "").lower()))
    words -= {"claude", "only", "models", "nur"}
    return not words or not model or any(word in str(model).lower() for word in words)


def _own_windows(data):
    """{kind: window} of what the session itself was told, still running."""
    names, own = {"five_hour": "session", "seven_day": "weekly_all"}, {}
    for raw in data.get("rate_limits") or []:
        kind = names.get(raw.get("kind")) if isinstance(raw, dict) else None
        found = live._window(kind, raw.get("percentUsed"), raw.get("resetsAt")) if kind else None
        if found and found["resets_at"] and live._open([found]):
            own[kind] = found
    return own


def _of(kind, windows):
    return next((w for w in windows if w["kind"] == kind), None)


def _same_end(one, other):
    ends = [sources._from_iso(w.get("resets_at")) for w in (one, other)]
    return all(ends) and abs((ends[0] - ends[1]).total_seconds()) <= SAME_END


def _windows(data, env, is_fresh=False):
    """The known windows; what the session itself was told fills the gaps.

    Where a time is booked it has to be the right one. The shared reading may be
    older than the stop: of two numbers for one window the higher counts. Or it
    is of another login, which its week tells by ending at another time.
    is_fresh: the app was asked just now, for the login this session has too.
    """
    known, own = live.limits(env), _own_windows(data)
    is_booking = data.get("ask") in ("limit", "wake")
    if is_booking and not is_fresh and "weekly_all" in own:
        def is_foreign():
            week = _of("weekly_all", known["windows"])
            return week is not None and not _same_end(week, own["weekly_all"])
        if is_foreign():
            known["windows"] = live.looked_up(env)
        if is_foreign():
            known["windows"] = []
    for kind, found in own.items():
        shared = _of(kind, known["windows"])
        if shared is None:
            known["windows"].append(found)
        elif is_booking and (found["percent"] > shared["percent"] if _same_end(shared, found)
                             else not is_fresh):
            known["windows"] = [found if w is shared else w for w in known["windows"]]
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


def ask(what, args, session, windows, lang, env=None, at_work=False, agents=0):
    """Carry out a command. {"say": ...} for the person, {"go_on": ...} for Claude.

    windows: those that limit this session. agents: how many helpers it runs.
    """
    args = str(args or "").strip().lower()
    going = bool(config.load(env=env).get("keep_going"))
    if what == "take":
        found = awake.take(session, env=env, going=going, at_work=at_work)
        return {"go_on": found["text"]} if found else {}
    if what == "refused":
        awake.refused(session, env=env)
        return {}
    if what == "settle":
        awake.settle(session, env, agents)
        return {}
    if what in SWITCHES:
        # Without a clear word it only says how it stands: whoever types
        # "/worth continue" at a limit means this session, not the switch.
        on = args in ON if args in ON + OFF else bool(config.load(env=env).get(what))
        if args in ON + OFF:
            switch(what, on, env)
            if what == "keep_going":
                awake.switched(on, env=env)
        hours = "{:g}".format(warm_hours(config.load(env=env)))
        return {"say": i18n.t(_switch_text(what, on), lang, n=hours)}
    if what == "show":
        part, _, word = args.partition(" ")
        if part not in LINE:
            return {"say": i18n.t("dt_show_help", lang)}
        on = word.strip() not in OFF
        switch("desktop." + part, on, env)
        return {"say": i18n.t("dt_shown" if on else "dt_hidden", lang,
                              what=i18n.t("dt_show_" + part, lang))}
    if what == "limit":
        # Only a full window is a reason to wait. Other refusals are not ours.
        at = awake.after_reset(windows, spread=_spread(session))
        if not at:
            awake.refused(session, env=env)
            return {}
        # Stopped again right after it was woken, it goes on waiting as before.
        held = awake.booked(session, env)
        held = held if held and held["at"] > time.time() else awake.just_resumed(session, env=env)
        held = held or {}
        asked = bool(held) and held.get("by", "person") == "person"
        declined = bool(held.get("declined"))
        if not (asked and not held.get("limit") and held["at"] >= at):
            # Before the reset the person's own time would only meet the limit again.
            awake.book(session, at, i18n.t("dt_after_limit", lang), env, limit=True, stopped=True,
                       declined=declined,
                       by="person" if asked else "setting" if going and not declined else None)
        return {}
    if what != "wake":
        return {}
    if args in OFF:
        gone = awake.withdraw(session, env)
        return {"say": i18n.t("dt_cancelled" if gone else "dt_none", lang)}
    held = awake.booked(session, env)
    stopped = bool(held) and awake.offered(held, going)
    if args in ("reset", "now") and stopped:
        # The button. Its time is that of the stop: by now the full window may
        # have reset, and the fullest one be another.
        at, is_reset = awake.accept(session, env), True
        if at <= time.time():
            found = awake.take(session, env=env, going=going, at_work=at_work)
            return {"go_on": found["text"]} if found else {}
    elif args == "reset":
        # All full windows have to reset. Without one, the fullest is the one
        # that will stop the work.
        ahead = [w for w in windows if w.get("resets_at")]
        fullest = max(ahead, key=lambda w: w["percent"]) if ahead else None
        at = awake.after_reset(windows, spread=_spread(session)) or (
            awake.after_reset([dict(fullest, percent=100)], spread=_spread(session))
            if fullest else None)
        if not at:
            return {"say": i18n.t("dt_no_reset", lang)}
    else:
        at = awake.parse_time(args)
    if not at:
        return {"say": i18n.t("dt_help", lang)}
    if not (args in ("reset", "now") and stopped):
        is_reset = args == "reset"
        before = held.get("before") or {key: held[key] for key in ("at", "text", "limit")} \
            if held and held.get("stopped") and not is_reset else None
        awake.book(session, at, i18n.t("dt_after_limit" if is_reset else "dt_go_on", lang), env,
                   limit=is_reset, stopped=stopped or bool(before), before=before)
    return {"say": i18n.t("dt_booked", lang, when=_when(at, lang))
            + (i18n.t("dt_held", lang) if awake.is_held() else "")}


def _switch_text(name, on):
    """Where the computer cannot be kept awake, nothing says that it is."""
    text = SWITCHES[name] + ("_on" if on else "_off")
    return text + "_only" if text == "dt_going_on" and not awake.is_held() else text


def _waits_itself(at, env):
    """Whether Claude Code in a terminal goes on by itself after this reset.

    It does since 2.1.234 when the reset is less than a day away, unless the
    person turned it off.
    """
    try:
        held = json.loads(paths.settings_file(env).read_text(encoding="utf-8-sig"))
        is_on = held.get("autoContinueAtUsageLimit") is not False
    except Exception:
        is_on = True
    return is_on and at - time.time() < 86400


def _note_cost(data, cfg, env):
    """Note what the session spent; the entry of the project it is on.

    The entry is that of the status line, so both name the same amount.
    """
    ctx = session_project.context_for_statusline(cfg, env)
    name = session_project.determine(data.get("session"), data.get("cwd"),
                                     data.get("project_dir"), ctx,
                                     transcript=data.get("transcript"))
    live.count(data.get("session"), name, data.get("cost"), env)
    return project_costs.running(name, data.get("session"), data.get("cost"))


def _project(entry, lang):
    """The running project in words, or None while its value is not known."""
    usd = (entry or {}).get("usd")
    if usd is None or usd < 0.005:
        return None
    return {"name": entry["name"], "label": i18n.t("dt_total", lang, name=entry["name"]),
            "usd": i18n.money(usd, "USD", lang, decimals=0 if usd >= 10 else 2),
            "total": i18n.money(usd, "USD", lang)}


def _context(percent, limits, lang):
    percent = sources._number(percent)
    if percent is None:
        return None
    return {"label": i18n.t("context", lang), "percent": max(0, min(100, round(percent))),
            "level": draw.level(percent, limits["warn"], limits["critical"])}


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
            "title": (i18n.t("dt_scoped", lang, model=w["model"]) if w.get("model")
                      else i18n.t(names.get(w["kind"], ""), lang)),
            "percent": max(0, min(100, round(w["percent"]))),
            "applies": applies(w, state.get("model")),
            "level": draw.level(w["percent"], limits["warn"], limits["critical"]),
            "pace": even,
            "pace_text": i18n.t("dt_pace", lang, n=even) if even is not None else "",
            "reset": i18n.t("dt_resets", lang, when=when) if when else ""})
    result = {"plan": state.get("plan"), "gauges": gauges,
              "keep_going": bool(cfg.get("keep_going")), "keep_warm": warm_hours(cfg),
              "show": {part: bool(cfg["desktop"][part]) for part in LINE},
              "project": _project(state.get("project"), lang),
              "context": _context(state.get("context"), limits, lang),
              "today": None, "agents": "", "wake": None, "offer": None,
              "card_age": None}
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
    is_free = bool(booked) and booked["at"] <= time.time()
    if booked and state.get("at_work") and (is_free or not awake.counts(booked, result["keep_going"])):
        pass    # it goes on already, there is nothing to press or to wait for
    elif booked and awake.offered(booked, result["keep_going"]):
        text = "dt_stopped" if not is_free else "dt_stuck" if booked.get("stuck") \
            else "dt_free" if booked.get("limit") else "dt_missed"
        result["offer"] = {
            "text": i18n.t(text, lang),
            "button": i18n.t("dt_offer_now" if is_free else "dt_offer", lang,
                             when=_when(booked["at"], lang)),
            "isFree": is_free, "isWaiting": not is_free and _waits_itself(booked["at"], env)}
    elif booked and awake.counts(booked, result["keep_going"]):
        when = _when(booked["at"], lang)
        result["wake"] = {"at": int(booked["at"] * 1000), "isLimit": bool(booked.get("limit")),
                          "text": i18n.t("dt_wake", lang, when=when) if when else "…"}
    hours = "{:g}".format(warm_hours(cfg))
    result["words"] = {name: i18n.t("dt_" + name, lang, n=hours) for name in (
        "details", "title", "limits", "worth", "spent", "no_bill", "unit", "no_today", "no_limits",
        "going", "going_on", "going_off", "keep_open", "warm", "warm_on", "warm_off", "warmed",
        "turn_on", "turn_off", "cancel", "line", "show", "hide",
        *("show_" + part for part in LINE))}
    result["words"]["going_on"] = i18n.t(_switch_text("keep_going", True), lang)
    if not awake.is_held():
        result["words"]["keep_open"] = i18n.t("dt_keep_open_only", lang)
    if not state.get("plan"):
        result["words"]["no_bill"] = ""     # with an API key it is one
    if not cfg.get("cost_tracking"):
        result["words"]["no_today"] = i18n.t("dt_no_tracker", lang)
    return result


def answer(data, cfg, env=None, spawn_awake=None, spawn_refresh=None):
    """One call of the mod. A part that fails leaves the others alone."""
    session, lang, project, is_fresh = data.get("session"), cfg["_lang"], None, False
    try:
        is_fresh = live.remember(data.get("usage"), env)
        live.report_agents(session, data.get("agents"), env)
    except Exception:
        pass
    try:
        project = _note_cost(data, cfg, env)
    except Exception:
        pass
    known, model = _windows(data, env, is_fresh), data.get("model")
    # A session whose helpers are at work counts as busy too. A time that has
    # come waits for them; a person who presses the button does not have to.
    working, what = bool(data.get("working")), data.get("ask")
    busy = {s["sessionId"] for s in processes.busy_sessions(env)} if what == "take" else ()
    try:
        awake.late(session, data.get("since"), bool(cfg.get("keep_going")), env)
        said = ask(what, data.get("args"), session,
                   [w for w in known["windows"] if applies(w, model)], lang, env,
                   at_work=working or session in busy, agents=data.get("agents") or 0)
    except BrokenConfig:
        said = {"say": i18n.t("dt_broken_config", lang)}
    except OSError as error:
        said = {"say": i18n.t("dt_failed", lang, why=error.strerror or type(error).__name__)}
    if what == "show" or what in SWITCHES:
        fresh = config.load(env=env)
        cfg = dict(cfg, **{name: fresh[name] for name in (*SWITCHES, "desktop")})
    state = live.write(env, lang)
    more = {"plan": known["plan"], "project": project, "context": data.get("context"),
            "model": model, "at_work": working and what not in ("limit", "refused")}
    result = dict(drawing(dict(state, **more), known["windows"], session, cfg, env), **said)
    try:
        if awake.is_held() and any(awake.needs(bool(cfg.get("keep_going")), env=env)):
            (spawn_awake or awake.spawn)()
        who = account.identity(env)
        lookup = cfg.get("live_lookup") and account.token_fits(env) and (
            refresh.due(cache.default_path(env), cfg.get("cache_seconds", 300), who)
            or refresh.plan_due(cache.plan_path(env), who))
        # After midnight the summary knows nothing of the new day yet, and a new
        # project should not have to wait for its turn.
        soon = "today" not in state and project_costs.summary_path(env).exists()
        soon = soon or bool((project or {}).get("new") and data.get("cost"))
        if lookup or (cfg.get("cost_tracking") and refresh.collect_due(env, soon=soon)):
            (spawn_refresh or refresh.spawn)(soon=soon)
    except Exception:
        pass
    return result
