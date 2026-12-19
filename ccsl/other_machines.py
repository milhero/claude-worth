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


# Runs on the other machine: merges this machine's entries into its file.
# Everything arrives on stdin and nothing comes back but the exit code;
# Windows ssh can hang when its output is read through a pipe.
REMOTE_MERGE = """
import json, os, sys
d = json.load(sys.stdin)
p = os.path.expanduser(d["path"])
try:
    with open(p, encoding="utf-8-sig") as f:
        c = json.load(f)
except FileNotFoundError:
    c = []
if not isinstance(c, (list, dict)):
    sys.exit(3)
w = isinstance(c, dict)
old = (c.get("entries") if w else c) or []
new = [e for e in old if not (isinstance(e, dict) and e.get("source") == d["source"])]
new += d["entries"]
os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
t = p + ".tmp"
with open(t, "w", encoding="utf-8") as f:
    json.dump(dict(c, entries=new) if w else new, f, indent=2, ensure_ascii=False)
    f.write("\\n")
os.replace(t, p)
"""


def remote_command():
    """A command line without double quotes, so Windows passes it on unchanged."""
    import base64
    code = base64.b64encode(REMOTE_MERGE.encode("utf-8")).decode("ascii")
    return "python3 -c 'import base64,sys;exec(base64.b64decode(sys.argv[1]))' " + code


def share(cfg, records, shares, run=None):
    """Send this machine's entries to the file on another machine over ssh.

    Settings: share_ssh (user@host or an ssh alias), share_as (the name the
    report shows), share_path (the file, relative to the home folder there).
    The other machine merges them in and replaces only entries of the same
    source; a file it cannot read stays as it was. Returns whether it worked.
    """
    import subprocess

    target = (cfg.get("share_ssh") or "").strip()
    if not target:
        return False
    source = (cfg.get("share_as") or "").strip() or "another machine"
    payload = json.dumps({
        "path": cfg.get("share_path") or ".claude/claude-statusline/other-machines.json",
        "source": source, "entries": export(records, source, shares)}, ensure_ascii=True)
    run = run or subprocess.run
    done = run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", target, remote_command()],
               input=payload.encode("ascii"), stdout=subprocess.DEVNULL,
               stderr=subprocess.DEVNULL, timeout=120)
    return done.returncode == 0
