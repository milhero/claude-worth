"""Which plan was in force from which day, as the server reported it.

The server only knows the plan of today. For days without an invoice the cost
tracker needs the plan of that day, so a change is written down the moment it
is seen: a switch back to a smaller plan must not reprice the months before it.

File format (plan-history.json):

    {"accounts": {"3f9c0a12be77": {"seen": "2026-12-29", "changes": [
        {"from": "2026-11-27", "plan": "Ultra", "tier": "Max 20x"}]}}}

Changes are kept per login: switching to another login is no plan change, and
two subscriptions that run side by side both cost. "seen" is the last day the
login was used. A list "changes" at the top level holds what was noted before
logins were told apart.

"plan" is the name the server shows, "tier" the name of the rate limit tier
behind it when that differs. Both are looked up in the price table.
"""

import json
from datetime import date
from pathlib import Path

from . import paths, sources


def default_path(env=None):
    return paths.data_file("plan-history.json", env)


def names_of(plan):
    """(plan, tier) names of a plan record as plan.json stores it, or None.

    The tier name comes from the rate limit tier id ("Max 20x"), the plan name
    from what the server calls the plan ("Ultra"). Equal names count once.
    """
    if not isinstance(plan, dict):
        return None
    tier_id = plan.get("tier")
    display, _ = sources.tier_from_name(plan.get("name"), tier_id, plan.get("kind"))
    if not display:
        return None
    base = sources.TIERS.get(tier_id, (None, None))[0] if isinstance(tier_id, str) else None
    return display, (base if base and base != display else None)


def _read(path, env=None):
    target = Path(path) if path else default_path(env)
    try:
        data = json.loads(target.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _day(text):
    try:
        return date.fromisoformat(str(text))
    except ValueError:
        return None


def _changes(raw):
    entries = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict) or not isinstance(item.get("plan"), str):
            continue
        day = _day(item.get("from"))
        if day is None:
            continue
        tier = item.get("tier") if isinstance(item.get("tier"), str) else None
        entries.append((day, (item["plan"], tier)))
    entries.sort(key=lambda e: e[0])
    return entries


def load(path=None, env=None):
    """[(day, (plan, tier))] noted without a login, oldest first.

    A missing or broken file is empty.
    """
    return _changes(_read(path, env).get("changes"))


def load_accounts(path=None, env=None):
    """{login: {"changes": [(day, (plan, tier))], "seen": day}}."""
    raw = _read(path, env).get("accounts")
    found = {}
    for login, entry in (raw.items() if isinstance(raw, dict) else ()):
        changes = _changes(entry.get("changes")) if isinstance(entry, dict) else []
        if changes:
            found[login] = {"changes": changes,
                            "seen": max(_day(entry.get("seen")) or changes[-1][0],
                                        changes[-1][0])}
    return found


def _as_json(changes):
    return [{"from": d.isoformat(), "plan": n[0], "tier": n[1]} for d, n in changes]


def note(plan, today=None, path=None, env=None, account=None):
    """Write the plan down if it differs from the last one noted for this login.

    Returns whether the plan changed. Never raises: the status line must
    not suffer from a full disk or a locked file.
    """
    try:
        names = names_of(plan)
        if not names:
            return False
        target = Path(path) if path else default_path(env)
        today = today or date.today()
        content = _read(target)
        known = load_accounts(target).get(account) if account else None
        entries = known["changes"] if known else [] if account else load(target)
        changed = not entries or entries[-1][1] != names
        if not changed and (not account or known["seen"] >= today):
            return False
        if changed:
            if entries and entries[-1][0] == today:
                entries.pop()  # changed twice in one day: the later one stands
            entries.append((today, names))
        if account:
            logins = content.get("accounts")
            content["accounts"] = dict(logins if isinstance(logins, dict) else {}, **{
                account: {"seen": today.isoformat(), "changes": _as_json(entries)}})
        else:
            content["changes"] = _as_json(entries)
        paths.write_atomic(target, json.dumps(content, indent=2, ensure_ascii=False) + "\n")
        return changed
    except Exception:
        return False
