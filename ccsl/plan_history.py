"""Which plan was in force from which day, as the server reported it.

The server only knows the plan of today. For days without an invoice the cost
tracker needs the plan of that day, so a change is written down the moment it
is seen: a switch back to a smaller plan must not reprice the months before it.

File format (plan-history.json):

    {"changes": [{"from": "2026-11-27", "plan": "Ultra", "tier": "Max 20x"}]}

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


def load(path=None, env=None):
    """[(day, (plan, tier))], oldest first. A missing or broken file is empty."""
    target = Path(path) if path else default_path(env)
    try:
        data = json.loads(target.read_text(encoding="utf-8-sig"))
    except Exception:
        return []
    raw = data.get("changes") if isinstance(data, dict) else None
    entries = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict) or not isinstance(item.get("plan"), str):
            continue
        try:
            day = date.fromisoformat(str(item.get("from")))
        except ValueError:
            continue
        tier = item.get("tier") if isinstance(item.get("tier"), str) else None
        entries.append((day, (item["plan"], tier)))
    entries.sort(key=lambda e: e[0])
    return entries


def note(plan, today=None, path=None, env=None):
    """Write the plan down if it differs from the last one noted.

    Returns whether something was written. Never raises: the status line must
    not suffer from a full disk or a locked file.
    """
    try:
        names = names_of(plan)
        if not names:
            return False
        target = Path(path) if path else default_path(env)
        entries = load(target)
        if entries and entries[-1][1] == names:
            return False
        today = today or date.today()
        if entries and entries[-1][0] == today:
            entries.pop()  # changed twice in one day: the later one stands
        entries.append((today, names))
        content = {"changes": [{"from": d.isoformat(), "plan": n[0], "tier": n[1]}
                               for d, n in entries]}
        paths.write_atomic(target, json.dumps(content, indent=2, ensure_ascii=False) + "\n")
        return True
    except Exception:
        return False
