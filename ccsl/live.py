"""The state of this moment, for a dashboard and for the desktop app.

live.json is a small file other programs may read. Its shape is a promise:

    {"updated_at": "2026-12-29T15:10:00Z", "plan": "Ultra",
     "windows": [{"id": "week_all" | "week_fable" | "five_hour", "label": "Week",
                  "used_percent": 8, "resets_at": "2026-12-30T06:00:00Z"}],
     "today": {"api_usd": 41.2, "projects": [{"name": "aurora", "api_usd": 30.1}]},
     "agents_running": 3}

Every field may be missing: what is not known is left out, never zero.

In the desktop app no status line is drawn and the login is the app's own.
There the mod (hooks/register.tsx) asks the app for plan and limits and hands
them over on stdin. The reading is kept with the fingerprint of its login.
"""

import json
import re
from datetime import datetime, timezone

from . import (account, archive, attribution, cache, i18n, paths, plan_history, processes, project_costs,
               session_project, sources)

i18n.add({
    "live_week_all": ("Week", "Woche"),
    "live_week_model": ("Week {model}", "Woche {model}"),
    "live_five_hour": ("5 hours", "5 Stunden"),
})

# A subagent without news in its log for this long counts as done, where the
# session itself does not say how many it has.
SILENT = 120
# How long a session's own word on its subagents holds.
REPORTED = 180


def live_path(env=None):
    return paths.data_file("live.json", env)


def reading_path(env=None):
    return paths.data_file("desktop.json", env)


def _utc(when):
    return when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_json(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


# --- Plan and limits ---------------------------------------------------------

def _window(kind, percent, resets_at, model=None):
    percent, when = sources._number(percent), sources._from_iso(resets_at)
    if percent is None:
        return None
    return {"kind": kind, "model": model, "percent": percent,
            "resets_at": _utc(when) if when else None}


def reduce_reading(usage):
    """{"plan", "windows"} from what the app's usage card shows, or None.

    The app names its windows only by a label: "Weekly · all models",
    "Weekly · Fable", and one for the five hours.
    """
    plan = usage.get("plan") if isinstance(usage, dict) else None
    if not isinstance(plan, dict) or plan.get("status") != "ok":
        return None
    windows = []
    for raw in plan.get("windows") or []:
        if not isinstance(raw, dict):
            continue
        label = str(raw.get("label") or "")
        scope = re.split(r"\s*·\s*", label, maxsplit=1)
        if not label.lower().startswith("week"):
            kind, model = "session", None
        elif len(scope) < 2 or scope[1].lower().startswith("all"):
            kind, model = "weekly_all", None
        else:
            kind, model = "weekly_scoped", scope[1]
        found = _window(kind, raw.get("percentUsed"), raw.get("resetsAt"), model)
        if found:
            windows.append(found)
    name = plan.get("plan")
    return {"plan": name if isinstance(name, str) and name else None, "windows": windows}


def remember(usage, env=None):
    """Keep a reading of the app for the login it was made with."""
    who, reading = account.hosted(env), reduce_reading(usage)
    if not who or not reading:
        return False
    cache.write(reading_path(env), dict(reading, account=who))
    if reading["plan"]:
        plan_history.note({"name": reading["plan"]}, env=env, account=who)
    return True


def _from_cache(env, who):
    """The same shape from the lookup the status line makes for its login."""
    found = []
    usage = cache.read(cache.default_path(env), cache.MAX_AGE, who) or {}
    for entry in usage.get("limits") or []:
        scope = entry.get("scope") if isinstance(entry, dict) else None
        own = scope.get("model") if isinstance(scope, dict) else None
        found.append(_window(entry.get("kind"), entry.get("percent"), entry.get("resets_at"),
                             own.get("display_name") if isinstance(own, dict) else None)
                     if isinstance(entry, dict) else None)
    plan = account.current_plan(env) or (
        sources.read_plan(paths.credentials_file(env)) if account.token_fits(env) else None)
    return {"plan": plan[0] if plan else None, "windows": [w for w in found if w]}


def _open(windows, now=None):
    """Those that have not reset since."""
    now = now or datetime.now(timezone.utc)
    return [w for w in windows or [] if isinstance(w, dict)
            and (not w.get("resets_at") or sources._from_iso(w["resets_at"]) > now)]


def looked_up(env=None):
    """The windows of the login the terminal uses, whatever the app says."""
    return _open(_from_cache(env, account.identity(env))["windows"])


def limits(env=None, now=None):
    """{"plan", "windows"}: the app's reading while it is fresh, else the lookup.

    Someone who works in the app and has another login in a terminal wants to
    see the app's. A window that has reset since says nothing any more.
    """
    age = cache.age(reading_path(env))
    known = _read_json(reading_path(env)) if age is not None and age <= cache.MAX_AGE else {}
    if not known.get("plan") and not known.get("windows"):
        known = _from_cache(env, account.identity(env))
    return {"plan": known.get("plan"), "windows": _open(known.get("windows"), now)}


def contract_windows(windows, lang="en"):
    """The windows live.json knows. Another model's week has no id there."""
    found = []
    for w in windows:
        model = w.get("model")
        if w["kind"] == "weekly_all":
            name, label = "week_all", i18n.t("live_week_all", lang)
        elif w["kind"] == "session":
            name, label = "five_hour", i18n.t("live_five_hour", lang)
        elif w["kind"] == "weekly_scoped" and str(model).lower() == "fable":
            name, label = "week_fable", i18n.t("live_week_model", lang, model=model)
        else:
            continue
        entry = {"id": name, "label": label, "used_percent": round(w["percent"], 1)}
        if w.get("resets_at"):
            entry["resets_at"] = w["resets_at"]
        found.append(entry)
    order = ("week_all", "week_fable", "five_hour")
    return sorted(found, key=lambda e: order.index(e["id"]))


# --- Today -------------------------------------------------------------------

def count(session, name, counter, env=None, data=None):
    """Note what a running session spent since the last summary.

    counter is Claude Code's cost of the session. What the summary holds was
    spent before it was written, so only growth since then is new. A session
    the summary does not know yet is new as a whole.
    """
    data = data if data is not None else _read_json(project_costs.summary_path(env))
    stamp = data.get("generated")
    if not session or not name or not stamp or not isinstance(counter, (int, float)):
        return
    state = session_project.read_state(session, env)
    before = state.get("since") if isinstance(state.get("since"), dict) else {}
    last = before.get("last")
    if last is None:
        last = counter if session in (data.get("sessions") or {}) else 0.0
    added = dict(before.get("added") or {}) if before.get("summary") == stamp else {}
    grown = counter - last if counter >= last else counter
    if grown > 0:
        added[name] = added.get(name, 0.0) + grown
    now = {"summary": stamp, "last": counter, "added": added}
    if now != before:
        state["since"] = now
        session_project.write_state(session, state, env)


def today(env=None, lang="en", now=None, data=None):
    """{"api_usd", "projects"} of this day, or None while it is not known."""
    data = data if data is not None else _read_json(project_costs.summary_path(env))
    known = data.get("today")
    day = (now or datetime.now().astimezone()).date().isoformat()
    if not isinstance(known, dict) or known.get("day") != day:
        return None
    links = data.get("families") if isinstance(data.get("families"), dict) else {}
    spent = {}
    parts = [known.get("projects") or {}]
    for path in session_project.states_dir(env).glob("*.json"):
        since = _read_json(path).get("since")
        if isinstance(since, dict) and since.get("summary") == data.get("generated"):
            parts.append(since.get("added") or {})
    for part in parts:
        for name, usd in part.items():
            head = (links.get(name) or {}).get("parent") or name
            spent[head] = spent.get(head, 0.0) + usd
    ranked = sorted(spent.items(), key=lambda item: -item[1])
    return {"api_usd": round(sum(spent.values()), 2),
            "projects": [{"name": attribution.display_name(n, lang), "api_usd": round(usd, 2)}
                         for n, usd in ranked if round(usd, 2) > 0]}


# --- Who is at work ----------------------------------------------------------

def _subagents(session, env=None):
    """Running subagents: what the session says, else whose log still grows."""
    told = session_project.read_state(session, env).get("agents")
    if isinstance(told, dict) and cache.now() - (told.get("at") or 0) <= REPORTED:
        return int(told.get("running") or 0)
    folders = paths.logs_dir(env).glob("*/{}/subagents".format(session))
    return sum(1 for folder in folders for log in archive.agent_logs(folder)
               if (cache.age(log) or 0) <= SILENT)


def report_agents(session, running, env=None):
    if session and isinstance(running, int) and not isinstance(running, bool):
        state = session_project.read_state(session, env)
        state["agents"] = {"at": cache.now(), "running": running}
        session_project.write_state(session, state, env)


def agents_running(env=None):
    """Claudes at work on this machine: busy sessions and their subagents."""
    return sum(1 + _subagents(s["sessionId"], env) for s in processes.busy_sessions(env))


# --- The file ----------------------------------------------------------------

def snapshot(env=None, lang="en"):
    """What live.json holds. Each part that fails is simply missing."""
    result = {"updated_at": _utc(datetime.now(timezone.utc))}
    try:
        known = limits(env)
        if known["plan"]:
            result["plan"] = known["plan"]
        windows = contract_windows(known["windows"], lang)
        if windows:
            result["windows"] = windows
    except Exception:
        pass
    try:
        spent = today(env, lang)
        if spent:
            result["today"] = spent
    except Exception:
        pass
    try:
        result["agents_running"] = agents_running(env)
    except Exception:
        pass
    return result


def write(env=None, lang="en"):
    """Write live.json and return what it holds. Readers never see half a file."""
    result = snapshot(env, lang)
    try:
        paths.write_atomic(live_path(env), json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    except OSError:
        pass  # someone reads it right now; the next minute writes it again
    return result
