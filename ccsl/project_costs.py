"""The running project's cost for the status line.

The status line computes nothing itself. It reads what claude-costs wrote,
and only when that is fresh enough. A week-old number would be worse than
none, because it would be quietly wrong.
"""

import json
import time
from pathlib import Path

from . import paths, session_project

# Older than this, the summary is no longer fit for a running display.
MAX_AGE = 26 * 3600


def summary_path(env=None):
    return paths.data_file("cost-summary.json", env)


def _summary(path=None):
    """The summary, or None when it is missing, broken or too old."""
    target = Path(path) if path else summary_path()
    try:
        if time.time() - target.stat().st_mtime > MAX_AGE:
            return None
        data = json.loads(target.read_text(encoding="utf-8"))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def for_project(name, path=None, session=None, data=None):
    """The summary entry for a project name, as a copy.

    session_usd is the part of the project value that already comes from the
    running session. The summary contains it once the session was archived
    or when it was resumed; whoever adds the session's cost has to take it
    off first.

    A project without history gets 0 $. A missing or stale summary gives an
    entry with the name only and stale=True: a zero there would be a false
    statement, the total is not zero but unknown.
    """
    if not name:
        return None
    data = data or _summary(path)
    if data is None:
        return {"name": name, "stale": True}

    for entry in data.get("projects") or []:
        if isinstance(entry, dict) and entry.get("name") == name:
            result = dict(entry)
            break
    else:
        result = {"name": name, "api_usd": 0.0}

    shares = (data.get("sessions") or {}).get(session) if session else None
    value = (shares or {}).get(name) if isinstance(shares, dict) else None
    result["session_usd"] = float(value) if isinstance(value, (int, float)) else 0.0
    return result


def running(name, session, counter):
    """The entry for a project with "usd", its value at this moment.

    That is the summary plus what the running session added since. A session
    that changes projects adds to each of them what was spent while working
    on it, so what is new between two redraws goes to the project shown.

    counter is Claude Code's cost of the session. It starts again at zero
    when a session is resumed, while the summary knows all of it; so only its
    growth is used. A new summary contains what was added until then, and
    whatever it does not contain yet stays added.

    "new" says that the summary does not know the project yet.
    """
    data = _summary()
    entry = for_project(name, session=session, data=data)
    if not entry or entry.get("stale"):
        return entry
    known = {p.get("name"): p.get("api_usd") or 0.0 for p in data.get("projects") or []
             if isinstance(p, dict)}
    links = data.get("families") if isinstance(data.get("families"), dict) else {}
    counter = counter if isinstance(counter, (int, float)) and counter > 0 else 0.0
    shares = (data.get("sessions") or {}).get(session)
    contained = sum(v for v in shares.values() if isinstance(v, (int, float))) \
        if isinstance(shares, dict) else 0.0

    state = session_project.read_state(session)
    seen = state.get("cost") if isinstance(state.get("cost"), dict) else None
    if seen is None:
        total, added = counter, None
    else:
        last = seen["last"]
        grown = counter - last if counter >= last else counter
        total, added = seen["total"] + grown, dict(seen["added"])
    if added is None or seen["summary"] != data.get("generated"):
        added, grown = {}, max(0.0, total - contained)
        total = max(total, contained)
    if grown:
        added[name] = added.get(name, 0.0) + grown

    now = {"summary": data.get("generated"), "last": counter, "total": total, "added": added}
    if session and now != seen:
        state["cost"] = now
        session_project.write_state(session, state)

    # A part is shown as its main project, with the sum of the whole family.
    head = (links.get(name) or {}).get("parent") or name
    family = {head, name} | {c for c, link in links.items() if link.get("parent") == head}
    entry.update({"name": head, "new": name not in known,
                  "usd": sum(known.get(n, 0.0) + added.get(n, 0.0) for n in family)})
    return entry
