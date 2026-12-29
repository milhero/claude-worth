"""Which project the running session works on, for the status line.

The working directory does not tell: whoever starts Claude Code in the home
folder never leaves it and still works on a project. What was edited, read
and run tells, and it is in the transcript whose path the status line gets.

The weights are those of the cost attribution (timeline.py), so the line and
the report agree. The line only cannot look ahead, so a glance elsewhere
leaves it alone, one edited file changes it at once, and commands need a few
answers.

Between two redraws the state of a session is kept in a small file of its
own: how far the transcript was read, and how the projects stand. Each
redraw then reads the new lines only, and open windows do not overwrite each
other's memory.
"""

import json
import re
from pathlib import Path

from . import paths, rules as rules_mod, timeline

# Nobody needs more sessions at once.
MAX_SESSIONS = 60

# A transcript met for the first time is read backwards in growing blocks
# until something turns up. A long session often ends in plain text; giving
# up after 64 KB would lose the project exactly where most work happened. A
# full pass through many megabytes would not be acceptable either.
BLOCKS = (65536, 524288, 2097152)


def states_dir(env=None):
    return paths.data_file("sessions", env)


def state_path(session, env=None):
    name = re.sub(r"[^A-Za-z0-9_-]", "_", str(session))[:100]
    return states_dir(env) / (name + ".json")


def read_state(session, env=None):
    if not session:
        return {}
    try:
        data = json.loads(state_path(session, env).read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def write_state(session, state, env=None):
    """Keep a session's state. A new one makes room by dropping the oldest."""
    if not session:
        return
    target = state_path(session, env)
    try:
        new = not target.exists()
        paths.write_atomic(target, json.dumps(state, ensure_ascii=False))
        if new:
            _clean_up(target.parent)
    except Exception:
        pass


def _clean_up(folder):
    files = sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in files[MAX_SESSIONS:]:
        old.unlink()


def _remembered_before(session, env=None):
    """The project the version before kept in one file for all sessions."""
    try:
        name = json.loads(paths.data_file("sessions.json", env).read_text(
            encoding="utf-8")).get(session)
    except Exception:
        return None
    return name if isinstance(name, str) else None


def _read_from(transcript, start, whole_line):
    """(records of the complete assistant lines from start on, new position)."""
    with open(str(transcript), "rb") as f:
        f.seek(start)
        text = f.read()
    if not whole_line:
        cut = text.find(b"\n") + 1
        start, text = start + cut, text[cut:]
    # Claude Code may be writing the last line right now.
    text = text[:text.rfind(b"\n") + 1]
    found = []
    for line in text.split(b"\n"):
        if b'"assistant"' not in line:
            continue
        try:
            record = json.loads(line.decode("utf-8", errors="replace"))
        except ValueError:
            continue
        if isinstance(record, dict) and record.get("type") == "assistant":
            found.append(record)
    return found, start + len(text)


def follow(transcript, ctx, state):
    """Bring the state up to the end of the transcript. True if it changed."""
    try:
        size = Path(transcript).stat().st_size
    except (OSError, TypeError):
        return False
    at = state.get("at")
    if state.get("transcript") != str(transcript) or not isinstance(at, int) or at > size:
        at = None
    if at == size:
        return False
    if at is not None and size - at <= BLOCKS[-1]:
        records, end = _read_from(transcript, at, True)
        if end == at:
            return False
        state["follow"] = timeline.follow(records, ctx, state.get("follow"))
    else:
        for block in BLOCKS:
            start = max(0, size - block)
            records, end = _read_from(transcript, start, start == 0)
            state["follow"] = timeline.follow(records, ctx, None)
            if state["follow"].get("name") or start == 0:
                break
    state["transcript"], state["at"] = str(transcript), end
    return True


def determine(session, current_dir, project_dir, ctx, transcript=None):
    """The project of this session, in four steps.

    A rule for whole sessions started in this folder comes before all of them.

    1. What the transcript shows was worked on.
    2. The current directory, if it is a project.
    3. The directory the session started in.
    4. The project last recognised in this session.
    """
    state = read_state(session)
    try:
        changed = bool(transcript) and follow(transcript, ctx, state)
    except Exception:
        changed = False

    name = ctx.session_project(project_dir) or (state.get("follow") or {}).get("name")
    for directory in (current_dir, project_dir):
        if name or not directory:
            continue
        found, rank = ctx.classify(directory)
        # Only rank project: secondary would turn note-taking into the
        # session's project.
        if rank == "project":
            name = found
    if not name:
        name = state.get("name") or _remembered_before(session)

    if name != state.get("name"):
        state["name"], changed = name, True
    if changed:
        write_state(session, state)
    return name


def context_for_statusline(cfg, env=None):
    return rules_mod.Context(rules_mod.load(env=env), roots=cfg.get("project_roots"), env=env)
