"""Work that ran on another machine.

The tracker only knows the sessions of this machine. Work on a project done
elsewhere can be counted there from the transcripts (tokens per model) and
added here. Its dollar value comes about like that of sessions without a
cost line: tokens times the price per model derived from the measured
sessions. These entries stand apart below the table and carry no
subscription share, because they have no days.

File other-machines.json, a list of entries:

    {"project": "...", "source": "laptop", "from": "2026-09-05", "to": "2026-11-13",
     "models": {"claude-opus-5-5": {"in": 0, "out": 0, "cache_read": 0, "cache_write": 0}}}
"""

import json

from . import archive, paths


def default_path(env=None):
    return paths.data_file("other-machines.json", env)


def read(path=None):
    """The file's entries. Missing or malformed means none."""
    try:
        content = json.loads((path or default_path()).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return []
    entries = content.get("entries") if isinstance(content, dict) else content
    return [e for e in (entries or []) if isinstance(e, dict) and e.get("project")
            and isinstance(e.get("models"), dict)]


def value(entries, prices, project=None, start=None, end=None):
    """Every entry with its dollar value. project, start, end filter like the table."""
    result = []
    for entry in entries:
        if project and project.lower() not in str(entry["project"]).lower():
            continue
        if start and entry.get("to") and str(entry["to"]) < str(start):
            continue
        if end and entry.get("from") and str(entry["from"]) > str(end):
            continue
        usd, tokens, unpriced = 0.0, 0.0, []
        for model, values in entry["models"].items():
            mass = archive.weighted_tokens(values if isinstance(values, dict) else {})
            price = prices.get(model) or prices.get(archive.AVERAGE)
            tokens += mass
            if price:
                usd += mass * price
            if not prices.get(model):
                unpriced.append(model)
        result.append({
            "project": entry["project"], "source": entry.get("source") or "",
            "from": entry.get("from"), "to": entry.get("to"),
            "usd": round(usd, 2), "weighted_tokens": round(tokens),
            "without_own_price": unpriced,
        })
    return result


TOKEN_FIELDS = ("in", "out", "cache_read", "cache_write")


def export(records, source, shares):
    """This machine's sessions as entries for another machine's file.

    shares(record) gives {project: share}, as the table splits sessions.
    Tokens are split the same way; unassigned work and synthetic models
    are left out.
    """
    from . import attribution

    projects = {}
    for rec in records:
        day = attribution.day_of(rec.get("start_ms"))
        for name, part in (shares(rec) or {}).items():
            if name == attribution.UNASSIGNED or not part:
                continue
            entry = projects.setdefault(name, {"models": {}, "days": []})
            if day:
                entry["days"].append(day.isoformat())
            for model, values in (rec.get("models") or {}).items():
                if model.startswith("<") or not isinstance(values, dict):
                    continue
                sums = entry["models"].setdefault(model, dict.fromkeys(TOKEN_FIELDS, 0.0))
                for field in TOKEN_FIELDS:
                    value = values.get(field)
                    if isinstance(value, (int, float)) and not isinstance(value, bool):
                        sums[field] += value * part
    result = []
    for name in sorted(projects):
        entry = projects[name]
        models = {m: {f: round(v) for f, v in sums.items()}
                  for m, sums in entry["models"].items() if any(sums.values())}
        if not models:
            continue
        days = sorted(entry["days"])
        result.append({"project": name, "source": source,
                       "from": days[0] if days else None, "to": days[-1] if days else None,
                       "models": models})
    return result


def merged(content, entries, source):
    """The file's content with this source's entries replaced by entries."""
    wrapped = isinstance(content, dict)
    old = (content.get("entries") if wrapped else content) or []
    kept = [e for e in old if not (isinstance(e, dict) and e.get("source") == source)]
    new = kept + list(entries)
    return dict(content, entries=new) if wrapped else new


def share(cfg, records, shares, run=None):
    """Send this machine's entries to the file on another machine over ssh.

    Settings: share_ssh (user@host), share_as (the name the report shows),
    share_path (the file, relative to the home folder there). The file is
    read first and only written when that worked, so entries from other
    machines are never lost. Returns whether it was written.
    """
    import shlex
    import subprocess

    target = (cfg.get("share_ssh") or "").strip()
    if not target:
        return False
    source = (cfg.get("share_as") or "").strip() or "another machine"
    path = shlex.quote(cfg.get("share_path") or ".claude/claude-statusline/other-machines.json")
    run = run or subprocess.run
    ssh = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", target]
    got = run(ssh + ["if [ -f {0} ]; then cat {0}; fi".format(path)],
              capture_output=True, text=True, timeout=60)
    if got.returncode != 0:
        return False
    try:
        content = json.loads(got.stdout) if got.stdout.strip() else []
    except ValueError:
        return False
    if not isinstance(content, (list, dict)):
        return False
    text = json.dumps(merged(content, export(records, source, shares), source),
                      indent=2, ensure_ascii=False) + "\n"
    write = 'mkdir -p "$(dirname {0})" && cat > {0}.tmp && mv {0}.tmp {0}'.format(path)
    done = run(ssh + [write], input=text, capture_output=True, text=True, timeout=60)
    return done.returncode == 0
